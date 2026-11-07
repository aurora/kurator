"""Command line interface of kurator."""

import argparse
import sys
from pathlib import Path

from .aiclient import AiError, complete
from .aigate import plan_run
from .classify import classify
from .config import load_config
from .db import connect
from .decisions import export_decisions, import_decisions
from .gaps import GAP_KINDS, format_gaps, gaps_of_kind, undeclared_pascal
from .report import write_report
from .rules import text_of
from .review import create_server
from .salvage import process_all
from .scan import scan_source


def _cmd_scan(args, conn, config) -> int:
    for spec in args.sources:
        name, _, root = spec.partition("=")
        if not root:
            raise SystemExit(f"Quelle bitte als NAME=PFAD angeben: {spec}")
        print(f"Erfasse {name}: {root}")
        print(f"  {scan_source(conn, args.workspace, name, Path(root))} Dateien")
    print("Entpacke Archive")
    print(f"  Ergebnis: {process_all(conn, args.workspace, config)}")
    return 0


def _cmd_salvage(args, conn, config) -> int:
    """Also retries archives that were already processed, for example after adding a tool."""
    conn.execute("DELETE FROM salvage_run")
    conn.execute("UPDATE archive SET status='partial' WHERE hash IN (SELECT container FROM damaged_member)")
    conn.commit()
    process_all(conn, args.workspace, config)
    print("Danach bitte classify und report ausführen.")
    return 0


def _cmd_classify(args, conn, config) -> int:
    classify(conn, args.workspace, config)
    return 0


def _cmd_report(args, conn, config) -> int:
    print(write_report(conn, config, args.workspace / "report" / "bericht.md"))
    return 0


def _cmd_review(args, conn, config) -> int:
    server = create_server(args.workspace, config, args.port)
    print(f"Prüfoberfläche: http://127.0.0.1:{server.server_address[1]}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _cmd_decisions(args, conn, config) -> int:
    if args.action == "export":
        print(f"{export_decisions(conn, args.file)} entries written to {args.file}")
    else:
        taken, skipped = import_decisions(conn, args.file, args.workspace)
        print(f"{taken} entries taken over from {args.file}")
        if skipped:
            print(f"{skipped} markings skipped: content not in the catalog yet, or the range does not fit. "
                  "Import again after scanning.")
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


def _cmd_ai(args, conn, config) -> int:
    """`plan` shows what an AI run would send, `check` tests the provider. Neither sends archive content."""
    if args.action == "check":
        return _ai_check(config)
    plan = plan_run(conn, config, lambda digest: text_of(args.workspace, digest))
    print(f"Would send: {len(plan.send)} contents, {plan.characters} characters (start of each file only)")
    for reason, count in sorted(plan.withheld.items()):
        print(f"Held back: {count} contents, {reason}")
    for candidate in plan.send[:args.examples]:
        name = conn.execute("SELECT MIN(name) AS name FROM location WHERE hash=?", (candidate.digest,)).fetchone()["name"]
        print(f"  {candidate.digest[:12]}  {name}")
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
        print("Nichts gefunden.")
        return 1
    for row in rows:
        blob = conn.execute("SELECT * FROM blob WHERE hash=?", (row["hash"],)).fetchone()
        print(f"{blob['hash'][:12]}  {blob['size']} Bytes  {blob['kind']}/{blob['language']}  {blob['authorship']}")
        for loc in conn.execute(
            "SELECT source, logical_path, mtime, damage FROM location WHERE hash=? ORDER BY logical_path", (row["hash"],)
        ):
            damage = f"  [beschädigt: {loc['damage']}]" if loc["damage"] else ""
            print(f"  {loc['mtime']}  {loc['source']}:{loc['logical_path']}{damage}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kurator", description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("workspace"), help="Katalog und Blob-Store")
    parser.add_argument("--config", type=Path, default=Path("kurator.toml"), help="archivspezifische Einstellungen")
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="Quellen erfassen und Archive rekursiv entpacken")
    scan.add_argument("sources", nargs="*", metavar="NAME=PFAD", help="ohne Angabe: nur offene Archive fortsetzen")
    scan.set_defaults(handler=_cmd_scan)
    commands.add_parser("salvage", help="beschädigte Archive erneut mit allen Werkzeugen retten").set_defaults(handler=_cmd_salvage)
    commands.add_parser("classify", help="Fundorte, Dateiarten, Autorschaft und Versionen ableiten").set_defaults(handler=_cmd_classify)
    commands.add_parser("report", help="Markdown-Bericht schreiben").set_defaults(handler=_cmd_report)
    review = commands.add_parser("review", help="lokale Prüfoberfläche starten")
    review.add_argument("--port", type=int, default=8737)
    review.set_defaults(handler=_cmd_review)
    decisions = commands.add_parser("decisions", help="Entscheidungen als Datei sichern oder einlesen")
    decisions.add_argument("action", choices=("export", "import"))
    decisions.add_argument("file", type=Path)
    decisions.set_defaults(handler=_cmd_decisions)
    gaps = commands.add_parser("gaps", help="show where detection runs out, grouped by extension")
    gaps.add_argument("--top", type=int, default=15, help="groups shown per list")
    gaps.set_defaults(handler=_cmd_gaps)
    ai = commands.add_parser("ai", help="plan: show what an AI run would send; check: test the provider")
    ai.add_argument("action", choices=("plan", "check"))
    ai.add_argument("--examples", type=int, default=5, help="file names to show")
    ai.set_defaults(handler=_cmd_ai)
    where = commands.add_parser("where", help="alle Versionen und Fundorte einer Datei oder Unit zeigen")
    where.add_argument("term", help="Dateiname, Unit-Name oder Hash-Anfang")
    where.set_defaults(handler=_cmd_where)

    args = parser.parse_args(argv)
    args.workspace = args.workspace.resolve()
    config = load_config(args.config)
    conn = connect(args.workspace)
    try:
        return args.handler(args, conn, config)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
