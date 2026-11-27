"""Which lineages make up a project: the names the owner gave and the lineages they excluded (ADR-0030).

A choice is owner input, keyed by content hash. It is written for every version a lineage has at that moment,
and a lineage takes the choice of its versions, so a choice survives `classify` and a split.
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from .tidynames import valid_name

# A lineage is a program lineage if its newest file is a program: it declares a program or library, or it
# declares nothing and has a uses clause (ADR-0027, ADR-0028).
_PROGRAM_LINEAGES = """SELECT f.id, f.name, f.language, f.lineage FROM family f
    JOIN family_member m ON m.family_id=f.id
      AND m.seq=(SELECT MAX(seq) FROM family_member WHERE family_id=f.id)
    JOIN pascal_module p ON p.hash=m.hash
    WHERE f.id IN ({marks})
      AND (p.decl_kind IN ('program','library') OR (p.decl_kind IS NULL AND p.uses<>'[]'))
    ORDER BY f.language, f.name, f.lineage"""


@dataclass(frozen=True)
class Choice:
    name: str | None = None
    excluded: bool = False
    conflict: tuple[str, ...] = ()  # what the versions say, when they do not agree


def _said(name: str | None, excluded: int) -> str:
    return "excluded" if excluded else name


def _choices(conn: sqlite3.Connection) -> dict[int, Choice]:
    """The lineages that have a choice."""
    found = defaultdict(set)
    for row in conn.execute(
        "SELECT m.family_id, c.name, c.excluded FROM project_choice c JOIN family_member m ON m.hash=c.hash"
    ):
        found[row["family_id"]].add((row["name"], row["excluded"]))
    result = {}
    for family, said in found.items():
        if len(said) > 1:
            result[family] = Choice(conflict=tuple(sorted(_said(*s) for s in said)))
        else:
            name, excluded = next(iter(said))
            result[family] = Choice(name, bool(excluded))
    return result


def choice_of(conn: sqlite3.Connection, family_id: int) -> Choice:
    return _choices(conn).get(family_id, Choice())


def program_lineages(conn: sqlite3.Connection, ids: list[int]) -> list[sqlite3.Row]:
    """Those of these lineages that are program lineages."""
    if not ids:
        return []
    return conn.execute(_PROGRAM_LINEAGES.format(marks=",".join("?" * len(ids))), ids).fetchall()


@dataclass
class Members:
    lineages: list[int]  # the program lineages of the project
    chosen: str  # the name as the owner spelled it, empty if no lineage was named
    notes: list[str]  # lineages that were asked for by this name and are left out, and why


def project_lineages(conn: sqlite3.Connection, name: str) -> Members:
    """The program lineages of the project of this name, without regard to case: those the owner gave the name,
    and those with this lineage name that have no choice. Raises ValueError if no lineage ever had the name."""
    wanted = name.upper()
    choices = _choices(conn)
    own = {r["id"] for r in conn.execute("SELECT id, name FROM family") if r["name"].upper() == wanted}
    named = {
        family for family, c in choices.items()
        if any(said.upper() == wanted for said in ((c.name,) if c.name else c.conflict))
    }
    result = Members([], "", [])
    spellings = []
    for family in program_lineages(conn, sorted(own | named)):
        choice = choices.get(family["id"], Choice())
        label = f"lineage {family['name']} {family['lineage']} ({family['language']})"
        if choice.conflict:
            result.notes.append(
                f"{label}: its versions carry different choices ({', '.join(choice.conflict)}); left out until you choose again"
            )
        elif choice.excluded:
            result.notes.append(f"{label}: excluded by you")
        elif choice.name and choice.name.upper() != wanted:
            result.notes.append(f"{label}: belongs to project {choice.name}")
        else:
            result.lineages.append(family["id"])
            if choice.name:
                spellings.append(choice.name)
    if not result.lineages and not result.notes:
        raise ValueError(f"No program lineage is called {name}.")
    result.chosen = min(spellings, default="")
    return result


def _versions(conn: sqlite3.Connection, digest: str) -> list[str]:
    """The versions of the program lineage of this content. Raises ValueError if it has none."""
    row = conn.execute("SELECT family_id FROM family_member WHERE hash=?", (digest,)).fetchone()
    if row is None or not program_lineages(conn, [row["family_id"]]):
        raise ValueError("Only the lineage of a program can be named or excluded.")
    return [r["hash"] for r in conn.execute("SELECT hash FROM family_member WHERE family_id=?", (row["family_id"],))]


def _write(conn: sqlite3.Connection, digest: str, name: str | None, excluded: bool) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT OR REPLACE INTO project_choice(hash, name, excluded, chosen_at) VALUES (?,?,?,?)",
        [(version, name, int(excluded), now) for version in _versions(conn, digest)],
    )


def set_project_name(conn: sqlite3.Connection, digest: str, name: str) -> None:
    _write(conn, digest, valid_name(name), False)


def exclude_project(conn: sqlite3.Connection, digest: str) -> None:
    _write(conn, digest, None, True)


def clear_project_choice(conn: sqlite3.Connection, digest: str) -> None:
    conn.executemany("DELETE FROM project_choice WHERE hash=?", [(v,) for v in _versions(conn, digest)])
