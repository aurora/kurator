"""Libraries for the tidy archive (ADR-0020): own units that several programs use are kept apart from the projects.

A unit is found by its file name, as the compiler finds it. Every version of it lies in a numbered folder, so
files with the same name do not collide. The owner confirms the list, and then each version has a placement.
"""

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from .config import Config
from .restore import safe_rel
from .tidynames import names_of

OWN = ("own", "group", "likely_own")
MIN_DIGITS = 2


@dataclass
class Version:
    hash: str
    label: str  # the folder of this version: 03, or variant-1/03
    filename: str
    authorship: str | None
    path: str
    date: str | None

    @property
    def rel(self) -> str:
        return f"{self.label}/{safe_rel(self.filename)}"


@dataclass
class Library:
    name: str
    users: int  # programs that use it
    category: str
    versions: list[Version] = field(default_factory=list)  # the versions not placed or removed yet


def _basis(name: str) -> str:
    return f"library {name}"


def _users(conn: sqlite3.Connection) -> Counter:
    """For each unit name, how many different programs use it."""
    count: Counter = Counter()
    for row in conn.execute(
        "SELECT DISTINCT hash, uses FROM pascal_module WHERE decl_kind='program' OR (decl_kind IS NULL AND uses<>'[]')"
    ):
        count.update({name.upper() for name in json.loads(row["uses"])})
    return count


def find_libraries(conn: sqlite3.Connection, config: Config) -> list[Library]:
    """The units that at least `library_min_programs` programs use, with their own versions that are not
    placed or removed yet. Version numbers are counted over all versions, so a number does not change when
    another version is placed or removed. Biggest library first."""
    if config.library_min_programs <= 0:
        return []
    users = _users(conn)
    wanted = {name for name, n in users.items() if n >= config.library_min_programs}
    own = ",".join("?" * len(OWN))
    rows = conn.execute(
        f"""SELECT l.hash, l.logical_path, l.name FROM location l JOIN blob b ON b.hash=l.hash
            WHERE b.kind='source' AND b.size>0 AND b.authorship IN ({own}) ORDER BY l.logical_path""",
        OWN,
    ).fetchall()
    blobs = {r["hash"]: r["authorship"] for r in conn.execute("SELECT hash, authorship FROM blob")}
    paths = defaultdict(list)
    for r in conn.execute("SELECT hash, logical_path FROM location"):
        paths[r["hash"]].append(r["logical_path"])
    patterns = config.sensitive_regexes()
    sensitive = {h for h, ps in paths.items() if any(p.search(x) for x in ps for p in patterns)}
    family = {r["hash"]: r for r in conn.execute(
        "SELECT hash, family_id, seq, best_date, date_ok FROM family_member"
    )}
    placed = {r["hash"] for r in conn.execute("SELECT hash FROM placement")}
    chosen = names_of(conn, "library")
    rejected = defaultdict(set)
    for r in conn.execute("SELECT rule, hash FROM tidy_exception WHERE rule LIKE 'library %'"):
        rejected[r["rule"]].add(r["hash"])

    found: dict[str, dict[str, tuple]] = defaultdict(dict)  # unit -> hash -> (file name, first place)
    for row in rows:
        name = row["name"]
        if not name.upper().endswith(".PAS") or row["hash"] in sensitive:
            continue
        stem = name[:-4].upper()
        if stem in wanted:
            found[stem].setdefault(row["hash"], (name, row["logical_path"]))
    libraries = []
    for stem, contents in found.items():
        groups: dict = defaultdict(list)
        for digest, (name, path) in contents.items():
            member = family.get(digest)
            groups[member["family_id"] if member else None].append((digest, name, path, member))
        ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0] is None, kv[0] or 0))
        versions = []
        for index, (_, group) in enumerate(ordered):
            group.sort(key=lambda g: (g[3]["seq"] if g[3] else 0, g[2], g[0]))
            width = max(MIN_DIGITS, len(str(len(group))))
            for number, (digest, name, path, member) in enumerate(group, 1):
                label = f"{number:0{width}d}" if index == 0 else f"variant-{index}/{number:0{width}d}"
                date = member["best_date"] if member and member["date_ok"] else None
                versions.append(Version(digest, label, name, blobs[digest], path, date))
        listed = [v for v in versions if v.hash not in placed and v.hash not in rejected.get(_basis(stem), ())]
        if listed:
            category = config.tidy_categories["own_libraries"].format(
                library=safe_rel(chosen.get(stem, stem)), package=safe_rel(chosen.get(stem, stem)), publisher=""
            )
            libraries.append(Library(stem, users[stem], category, listed))
    return sorted(libraries, key=lambda lib: (-len(lib.versions), lib.name))


def get_library(conn: sqlite3.Connection, config: Config, name: str) -> Library | None:
    return next((lib for lib in find_libraries(conn, config) if lib.name == name.upper()), None)


def library_members(conn: sqlite3.Connection, config: Config) -> set[str]:
    """The contents that a library would take, so that a project does not take them too."""
    return {v.hash for lib in find_libraries(conn, config) for v in lib.versions}


def confirm_library(conn: sqlite3.Connection, config: Config, name: str, hashes: list[str]) -> tuple[int, int]:
    """Places the chosen versions in their numbered folders. Returns (placed, skipped): a content that is not in
    the current list of this library is skipped."""
    library = get_library(conn, config, name)
    if library is None:
        raise ValueError("This library has nothing left to place.")
    current = {v.hash: v for v in library.versions}
    chosen = [h for h in dict.fromkeys(hashes) if h in current]
    now = datetime.now().isoformat(timespec="seconds")
    for digest in chosen:
        conn.execute(
            "INSERT OR REPLACE INTO placement(hash, folder, rel, basis, placed_at) VALUES (?,?,?,?,?)",
            (digest, library.category, current[digest].rel, _basis(library.name), now),
        )
    return len(chosen), len(set(hashes)) - len(chosen)


def reject_library(conn: sqlite3.Connection, name: str, hashes: list[str]) -> None:
    conn.executemany("INSERT OR IGNORE INTO tidy_exception VALUES (?,?)", [(_basis(name.upper()), h) for h in hashes])


def clear_library_exceptions(conn: sqlite3.Connection, name: str) -> None:
    conn.execute("DELETE FROM tidy_exception WHERE rule=?", (_basis(name.upper()),))


def undo_library(conn: sqlite3.Connection, name: str) -> int:
    return conn.execute("DELETE FROM placement WHERE basis=?", (_basis(name.upper()),)).rowcount


def library_counts(conn: sqlite3.Connection, name: str) -> tuple[int, int]:
    """(placed by this library, removed from its list)."""
    basis = _basis(name.upper())
    placed = conn.execute("SELECT COUNT(*) FROM placement WHERE basis=?", (basis,)).fetchone()[0]
    removed = conn.execute("SELECT COUNT(*) FROM tidy_exception WHERE rule=?", (basis,)).fetchone()[0]
    return placed, removed
