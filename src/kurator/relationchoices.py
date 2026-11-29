"""What the owner says about two lineages: one history, a branch, or unrelated (ADR-0032).

Owner input, keyed by the content hashes of one version of each side, so that it survives `classify`. A choice
is stored only: histories and exports do not follow it yet.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .relations import Candidate, candidates
from .similarity import comparable_lines, jaccard

KINDS = ("same", "branch", "unrelated")


@dataclass
class Choice:
    first: str  # for a branch: the version of the parent that it forked from
    second: str  # for a branch: a version of the branch
    kind: str
    chosen_at: str
    first_family: int
    second_family: int
    first_name: str
    second_name: str


def choices(conn: sqlite3.Connection) -> list[Choice]:
    """The choices whose two contents lie in two lineages now."""
    rows = conn.execute(
        """SELECT r.first, r.second, r.kind, r.chosen_at, a.family_id AS first_family, b.family_id AS second_family,
                  f.name AS first_name, g.name AS second_name
           FROM lineage_relation r
           JOIN family_member a ON a.hash=r.first JOIN family f ON f.id=a.family_id
           JOIN family_member b ON b.hash=r.second JOIN family g ON g.id=b.family_id
           WHERE a.family_id<>b.family_id
           ORDER BY f.name, g.name, r.first, r.second"""
    ).fetchall()
    return [Choice(**dict(r)) for r in rows]


def open_candidates(conn: sqlite3.Connection) -> list[Candidate]:
    """The proposals about which the owner has said nothing."""
    decided = {frozenset((c.first_family, c.second_family)) for c in choices(conn)}
    return [c for c in candidates(conn) if frozenset((c.first_family, c.second_family)) not in decided]


def _lineage_of(conn: sqlite3.Connection, digest: str) -> sqlite3.Row:
    row = conn.execute(
        """SELECT f.id, f.name, f.language FROM family_member m JOIN family f ON f.id=m.family_id WHERE m.hash=?""",
        (digest,),
    ).fetchone()
    if row is None:
        raise ValueError("This content belongs to no lineage.")
    return row


def _versions(conn: sqlite3.Connection, family: int) -> list[str]:
    return [r["hash"] for r in conn.execute("SELECT hash FROM family_member WHERE family_id=? ORDER BY seq", (family,))]


def suggested_fork(conn: sqlite3.Connection, workspace: Path, parent: str, child: str) -> str:
    """The version of the parent's lineage that is most like the first version of the child's; the earliest of
    equally alike ones."""
    start = comparable_lines(conn, workspace, _versions(conn, _lineage_of(conn, child)["id"])[0])
    versions = _versions(conn, _lineage_of(conn, parent)["id"])
    return max(versions, key=lambda v: jaccard(comparable_lines(conn, workspace, v), start))


def _check_tree(conn: sqlite3.Connection, parent: int, child: int) -> None:
    """A lineage branches off one parent at most, and never off its own branch."""
    parents = {c.second_family: c for c in choices(conn) if c.kind == "branch"}
    if child in parents and parents[child].first_family != parent:
        raise ValueError(f"It is already a branch of {parents[child].first_name}. Take that back first.")
    current, seen = parent, set()
    while current in parents and current not in seen:
        seen.add(current)
        current = parents[current].first_family
        if current == child:
            raise ValueError("That would make a circle: the parent grew out of this lineage.")


def _remove(conn: sqlite3.Connection, one: int, other: int) -> None:
    conn.executemany(
        "DELETE FROM lineage_relation WHERE first=? AND second=?",
        [(c.first, c.second) for c in choices(conn) if {c.first_family, c.second_family} == {one, other}],
    )


def choose(
    conn: sqlite3.Connection, workspace: Path, a: str, b: str, kind: str, parent: str | None = None,
    fork: str | None = None,
) -> None:
    """Stores what the owner says about the lineages of the contents `a` and `b`, in place of an earlier choice.
    For a branch `parent` is `a` or `b`, and `fork` a version of the parent's lineage, else the suggested one.
    Raises ValueError for anything that makes no sense."""
    if kind not in KINDS:
        raise ValueError(f"Unknown kind of relation: {kind}")
    one, other = _lineage_of(conn, a), _lineage_of(conn, b)
    if one["id"] == other["id"]:
        raise ValueError("Both are versions of one lineage.")
    if one["language"] != other["language"]:
        raise ValueError("Only lineages of one language can be related.")
    first, second = a, b
    if kind == "branch":
        if parent not in (a, b):
            raise ValueError("Say which of the two is the parent.")
        child = b if parent == a else a
        trunk, branch = _lineage_of(conn, parent)["id"], _lineage_of(conn, child)["id"]
        if fork is not None and fork not in _versions(conn, trunk):
            raise ValueError("The branch must start at a version of the parent.")
        _check_tree(conn, trunk, branch)
        first = fork or suggested_fork(conn, workspace, parent, child)
        second = _versions(conn, branch)[0]
    _remove(conn, one["id"], other["id"])
    conn.execute(
        "INSERT OR REPLACE INTO lineage_relation(first, second, kind, chosen_at) VALUES (?,?,?,?)",
        (first, second, kind, datetime.now().isoformat(timespec="seconds")),
    )


def clear(conn: sqlite3.Connection, a: str, b: str) -> None:
    """Takes back what was said about the lineages of these two contents."""
    _remove(conn, _lineage_of(conn, a)["id"], _lineage_of(conn, b)["id"])
