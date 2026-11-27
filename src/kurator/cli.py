"""Command line interface of kurator."""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .aiclient import AiError, Pacer, complete
from .aigate import plan_run
from .packages import credit_first
from .aisuggest import derive_value, estimate_cost, format_estimate, open_suggestions, planned, run_suggestions, unasked
from .classify import classify
from .config import load_config
from .db import CLASSIFY_NEEDED, connect, needs_classify
from .decisions import unproven_decisions
from .webbase import LABELS
from .ownerdata import export_decisions, import_decisions
from .buildability import analyse, format_report
from .coverage import analyse as analyse_coverage, format_report as format_coverage
from .encodings import analyse as analyse_encodings, format_report as format_encodings
from .names import (
    analyse as analyse_names, backfill_raw, choose_names, clear_names_choice, format_report as format_names,
    preview_names, stale_patterns,
)
from .tools import check_command, report as tools_report
from .tidy import compile_rules, confirm_hits, exception_count, find_hits, undo_rule
from .publishers import candidates, publisher_sources
from .tidylibraries import find_libraries
from .tidypackages import find_packages
from .tidywrite import format_plan, plan_tree, write_tree
from .restore import CatalogIndex, find_places, plan_snapshot, write_snapshot
from .gitexport import build_history, format_dry_run, safe_filename, write_repository
from .projecthistory import build_project, format_project
from .projectwrite import write_projects
from .monorepo import write_monorepo
from .gaps import GAP_KINDS, format_gaps, gaps_of_kind, undeclared_pascal
from .report import write_report
from .textcodec import Texts
from .review import create_server
from .review_server import stop_when_stdin_closes
from .salvage import process_all
from .scan import scan_source


def _cmd_scan(args, conn, config) -> int:
    for spec in args.sources:
        name, _, root = spec.partition("=")
        if not root:
            raise SystemExit(f"Give each source as NAME=PATH: {spec}")
        print(f"Recording {name}: {root}")
        print(f"  {scan_source(conn, args.workspace, name, Path(root))} files")
    print("Unpacking archives")
    print(f"  Result: {process_all(conn, args.workspace, config)}")
    return 0


def _cmd_salvage(args, conn, config) -> int:
    """Also retries archives that were already processed, for example after adding a tool."""
    conn.execute("DELETE FROM salvage_run")
    conn.execute("UPDATE archive SET status='partial' WHERE hash IN (SELECT container FROM damaged_member)")
    conn.commit()
    process_all(conn, args.workspace, config)
    print("Now run classify and report.")
    return 0


def _cmd_classify(args, conn, config) -> int:
    classify(conn, args.workspace, config)
    return 0


def _cmd_report(args, conn, config) -> int:
    print(write_report(conn, config, args.workspace / "report" / "report.md"))
    return 0


def _cmd_review(args, conn, config) -> int:
    server = create_server(args.workspace, config, args.port)
    print(f"Review interface: http://127.0.0.1:{server.server_address[1]}/", flush=True)
    stop_when_stdin_closes(server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _cmd_unproven(args, conn, config) -> int:
    found = unproven_decisions(conn)
    for d in found:
        print(f"{d['hash'][:12]}  {LABELS[d['authorship']]} (proposed: {LABELS[d['proposal']]})  {d['path'] or ''}")
    print(f"{len(found)} decisions differ from the proposal and have no marked evidence.")
    return 0


def _cmd_decisions(args, conn, config) -> int:
    if args.action == "export":
        print(f"{export_decisions(conn, args.file)} entries written to {args.file}")
    else:
        try:
            report = import_decisions(conn, args.file, args.workspace)
        except ValueError as error:
            print(error)
            return 1
        print(f"{sum(report.taken.values())} entries taken over from {args.file}")
        for kind, count in sorted(report.taken.items()):
            if count:
                print(f"  {kind}: {count}")
        for kind, count in sorted(report.skipped.items()):
            if not count:
                continue
            if kind == "annotations":
                print(f"{count} markings skipped: content not in the catalog yet, or the range does not fit. "
                      "Import again after scanning.")
            else:
                print(f"{count} entries of {kind} skipped: not valid.")
        if report.ignored:
            print(f"Parts of the file that this version does not know, left out: {', '.join(report.ignored)}")
        conn.commit()
        print("Now run classify and report.")
    return 0


def _cmd_gaps(args, conn, config) -> int:
    """What the catalog could not name, so the next detection rule can target the biggest group."""
    titles = {"unknown": "Unknown content", "text": "Text without a known extension", "backup": "Backups"}
    for kind in GAP_KINDS:
        print(format_gaps(titles[kind], gaps_of_kind(conn, kind), args.top), end="\n\n")
    print(format_gaps("Pascal without a declaration", undeclared_pascal(conn), args.top))
    return 0


def _ai_check(config) -> int:
    """One tiny question with no archive content, to see that address, model and key work."""
    provider = config.ai.chosen()
    if provider is None:
        print("No provider chosen. Set [ai] provider in kurator.toml (see kurator.example.toml).")
        return 1
    print(f"Asking {provider.name} ({provider.base_url}), model {provider.model}. No archive content is sent.")
    try:
        answer = complete(provider, "Answer with the JSON object {\"ok\": true} and nothing else.", "ping")
    except AiError as error:
        print(f"Failed: {error}")
        return 1
    print(f"Answer: {answer.strip()[:200]}")
    return 0


def _name_of(conn, digest: str) -> str:
    return conn.execute("SELECT MIN(name) AS name FROM location WHERE hash=?", (digest,)).fetchone()["name"] or digest[:12]


def _ai_suggest(args, conn, config) -> int:
    provider = config.ai.chosen()
    if provider is None:
        print("No provider chosen. Set [ai] provider in kurator.toml (see kurator.example.toml).")
        return 1
    plan = plan_run(conn, config, Texts(conn, args.workspace).load)
    todo = planned(config, unasked(conn, credit_first(conn, plan.send, config.credit_files), provider.model), args.limit)
    host = provider.base_url.split("/")[2]
    print(f"Provider: {provider.name} ({host}), model {provider.model}")
    print(f"Would ask about {len(todo)} contents, {sum(len(c.head) for c in todo)} characters.")
    print(format_estimate(estimate_cost(provider, todo)))
    print("Credit documents (FILE_ID.DIZ, NFO, README) come first: one answer can cover many files.")
    print("Sent: the start of each file only. No file names or paths, and no names from kurator.toml.")
    for candidate in todo[:10]:
        print(f"  {candidate.digest[:12]}  {_name_of(conn, candidate.digest)}")
    if len(todo) > 10:
        print(f"  ... {len(todo) - 10} more")
    for reason, count in sorted(plan.withheld.items()):
        print(f"Held back: {count} contents, {reason}")
    print("What the provider does with the text depends on its terms. Free plans often allow training on it.")
    if not todo:
        print("Nothing to ask.")
        return 0
    if not args.yes:
        try:
            answer = input("Send now? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was sent.")
            return 0
    pacer = Pacer(provider.min_interval_seconds)
    result = run_suggestions(
        conn, config, todo, lambda system, user: complete(provider, system, user, pacer=pacer), provider.model,
        log=print,
    )
    counts = result.counts
    print(
        f"Asked {counts['asked']}: {counts['open']} with verified quotes, {counts['none']} found nothing, "
        f"{counts['unverified']} quoted text that is not in the file, {counts['unreadable']} unreadable answers, "
        f"{counts['errors']} errors."
    )
    if result.stopped:
        print(result.stopped)
    print("See them with: kurator ai show")
    return 1 if result.stopped else 0


def _ai_show(conn, config) -> int:
    rows = open_suggestions(conn)
    for row in rows:
        quotes = [q["text"] for q in json.loads(row["quotes"])]
        print(f"{_name_of(conn, row['hash'])}  {derive_value(quotes, config)}  ({row['model']})")
        print(f"  {row['reason']}")
        for quote in quotes:
            print(f"  > {' '.join(quote.split())[:120]}")
    print(f"{len(rows)} open suggestions")
    return 0


def _cmd_ai(args, conn, config) -> int:
    """`plan` shows what an AI run would send, `check` tests the provider, `suggest` asks, `show` lists answers."""
    if args.action == "check":
        return _ai_check(config)
    if args.action == "suggest":
        return _ai_suggest(args, conn, config)
    if args.action == "show":
        return _ai_show(conn, config)
    plan = plan_run(conn, config, Texts(conn, args.workspace).load)
    print(f"Would send: {len(plan.send)} contents, {plan.characters} characters (start of each file only)")
    for reason, count in sorted(plan.withheld.items()):
        print(f"Held back: {count} contents, {reason}")
    for candidate in plan.send[:args.examples]:
        name = conn.execute("SELECT MIN(name) AS name FROM location WHERE hash=?", (candidate.digest,)).fetchone()["name"]
        print(f"  {candidate.digest[:12]}  {name}")
    return 0


def _cmd_export_git(args, conn, config) -> int:
    """One repository per lineage name, with one commit per version (ADR-0018)."""
    status = 0
    if args.project:
        return _export_projects(args, conn, config)
    if args.layout != "repos":
        print("--layout is for the export of projects: add --project.")
        return 1
    for name in args.names:
        try:
            history = build_history(conn, config, args.workspace, name)
            if args.dry_run:
                print(format_dry_run(history))
                continue
            target = args.out / safe_filename(name.upper())
            write_repository(history, target, config.export_author)
        except ValueError as error:
            print(f"{name}: {error}")
            status = 1
            continue
        commits = ", ".join(f"{len(c)} on {b}" for b, c in history.branches.items())
        print(f"{name}: wrote {target} ({commits})")
        for reason, count in sorted(history.skipped.items()):
            print(f"  left out: {count} versions, {reason}")
    return status


def _export_projects(args, conn, config) -> int:
    """Projects with their libraries (ADR-0027). All are built first, so that a library several of them use is
    written once, and nothing is written if one of them cannot be built."""
    built, status = [], 0
    index = CatalogIndex(conn)
    seen = set()  # two names can lead to one project: it is written once
    for name in args.names:
        try:
            project = build_project(conn, config, args.workspace, name, index)
            if project.name.upper() not in seen:
                seen.add(project.name.upper())
                built.append(project)
        except ValueError as error:
            print(f"{name}: {error}")
            status = 1
    if args.dry_run:
        for project in built:
            print(format_project(project))
        return status
    if status:
        return 1
    for project in [p for p in built if not p.branches]:
        reasons = [f"{len(h)} {why}" for why, h in sorted(project.skipped.items())] + project.notes
        print(f"{project.name}: nothing to export ({', '.join(reasons)})")
    built = [p for p in built if p.branches]
    if not built:
        return 1
    for project in built:
        for note in project.notes:
            print(f"{project.name}: {note}")
    write = write_monorepo if args.layout == "mono" else write_projects
    try:
        done = write(conn, config, args.workspace, built, args.out)
    except ValueError as error:
        print(error)
        return 1
    if args.layout == "mono":
        print(f"wrote {done['repository']} ({done['commits']} commits in {done['folders']} folders)")
        return 0
    for name, place in done["projects"].items():
        print(f"{name}: wrote {place} ({done['commits'][name]} commits)")
    for library, place in done["libraries"].items():
        print(f"  library {library}: {place}")
    return 0


def _cmd_apps(args, conn, config) -> int:
    """How far the applications could be put together again: where their units, includes and objects are."""
    print(format_report(analyse(conn, config, args.workspace), args.top))
    return 0


def _date_text(timestamp: float | None) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d") if timestamp else "no date"


def _cmd_restore(args, conn, config) -> int:
    """Writes the files of one application as found, with their original bytes, and a manifest (ADR-0019)."""
    try:
        places = find_places(conn, args.name)
        if len(places) > 1 and args.place is None:
            print(f"{args.name} was found in {len(places)} places. Choose one with --place N:")
            for number, place in enumerate(places, 1):
                print(f"  {number}  {place.path}  ({_date_text(place.date)})")
            return 1
        number = args.place or 1
        if not 1 <= number <= len(places):
            raise ValueError(f"--place must be between 1 and {len(places)}.")
        choose = dict(item.partition("=")[::2] for item in args.choose)
        snapshot = plan_snapshot(conn, config, args.workspace, places[number - 1], not args.no_companions, choose)
        if args.dry_run:
            for entry in snapshot.entries:
                print(f"  {entry.rel}  {entry.how}")
        else:
            write_snapshot(snapshot, args.workspace, args.out)
    except ValueError as error:
        print(error)
        return 1
    verb = "would write" if args.dry_run else "wrote"
    print(f"{verb} {len(snapshot.entries)} files{'' if args.dry_run else f' to {args.out}'}; standard units: "
          f"{', '.join(snapshot.standard) or 'none'}")
    for gap in snapshot.gaps:
        print(f"  gap: {gap}")
    if snapshot.gaps:
        print("INCOMPLETE: nothing was made up to fill the gaps.")
    return 0 if args.dry_run or snapshot.complete else 1


def _cmd_coverage(args, conn, config) -> int:
    """How much of the catalog has a kind, an origin and a place to belong, as a base for a curated archive."""
    print(format_coverage(analyse_coverage(conn, config), args.top))
    return 0


def _cmd_encodings(args, conn, config) -> int:
    """How texts are read, where rules disagree and where UTF-8 is likely. Proposes; the owner decides (ADR-0022)."""
    print(format_encodings(analyse_encodings(conn, args.workspace, config), args.top))
    return 0


def _archive_by_hash(conn, text: str) -> str:
    found = [r["hash"] for r in conn.execute("SELECT hash FROM archive WHERE hash LIKE ?", (text.lower() + "%",))]
    if len(found) != 1:
        raise ValueError(f"Name one archive by the start of its hash ({len(found)} match {text!r}). `kurator names` lists archives.")
    return found[0]


def _cmd_names(args, conn, config) -> int:
    """Names inside archives (ADR-0023): the report, raw bytes for older catalogs, and the owner's choice."""
    try:
        return _names(args, conn, config)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1


def _names(args, conn, config) -> int:
    if args.backfill:
        backfill_raw(conn, args.workspace)
        conn.commit()
    if args.action in ("choose", "reset"):
        if args.hash is None or (args.action == "choose" and args.encoding is None):
            raise ValueError("Usage: kurator names choose HASH ENCODING | kurator names reset HASH")
        digest = _archive_by_hash(conn, args.hash)
        if args.action == "choose":
            for before, after in preview_names(conn, config, digest, args.encoding, 8):
                print(f"  {before}  ->  {after}")
            places = choose_names(conn, args.workspace, config, digest, args.encoding, log=print)
        else:
            places = clear_names_choice(conn, args.workspace, config, digest, log=print)
        conn.commit()
        print(f"{places} places built again, with lineages and packages.")
        stale = stale_patterns(conn, config)
        if stale:
            print("Rules that match no place now:")
            for pattern in stale:
                print(f"  {pattern}")
        return 0
    print(format_names(analyse_names(conn, config), args.top))
    return 0


def _tidy_rule(args, rules):
    if args.number is None or not 1 <= args.number <= len(rules):
        raise ValueError(f"Name the rule by its number, 1 to {len(rules)} ({len(rules)} rules in kurator.toml).")
    return rules[args.number - 1]


def _cmd_tidy(args, conn, config) -> int:
    """Path rules and the tidy archive (ADR-0020): `rules` previews, `confirm` places the hits of one rule,
    `undo` takes them back, `build` writes the tree."""
    rules = compile_rules(config.tidy_rules)
    try:
        if args.action == "build":
            plan = plan_tree(conn, config, args.include_private, not args.no_unsorted)
            print(format_plan(plan, 12))
            if args.dry_run:
                return 0
            write_tree(plan, args.workspace, args.out)
            print(f"wrote {len(plan.items)} files to {args.out}")
            return 0
        if args.action == "publishers":
            sources = publisher_sources(conn, config)
            print(f"{len(sources)} publishers: " + (", ".join(sorted(sources)) or "none"))
            found = candidates(conn, config)
            print(f"{len(found)} names in your markings could become one (most common first):")
            for item in found[:args.examples]:
                print(f"  {item.contents:>4}  {item.text}   ({item.example})")
            return 0
        if args.action == "libraries":
            libraries = find_libraries(conn, config)
            print(f"{len(libraries)} libraries, {sum(len(l.versions) for l in libraries)} versions "
                  f"(units that {config.library_min_programs} or more programs use)")
            for library in libraries[:args.examples]:
                print(f"  {library.name:<14}{len(library.versions):>4} versions, used by {library.users} programs  ->  {library.category}")
            return 0
        if args.action == "packages":
            packages = find_packages(conn, config)
            proposed = [p for p in packages if p.category]
            print(f"{len(proposed)} packages have a proposal ({sum(len(p.items) for p in proposed)} contents), "
                  f"{len(packages) - len(proposed)} have none ({sum(len(p.items) for p in packages if not p.category)} contents).")
            folders = Counter()
            for package in proposed:
                folders[package.category.split("/")[0]] += len(package.items)
            for name, count in folders.most_common():
                print(f"  {name:<20}{count:>7} contents")
            for package in proposed[:args.examples]:
                print(f"  {len(package.items):>5}  {package.label}  ->  {package.category}  ({package.reason})")
            return 0
        if args.action == "rules":
            if not rules:
                print("No rules yet. Add [[tidy.rules]] with a pattern and a category to kurator.toml (see kurator.example.toml).")
            hits = find_hits(conn, rules)
            for number, (rule, found) in enumerate(zip(rules, hits), 1):
                kinds = Counter(h.kind or "unknown" for h in found).most_common(3)
                rejected = exception_count(conn, rule)
                print(f"{number}  {rule.pattern}  ->  {rule.category}: {len(found)} open"
                      f"{f', {rejected} rejected' if rejected else ''}  ({', '.join(f'{n} {k}' for k, n in kinds)})")
                for hit in found[:args.examples]:
                    print(f"     {hit.path}  ->  {rule.category}/{hit.rel}")
            placed = conn.execute("SELECT COUNT(*) FROM placement").fetchone()[0]
            print(f"{placed} contents are placed.")
            return 0
        rule = _tidy_rule(args, rules)
        if args.action == "confirm":
            placed, skipped = confirm_hits(conn, rule, [h.hash for h in find_hits(conn, rules)[rules.index(rule)]], rules)
            conn.commit()
            print(f"placed {placed} contents in {rule.category}")
        else:
            removed = undo_rule(conn, rule)
            conn.commit()
            print(f"took back {removed} placements of the rule {rule.pattern}")
    except ValueError as error:
        print(error)
        return 1
    return 0


def _cmd_where(args, conn, config) -> int:
    """Shows all versions and locations of a file or unit name."""
    term = args.term.upper()
    rows = conn.execute(
        """SELECT DISTINCT hash FROM location WHERE UPPER(name)=? OR hash LIKE ?
           UNION SELECT hash FROM pascal_module WHERE decl_name=?""",
        (term, args.term.lower() + "%", term),
    ).fetchall()
    if not rows:
        print("Nothing found.")
        return 1
    for row in rows:
        blob = conn.execute("SELECT * FROM blob WHERE hash=?", (row["hash"],)).fetchone()
        print(f"{blob['hash'][:12]}  {blob['size']} bytes  {blob['kind']}/{blob['language']}  {blob['authorship']}")
        for loc in conn.execute(
            "SELECT source, logical_path, mtime, damage FROM location WHERE hash=? ORDER BY logical_path", (row["hash"],)
        ):
            damage = f"  [damaged: {loc['damage']}]" if loc["damage"] else ""
            print(f"  {loc['mtime']}  {loc['source']}:{loc['logical_path']}{damage}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kurator", description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("workspace"), help="catalog and blob store")
    parser.add_argument("--config", type=Path, default=Path("kurator.toml"), help="settings for one archive")
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="record sources and unpack archives recursively")
    scan.add_argument("sources", nargs="*", metavar="NAME=PATH", help="without any: only continue open archives")
    scan.set_defaults(handler=_cmd_scan)
    commands.add_parser("salvage", help="retry damaged archives with every tool").set_defaults(handler=_cmd_salvage)
    commands.add_parser("classify", help="derive places, kinds, authorship and versions").set_defaults(handler=_cmd_classify)
    commands.add_parser("report", help="write the Markdown report").set_defaults(handler=_cmd_report)
    review = commands.add_parser("review", help="start the local review interface")
    review.add_argument("--port", type=int, default=8737)
    review.set_defaults(handler=_cmd_review)
    decisions = commands.add_parser("decisions", help="export or import everything the owner decided, named or confirmed")
    decisions.add_argument("action", choices=("export", "import"))
    decisions.add_argument("file", type=Path)
    decisions.set_defaults(handler=_cmd_decisions)
    commands.add_parser("unproven", help="list decisions against a proposal that have no marked evidence").set_defaults(
        handler=_cmd_unproven)
    gaps = commands.add_parser("gaps", help="show where detection runs out, grouped by extension")
    gaps.add_argument("--top", type=int, default=15, help="groups shown per list")
    gaps.set_defaults(handler=_cmd_gaps)
    ai = commands.add_parser(
        "ai", help="plan: what would be sent; check: test the provider; suggest: ask; show: open suggestions"
    )
    ai.add_argument("action", choices=("plan", "check", "suggest", "show"))
    ai.add_argument("--examples", type=int, default=5, help="file names to show (plan)")
    ai.add_argument("--limit", type=int, help="ask about at most this many contents (suggest)")
    ai.add_argument("--yes", action="store_true", help="do not ask before sending (suggest)")
    ai.set_defaults(handler=_cmd_ai)
    export = commands.add_parser("export-git", help="write a git repository per lineage name, one commit per version")
    export.add_argument("names", nargs="+", metavar="NAME", help="lineage name, for example GRIDLIB")
    export.add_argument("--out", type=Path, default=Path("export"), help="directory for the repositories (must not hold them yet)")
    export.add_argument("--project", action="store_true", help="the history of a program with what it was built from (ADR-0027), below OUT/projects and OUT/libraries")
    export.add_argument("--layout", choices=("repos", "mono"), default="repos",
                        help="with --project: a repository each (repos), or one for all in OUT/monorepo (mono, ADR-0029)")
    export.add_argument("--dry-run", action="store_true", help="show the commits and what is left out, write nothing")
    export.set_defaults(handler=_cmd_export_git)
    apps = commands.add_parser("apps", help="report: where the units of each program are, and what is missing")
    apps.add_argument("--top", type=int, default=15, help="names shown per list")
    apps.set_defaults(handler=_cmd_apps)
    restore = commands.add_parser("restore", help="write one application as found, with the original bytes")
    restore.add_argument("name", help="program file name, declared name, or the start of a hash")
    restore.add_argument("--out", type=Path, default=Path("restored"), help="folder to write (must be empty or missing)")
    restore.add_argument("--place", type=int, help="which place, if the program was found in several")
    restore.add_argument("--choose", action="append", default=[], metavar="NAME=HASH", help="a version for a file found away from the program")
    restore.add_argument("--no-companions", action="store_true", help="leave out the other files in the program's folder")
    restore.add_argument("--dry-run", action="store_true", help="show what would be written, write nothing")
    restore.set_defaults(handler=_cmd_restore)
    coverage = commands.add_parser("coverage", help="report: how far kinds, authorship and packages settle the catalog")
    coverage.add_argument("--top", type=int, default=15, help="places shown")
    coverage.set_defaults(handler=_cmd_coverage)
    encodings = commands.add_parser("encodings", help="report: how texts are read, conflicts between rules, and where UTF-8 is likely")
    encodings.add_argument("--top", type=int, default=15, help="places shown per list")
    encodings.set_defaults(handler=_cmd_encodings)
    commands.add_parser("check", help="check that the external tools are installed")
    names = commands.add_parser("names", help="report: how names inside archives are read; choose an encoding for one archive")
    names.add_argument("action", nargs="?", choices=("report", "choose", "reset"), default="report")
    names.add_argument("hash", nargs="?", help="the start of the archive's hash (choose, reset)")
    names.add_argument("encoding", nargs="?", help="a codec name such as cp437 or cp1252, or auto (choose)")
    names.add_argument("--backfill", action="store_true", help="find the raw bytes of names in archives unpacked before they were kept")
    names.add_argument("--top", type=int, default=20, help="archives shown")
    names.set_defaults(handler=_cmd_names)
    tidy = commands.add_parser("tidy", help="the tidy archive: rules, packages, libraries, publishers, confirm N, undo N, build --out DIR")
    tidy.add_argument("action", choices=("rules", "packages", "libraries", "publishers", "confirm", "undo", "build"))
    tidy.add_argument("number", nargs="?", type=int, help="the rule, as numbered by `tidy rules`")
    tidy.add_argument("--out", type=Path, default=Path("tidy"), help="folder to write (must be empty or missing)")
    tidy.add_argument("--examples", type=int, default=5, help="hits shown per rule")
    tidy.add_argument("--dry-run", action="store_true", help="show what would be written, write nothing")
    tidy.add_argument("--include-private", action="store_true", help="write contents under sensitive paths to Private/")
    tidy.add_argument("--no-unsorted", action="store_true", help="leave out what has no placement")
    tidy.set_defaults(handler=_cmd_tidy)
    where = commands.add_parser("where", help="show all versions and places of a file or unit")
    where.add_argument("term", help="file name, unit name or start of a hash")
    where.set_defaults(handler=_cmd_where)

    args = parser.parse_args(argv)
    args.workspace = args.workspace.resolve()
    if args.command == "check":
        return tools_report(sys.stdout)
    config = load_config(args.config)
    stopped = check_command(args.command, sys.stderr)
    if stopped:
        return stopped
    conn = connect(args.workspace)
    try:
        if args.command != "classify" and needs_classify(conn):
            print(f"Note: {CLASSIFY_NEEDED}", file=sys.stderr)
        return args.handler(args, conn, config)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
