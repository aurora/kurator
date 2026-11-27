"""The history of a project (ADR-0027): one commit per version of the program file, each with the snapshot
that `restore` (ADR-0019) puts together for that version.

This module only builds the list of commits and their trees. Nothing here writes a repository or changes the
catalog. Dates, the choice of lineages and what is left out follow the single-file export (ADR-0018).
"""

import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .gitexport import History, build_history, date_of, lineage_filename, reason_to_skip, to_text
from .restore import ELSEWHERE, CatalogIndex, Entry, Place, Snapshot, find_places, plan_snapshot
from .scan import blob_path
from .textcodec import encoding_of
from .tidylibraries import unit_users

EXPORTED_KINDS = ("source",)
SHOWN_CHANGES = 8


@dataclass
class Dependency:
    """Something the program uses that is not a file of the project tree."""
    kind: str  # library | third-party | not exported | standard | not found
    name: str
    hash: str = ""
    detail: str = ""  # for a library: the branch and version; otherwise the reason or the sentence of the gap
    branch: str = ""  # for a library


@dataclass
class ProjectCommit:
    number: int
    total: int
    program: str  # hash of the version of the program file
    filename: str  # the name of the program file in the tree
    timestamp: int
    date_text: str
    date_short: str
    place: str  # where the snapshot was taken
    tree: dict[str, str] = field(default_factory=dict)  # path -> hash of the original
    changes: list[tuple[str, str]] = field(default_factory=list)  # (added | changed | removed, path)
    gaps: list[str] = field(default_factory=list)
    standard: list[str] = field(default_factory=list)
    dependencies: list[Dependency] = field(default_factory=list)
    headerless: bool = False  # the version has no `program` line (ADR-0028)
    versions: dict[str, tuple[int, int]] = field(default_factory=dict)  # path -> (version, versions) in its lineage


@dataclass
class ProjectHistory:
    name: str
    branches: dict[str, list[ProjectCommit]] = field(default_factory=dict)
    skipped: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))  # reason -> hashes
    libraries: dict[str, History] = field(default_factory=dict)  # the libraries the commits refer to


class _Libraries:
    """The libraries of the catalog: own units that `library_min_programs` programs use, each with the history that
    the single-file export (ADR-0018) would write for its unit lineages. A project refers to a version of it and
    does not copy it."""

    def __init__(self, conn, config: Config, workspace: Path):
        self.conn, self.config, self.workspace = conn, config, workspace
        users = unit_users(conn) if config.library_min_programs > 0 else {}
        self.names = {name for name, count in users.items() if count >= config.library_min_programs}
        self.built: dict[str, History | None] = {}
        self.versions: dict[str, tuple[str, str, int, int]] = {}  # hash -> (library, branch, number, total)

    def _history(self, name: str) -> History | None:
        if name not in self.built:
            try:
                history = build_history(self.conn, self.config, self.workspace, name, units_only=True)
            except ValueError:
                history = None
            self.built[name] = history if history and history.branches else None
            for branch, commits in (history.branches if self.built[name] else {}).items():
                for commit in commits:
                    self.versions.setdefault(commit.digest, (name, branch, commit.number, commit.total))
        return self.built[name]

    def find(self, rel: str, digest: str) -> tuple[str, str, int, int] | None:
        """(library, branch, version, versions) if this file is a version of a library."""
        stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0].upper()
        if stem in self.names and rel.upper().endswith(".PAS") and self._history(stem):
            return self.versions.get(digest)
        return None


def _program_lineages(conn: sqlite3.Connection, name: str) -> list[sqlite3.Row]:
    """The lineages of this name whose newest file is a program, like `find_places` counts a program: it declares
    a program or library, or it declares nothing and has a uses clause (ADR-0028)."""
    return conn.execute(
        """SELECT f.id FROM family f
           JOIN family_member m ON m.family_id=f.id
             AND m.seq=(SELECT MAX(seq) FROM family_member WHERE family_id=f.id)
           JOIN pascal_module p ON p.hash=m.hash
           WHERE UPPER(f.name)=UPPER(?)
             AND (p.decl_kind IN ('program','library') OR (p.decl_kind IS NULL AND p.uses<>'[]'))
           ORDER BY f.language, f.lineage""",
        (name,),
    ).fetchall()


def _is_headerless(conn: sqlite3.Connection, digest: str) -> bool:
    """True if this version is taken as a program although it declares nothing (ADR-0028)."""
    row = conn.execute("SELECT decl_kind FROM pascal_module WHERE hash=?", (digest,)).fetchone()
    return row is not None and row["decl_kind"] is None


def _snapshot_of(
    conn, config: Config, workspace: Path, member: sqlite3.Row, index: CatalogIndex,
) -> tuple[Place, Snapshot] | None:
    """The place of this version with the fewest gaps (then the most files, then the path). The date of the
    version, if the catalog trusts one, decides the choice of dependency versions."""
    try:
        places = find_places(conn, member["hash"])
    except ValueError:
        return None
    best = None
    for place in places:
        if member["date_ok"] and member["best_date"]:
            place.date = datetime.fromisoformat(member["best_date"]).replace(tzinfo=timezone.utc).timestamp()
        snapshot = plan_snapshot(conn, config, workspace, place, companions=False, index=index)
        key = (len(snapshot.gaps), -len(snapshot.entries), place.path)
        if best is None or key < best[0]:
            best = (key, place, snapshot)
    return (best[1], best[2]) if best else None


class _Filter:
    """Decides once per content whether it is exported, and why not."""

    def __init__(self, conn, config: Config, workspace: Path):
        self.conn, self.config, self.workspace = conn, config, workspace
        self.cache: dict[str, str | None] = {}

    def reason(self, digest: str) -> str | None:
        if digest not in self.cache:
            self.cache[digest] = self._reason(digest)
        return self.cache[digest]

    def _reason(self, digest: str) -> str | None:
        row = self.conn.execute("SELECT hash, kind, authorship FROM blob WHERE hash=?", (digest,)).fetchone()
        if row is None:
            return "not in the catalog"
        why = reason_to_skip(self.conn, self.config, row, self.workspace)
        if why:
            return why
        if row["kind"] not in EXPORTED_KINDS:
            return "not source text"
        encoding = encoding_of(self.conn, digest)
        try:
            to_text(blob_path(self.workspace, digest).read_bytes(), encoding)
        except UnicodeDecodeError:
            return f"not valid {encoding}"
        return None


def _tree_paths(snapshot: Snapshot, filename: str) -> list[tuple[str, Entry]]:
    """The path of each file in the project tree, from the entries of a snapshot. The program lies at the root
    under the name of its lineage, because its versions were found under different names. What lies in its folder
    keeps its place below it, so the paths do not depend on the archive that the snapshot was taken from.
    Files from elsewhere in the archive keep their path under `_archive/`."""
    program = next(e for e in snapshot.entries if e.how == "program")
    folder = program.rel.rsplit("/", 1)[0] + "/" if "/" in program.rel else ""
    paths = []
    for entry in snapshot.entries:
        if entry is program:
            paths.append((filename, entry))
        elif entry.rel.startswith(ELSEWHERE + "/") or not folder:
            paths.append((entry.rel, entry))
        elif entry.rel.startswith(folder):
            paths.append((entry.rel[len(folder):], entry))
        else:
            paths.append(("_archive/" + entry.rel, entry))
    return paths


def _version_of(conn: sqlite3.Connection, digest: str) -> tuple[int, int] | None:
    """(version, versions) of a content in its lineage; a content belongs to one lineage at most."""
    row = conn.execute(
        """SELECT seq, (SELECT COUNT(*) FROM family_member x WHERE x.family_id=m.family_id) AS total
           FROM family_member m WHERE hash=?""",
        (digest,),
    ).fetchone()
    return (row["seq"], row["total"]) if row else None


def change_label(commit: ProjectCommit, path: str) -> str:
    """What follows a changed file in a list: its version in its lineage, if it has one (ADR-0027)."""
    found = commit.versions.get(path)
    return f" (version {found[0]} of {found[1]})" if found else ""


def _changes(before: dict[str, str], after: dict[str, str]) -> list[tuple[str, str]]:
    found = [("added" if path not in before else "changed", path) for path in sorted(after) if before.get(path) != after[path]]
    return found + [("removed", path) for path in sorted(set(before) - set(after))]


def build_project(
    conn: sqlite3.Connection, config: Config, workspace: Path, name: str, index: CatalogIndex | None = None,
) -> ProjectHistory:
    """The commits for all program lineages of this name. The lineage with the most commits is `main`, the
    others are `variant-1`, `variant-2` and so on (ADR-0018). Raises ValueError if the name is not a program."""
    families = _program_lineages(conn, name)
    if not families:
        raise ValueError(f"No program lineage is called {name}.")
    history, built, exported = ProjectHistory(name), [], _Filter(conn, config, workspace)
    libraries, used = _Libraries(conn, config, workspace), set()
    index = index or CatalogIndex(conn)  # pass one in when building many projects
    for family in families:
        members = conn.execute(
            """SELECT m.hash, m.seq, m.best_date, m.date_ok, m.date_source FROM family_member m
               WHERE m.family_id=? ORDER BY m.seq""",
            (family["id"],),
        ).fetchall()
        commits, previous, tree = [], None, {}
        filename = lineage_filename(conn, config, [m["hash"] for m in members], name)
        for number, member in enumerate(members, 1):
            why = exported.reason(member["hash"])
            if why:
                history.skipped[why].add(member["hash"])
                continue
            found = _snapshot_of(conn, config, workspace, member, index)
            if found is None:
                history.skipped["not a program"].add(member["hash"])
                continue
            place, snapshot = found
            stamp, date_text, date_short = date_of(member, previous)
            previous = stamp
            files, dependencies = {}, []
            for rel, entry in _tree_paths(snapshot, filename):
                library = None if entry.how == "program" else libraries.find(entry.rel, entry.hash)
                if library:
                    used.add(library[0])
                    version = f"{library[1]}, version {library[2]} of {library[3]}"
                    dependencies.append(Dependency("library", library[0], entry.hash, version, library[1]))
                    continue
                why = exported.reason(entry.hash)
                if why:
                    history.skipped[why].add(entry.hash)
                    kind = "third-party" if why == "third-party code" else "not exported"
                    dependencies.append(Dependency(kind, rel, entry.hash, why))
                else:
                    files[rel] = entry.hash
            dependencies += [Dependency("standard", unit) for unit in snapshot.standard]
            dependencies += [Dependency("not found", "", "", gap) for gap in snapshot.gaps]
            commit = ProjectCommit(
                number, len(members), member["hash"], filename, stamp, date_text, date_short, place.path,
                files, _changes(tree, files), list(snapshot.gaps), list(snapshot.standard), dependencies,
                _is_headerless(conn, member["hash"]),
                {path: found for path, digest in files.items() if (found := _version_of(conn, digest))},
            )
            tree = files
            commits.append(commit)
        if commits:
            built.append(commits)
    built.sort(key=lambda commits: -len(commits))
    for index, commits in enumerate(built):
        history.branches["main" if index == 0 else f"variant-{index}"] = commits
    history.libraries = {n: libraries.built[n] for n in sorted(used)}
    return history


def _dependency_summary(dependencies: list[Dependency]) -> str:
    libraries = [f"{d.name} ({d.detail})" for d in dependencies if d.kind == "library"]
    parts = [f"library {', '.join(libraries)}"] if libraries else []
    for kind in ("third-party", "not exported", "standard", "not found"):
        count = sum(1 for d in dependencies if d.kind == kind)
        if count:
            parts.append(f"{count} {kind}")
    return "; ".join(parts)


def dependencies_text(
    commit: ProjectCommit, library_commits: dict[str, dict[str, str]] | None = None,
    folder_of_library: Callable[[str, str], str] | None = None,
) -> str:
    """The content of `DEPENDENCIES.TXT` for one commit. Everything the program used that is not a file of the
    tree is named here, so the list stays complete for what is left out. `library_commits` maps a library name
    and the hash of one of its contents to the commit that holds it, once the libraries are written. In one
    repository (ADR-0029) `folder_of_library` gives the folder of a library branch instead: a library is then
    named by folder, version and original, without a commit."""
    lines = [f"Dependencies of {commit.program[:12]} (version {commit.number} of {commit.total})", ""]
    apart = "a folder of their own" if folder_of_library else "a repository of their own"
    groups = (
        ("library", f"Own libraries ({apart})"), ("third-party", "Third-party, not exported"),
        ("not exported", "Not exported"), ("standard", "Standard units, not exported"), ("not found", "Not found"),
    )
    for kind, title in groups:
        found = [d for d in commit.dependencies if d.kind == kind]
        if found:
            lines.append(title + ":")
            for d in found:
                name, detail = d.name, d.detail
                held = (library_commits or {}).get(d.name, {}).get(d.hash)
                if folder_of_library and d.kind == "library":
                    name, detail = folder_of_library(d.name, d.branch), detail.removeprefix(f"{d.branch}, ")
                lines.append("  " + "  ".join(x for x in (name, d.hash, detail, f"commit {held}" if held else "") if x))
            lines.append("")
    if len(lines) == 2:
        lines.append("Nothing besides the files in this tree.")
    return "\n".join(lines).rstrip() + "\n"


def format_project(history: ProjectHistory) -> str:
    lines = []
    for branch, commits in history.branches.items():
        lines.append(f"{history.name}: branch {branch}, {len(commits)} commits")
        for commit in commits:
            gaps = f", {len(commit.gaps)} gaps" if commit.gaps else ""
            header = ", no header" if commit.headerless else ""
            lines.append(
                f"  version {commit.number}/{commit.total}  {commit.date_short}  {len(commit.tree)} files, "
                f"{len(commit.changes)} changed{gaps}{header}  (snapshot at {commit.place})"
            )
            if commit.dependencies:
                lines.append("      depends on: " + _dependency_summary(commit.dependencies))
            lines += [f"      {how:<7} {path}{change_label(commit, path)}" for how, path in commit.changes[:SHOWN_CHANGES]]
            if len(commit.changes) > SHOWN_CHANGES:
                lines.append(f"      ... {len(commit.changes) - SHOWN_CHANGES} more")
            lines += [f"      gap: {gap}" for gap in commit.gaps[:SHOWN_CHANGES]]
    if not history.branches:
        lines.append(f"{history.name}: nothing to export")
    for library, lib in history.libraries.items():
        branches = ", ".join(f"{b} {len(c)} commits" for b, c in lib.branches.items())
        lines.append(f"Library {library}: {branches}")
    for reason, hashes in sorted(history.skipped.items()):
        lines.append(f"Left out: {len(hashes)} contents, {reason}")
    return "\n".join(lines)
