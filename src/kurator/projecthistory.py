"""The history of a project (ADR-0027): one commit per version of the program file, each with the snapshot
that `restore` (ADR-0019) puts together for that version.

This module only builds the list of commits and their trees. Nothing here writes a repository or changes the
catalog. Dates, the choice of lineages and what is left out follow the single-file export (ADR-0018).
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .gitexport import date_of, lineage_filename, reason_to_skip, to_text
from .restore import ELSEWHERE, Place, Snapshot, find_places, plan_snapshot
from .scan import blob_path
from .textcodec import encoding_of

EXPORTED_KINDS = ("source",)
SHOWN_CHANGES = 8


@dataclass
class ProjectCommit:
    number: int
    total: int
    program: str  # hash of the version of the program file
    timestamp: int
    date_text: str
    date_short: str
    place: str  # where the snapshot was taken
    tree: dict[str, str] = field(default_factory=dict)  # path -> hash of the original
    changes: list[tuple[str, str]] = field(default_factory=list)  # (added | changed | removed, path)
    gaps: list[str] = field(default_factory=list)
    standard: list[str] = field(default_factory=list)


@dataclass
class ProjectHistory:
    name: str
    branches: dict[str, list[ProjectCommit]] = field(default_factory=dict)
    skipped: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))  # reason -> hashes


def _program_lineages(conn: sqlite3.Connection, name: str) -> list[sqlite3.Row]:
    """The lineages of this name whose newest file is a program, like `find_places` counts a program."""
    return conn.execute(
        """SELECT f.id FROM family f WHERE UPPER(f.name)=UPPER(?) AND EXISTS (
             SELECT 1 FROM family_member m JOIN pascal_module p ON p.hash=m.hash
             WHERE m.family_id=f.id AND (p.decl_kind IN ('program','library') OR (p.decl_kind IS NULL AND p.uses<>'[]')))
           ORDER BY f.language, f.lineage""",
        (name,),
    ).fetchall()


def _snapshot_of(conn, config: Config, workspace: Path, member: sqlite3.Row) -> tuple[Place, Snapshot] | None:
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
        snapshot = plan_snapshot(conn, config, workspace, place, companions=False)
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


def _tree_paths(snapshot: Snapshot, filename: str) -> dict[str, str]:
    """The path of each file in the project tree, from the entries of a snapshot. The program lies at the root
    under the name of its lineage, because its versions were found under different names. What lies in its folder
    keeps its place below it, so the paths do not depend on the archive that the snapshot was taken from.
    Files from elsewhere in the archive keep their path under `_archive/`."""
    program = next(e for e in snapshot.entries if e.how == "program")
    folder = program.rel.rsplit("/", 1)[0] + "/" if "/" in program.rel else ""
    paths = {}
    for entry in snapshot.entries:
        if entry is program:
            paths[filename] = entry.hash
        elif entry.rel.startswith(ELSEWHERE + "/") or not folder:
            paths[entry.rel] = entry.hash
        elif entry.rel.startswith(folder):
            paths[entry.rel[len(folder):]] = entry.hash
        else:
            paths["_archive/" + entry.rel] = entry.hash
    return paths


def _changes(before: dict[str, str], after: dict[str, str]) -> list[tuple[str, str]]:
    found = [("added" if path not in before else "changed", path) for path in sorted(after) if before.get(path) != after[path]]
    return found + [("removed", path) for path in sorted(set(before) - set(after))]


def build_project(conn: sqlite3.Connection, config: Config, workspace: Path, name: str) -> ProjectHistory:
    """The commits for all program lineages of this name. The lineage with the most commits is `main`, the
    others are `variant-1`, `variant-2` and so on (ADR-0018). Raises ValueError if the name is not a program."""
    families = _program_lineages(conn, name)
    if not families:
        raise ValueError(f"No program lineage is called {name}.")
    history, built, exported = ProjectHistory(name), [], _Filter(conn, config, workspace)
    for family in families:
        members = conn.execute(
            """SELECT m.hash, m.seq, m.best_date, m.date_ok, m.date_source FROM family_member m
               WHERE m.family_id=? ORDER BY m.seq""",
            (family["id"],),
        ).fetchall()
        commits, previous, tree = [], None, {}
        filename = lineage_filename(conn, [m["hash"] for m in members], name)
        for number, member in enumerate(members, 1):
            why = exported.reason(member["hash"])
            if why:
                history.skipped[why].add(member["hash"])
                continue
            found = _snapshot_of(conn, config, workspace, member)
            if found is None:
                history.skipped["not a program"].add(member["hash"])
                continue
            place, snapshot = found
            stamp, date_text, date_short = date_of(member, previous)
            previous = stamp
            files = {}
            for rel, digest in _tree_paths(snapshot, filename).items():
                why = exported.reason(digest)
                if why:
                    history.skipped[why].add(digest)
                else:
                    files[rel] = digest
            commit = ProjectCommit(
                number, len(members), member["hash"], stamp, date_text, date_short, place.path,
                files, _changes(tree, files), list(snapshot.gaps), list(snapshot.standard),
            )
            tree = files
            commits.append(commit)
        if commits:
            built.append(commits)
    built.sort(key=lambda commits: -len(commits))
    for index, commits in enumerate(built):
        history.branches["main" if index == 0 else f"variant-{index}"] = commits
    return history


def format_project(history: ProjectHistory) -> str:
    lines = []
    for branch, commits in history.branches.items():
        lines.append(f"{history.name}: branch {branch}, {len(commits)} commits")
        for commit in commits:
            gaps = f", {len(commit.gaps)} gaps" if commit.gaps else ""
            lines.append(
                f"  version {commit.number}/{commit.total}  {commit.date_short}  {len(commit.tree)} files, "
                f"{len(commit.changes)} changed{gaps}  (snapshot at {commit.place})"
            )
            lines += [f"      {how:<7} {path}" for how, path in commit.changes[:SHOWN_CHANGES]]
            if len(commit.changes) > SHOWN_CHANGES:
                lines.append(f"      ... {len(commit.changes) - SHOWN_CHANGES} more")
            lines += [f"      gap: {gap}" for gap in commit.gaps[:SHOWN_CHANGES]]
    if not history.branches:
        lines.append(f"{history.name}: nothing to export")
    for reason, hashes in sorted(history.skipped.items()):
        lines.append(f"Left out: {len(hashes)} contents, {reason}")
    return "\n".join(lines)
