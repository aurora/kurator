"""Pairs of lineages with different names that share much code (ADR-0032).

`classify` derives them with their evidence. They are proposals: nothing here changes a lineage. The kind that
is suggested follows simple rules, and the thresholds are not proven yet.
"""

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from .similarity import comparable_lines, jaccard
from .tidylibraries import unit_users

MIN_SHARED = 20  # lines both files hold
MIN_SIMILARITY = 0.3  # shared lines as a part of all lines of both (as within one name, ADR-0005)
MIN_CONTAINMENT = 0.6  # shared lines as a part of the smaller file
COPY = 0.95
MIN_LINE = 8  # shorter lines say too little to look for partners
COMMON = 60  # a line that more contents hold says nothing
MIN_HINTS = 10  # telling lines two files must share before they are compared in full

KINDS = {"copy": "renamed copy", "successor": "successor", "branch": "branch", "shared": "shared code only"}


@dataclass
class _Lineage:
    name: str
    program: bool
    first: str | None  # the dates of the first and last version that has one
    last: str | None
    folders: set[tuple[str, str]]


@dataclass
class Candidate:
    first: str  # the most alike versions: one of the older lineage, one of the other
    second: str
    similarity: float
    containment: float
    shared: int
    kind: str
    same_folder: bool
    users_first: int  # programs that use the name
    users_second: int
    first_family: int = 0
    second_family: int = 0
    first_name: str = ""
    second_name: str = ""


def _lineages(conn: sqlite3.Connection) -> dict[int, _Lineage]:
    found = {}
    for row in conn.execute(
        """SELECT f.id, f.name, p.decl_kind, p.uses,
                  (SELECT MIN(best_date) FROM family_member x WHERE x.family_id=f.id AND x.date_ok) AS first,
                  (SELECT MAX(best_date) FROM family_member x WHERE x.family_id=f.id AND x.date_ok) AS last
           FROM family f
           JOIN family_member m ON m.family_id=f.id
             AND m.seq=(SELECT MAX(seq) FROM family_member WHERE family_id=f.id)
           LEFT JOIN pascal_module p ON p.hash=m.hash"""
    ):
        program = row["decl_kind"] in ("program", "library") or (row["decl_kind"] is None and row["uses"] not in (None, "[]"))
        found[row["id"]] = _Lineage(row["name"], program, row["first"], row["last"], set())
    for row in conn.execute(
        "SELECT m.family_id, l.source, l.logical_path FROM family_member m JOIN location l ON l.hash=m.hash"
    ):
        found[row["family_id"]].folders.add((row["source"], row["logical_path"].rsplit("/", 1)[0]))
    return found


def _series(first: str, second: str) -> bool:
    """True for names that differ in a trailing number only."""
    stems = {re.sub(r"[_-]?\d+[A-Z]?$", "", name.upper()) for name in (first, second)}
    return len(stems) == 1 and "" not in stems


def _suggest(similarity: float, containment: float, first: _Lineage, second: _Lineage, users: tuple[int, int]) -> str:
    """The weakest claim wherever the evidence is missing."""
    if similarity >= COPY:
        return "copy"
    if containment < MIN_CONTAINMENT or (first.program and second.program and not _series(first.name, second.name)):
        return "shared"
    dated = first.first is not None and second.first is not None
    overlap = dated and first.first <= second.last and second.first <= first.last
    if all(users) or overlap:
        return "branch"
    return "successor" if dated and second.first > first.last else "shared"


def _best_pairs(members: dict[str, sqlite3.Row], sets: dict[str, frozenset[str]]) -> dict[tuple[int, int], tuple]:
    """For each pair of lineages of one language and different names with much shared code: (similarity,
    containment, shared lines, content, content) of the most alike versions. Only contents that share telling
    lines are compared, not every pair."""
    index = defaultdict(list)
    for digest in sorted(sets):
        for line in sets[digest]:
            if len(line) >= MIN_LINE:
                index[line].append(digest)
    best: dict[tuple[int, int], tuple] = {}
    for digest in sorted(sets):
        mine = members[digest]
        hints = Counter()
        for line in sets[digest]:
            holders = index.get(line, ())
            if len(holders) <= COMMON:
                hints.update(
                    other for other in holders
                    if other > digest and members[other]["family_id"] != mine["family_id"]
                    and members[other]["language"] == mine["language"]
                    and members[other]["name"].upper() != mine["name"].upper()
                )
        for other, count in sorted(hints.items()):
            if count < MIN_HINTS:
                continue
            first, second = sets[digest], sets[other]
            shared = len(first & second)
            if shared < MIN_SHARED:
                continue
            similarity, containment = jaccard(first, second), shared / min(len(first), len(second))
            if similarity < MIN_SIMILARITY and containment < MIN_CONTAINMENT:
                continue
            pair = tuple(sorted((mine["family_id"], members[other]["family_id"])))
            found = (similarity, containment, shared, digest, other)
            if pair not in best or found[:3] > best[pair][:3]:
                best[pair] = found
    return best


def find_candidates(conn: sqlite3.Connection, workspace: Path) -> int:
    """Replaces the proposals with those of the lineages as they are now. Returns how many there are."""
    conn.execute("DELETE FROM relation_candidate")
    members = {
        r["hash"]: r for r in conn.execute(
            "SELECT m.hash, m.family_id, f.name, f.language FROM family_member m JOIN family f ON f.id=m.family_id"
        )
    }
    sets = {digest: comparable_lines(conn, workspace, digest) for digest in members}
    lineages, users = _lineages(conn), unit_users(conn)
    rows = []
    for similarity, containment, shared, one, other in _best_pairs(members, sets).values():
        # The older lineage comes first; one without a date comes last.
        ordered = sorted((one, other), key=lambda d: (
            lineages[members[d]["family_id"]].first or "9999", members[d]["name"], members[d]["family_id"]
        ))
        first, second = (lineages[members[d]["family_id"]] for d in ordered)
        used = (users.get(first.name.upper(), 0), users.get(second.name.upper(), 0))
        rows.append((
            *ordered, similarity, containment, shared, _suggest(similarity, containment, first, second, used),
            int(bool(first.folders & second.folders)), *used,
        ))
    conn.executemany("INSERT INTO relation_candidate VALUES (?,?,?,?,?,?,?,?,?)", sorted(rows))
    return len(rows)


def candidates(conn: sqlite3.Connection) -> list[Candidate]:
    """The proposals whose two contents lie in two lineages now, the most alike first."""
    rows = conn.execute(
        """SELECT c.*, a.family_id AS first_family, b.family_id AS second_family, f.name AS first_name,
                  g.name AS second_name
           FROM relation_candidate c
           JOIN family_member a ON a.hash=c.first JOIN family f ON f.id=a.family_id
           JOIN family_member b ON b.hash=c.second JOIN family g ON g.id=b.family_id
           WHERE a.family_id<>b.family_id
           ORDER BY c.similarity DESC, c.shared DESC, f.name, g.name, c.first, c.second"""
    ).fetchall()
    return [Candidate(**{**dict(r), "same_folder": bool(r["same_folder"])}) for r in rows]
