"""Placements for the tidy archive (ADR-0020): path rules, their hits, and what the owner confirms.

A rule is a pattern over the logical path and the folder it suggests. Its hits are proposals. Confirming
stores a placement for each chosen content, keyed by the content hash, so it survives every rebuild.
"""

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from .restore import safe_rel


@dataclass
class Rule:
    pattern: str
    category: str
    regex: re.Pattern
    anchor: str


@dataclass
class Hit:
    hash: str
    rel: str  # the path inside the category folder
    path: str  # the place that matched
    kind: str | None


def glob_regex(pattern: str) -> re.Pattern:
    """`**` matches anything, `*` and `?` stay inside one folder or archive. Case does not matter."""
    out, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("(?:[^/!]|!(?!/))*")  # a name may hold "!", but not the "!/" that opens an archive
            index += 1
        elif pattern[index] == "?":
            out.append("(?:[^/!]|!(?!/))")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(out), re.I)


def anchor_of(pattern: str) -> str:
    """The folders before the first wildcard. The path inside the category starts after them."""
    cut = min((i for i in (pattern.find("*"), pattern.find("?")) if i >= 0), default=len(pattern))
    prefix = pattern[:cut]
    return prefix[: prefix.rfind("/") + 1]


def compile_rules(settings: list[dict]) -> list[Rule]:
    return [Rule(r["pattern"], r["category"], glob_regex(r["pattern"]), anchor_of(r["pattern"])) for r in settings]


def _inside(rule: Rule, path: str) -> str:
    rest = path[len(rule.anchor):] if path.upper().startswith(rule.anchor.upper()) else path
    return safe_rel(rest)  # an archive stays a folder named with its "!", so the archive file and its members differ


def find_hits(conn: sqlite3.Connection, rules: list[Rule]) -> list[list[Hit]]:
    """For each rule, the contents it would place: not damaged, not placed, not rejected, and not already hit
    by an earlier rule. A content is one hit, at the first place that matches."""
    placed = {r["hash"] for r in conn.execute("SELECT hash FROM placement")}
    rejected = {(r["rule"], r["hash"]) for r in conn.execute("SELECT rule, hash FROM tidy_exception")}
    places = conn.execute(
        """SELECT l.hash, l.logical_path, b.kind FROM location l JOIN blob b ON b.hash=l.hash
           WHERE b.kind IS NOT 'damaged' ORDER BY l.logical_path"""
    ).fetchall()
    claimed: set[str] = set()
    result = []
    for rule in rules:
        hits, seen = [], set()
        for row in places:
            digest = row["hash"]
            if digest in placed or digest in claimed or digest in seen or (rule.pattern, digest) in rejected:
                continue
            if rule.regex.fullmatch(row["logical_path"]):
                seen.add(digest)
                hits.append(Hit(digest, _inside(rule, row["logical_path"]), row["logical_path"], row["kind"]))
        claimed |= seen
        result.append(hits)
    return result


def confirm_hits(
    conn: sqlite3.Connection, rule: Rule, hashes: list[str], rules: list[Rule] | None = None
) -> tuple[int, int]:
    """Places the chosen contents. Returns (placed, skipped): a content that is not a current hit of this rule
    is skipped. With `rules`, the hits are those of the whole list, so an earlier rule keeps its contents."""
    every = rules or [rule]
    current = {h.hash: h for h in find_hits(conn, every)[[r.pattern for r in every].index(rule.pattern)]}
    chosen = [h for h in dict.fromkeys(hashes) if h in current]
    now = datetime.now().isoformat(timespec="seconds")
    for digest in chosen:
        conn.execute(
            "INSERT OR REPLACE INTO placement(hash, folder, rel, basis, placed_at) VALUES (?,?,?,?,?)",
            (digest, rule.category, current[digest].rel, f"path rule {rule.pattern}", now),
        )
    return len(chosen), len(set(hashes)) - len(chosen)


def reject_hits(conn: sqlite3.Connection, rule: Rule, hashes: list[str]) -> None:
    conn.executemany("INSERT OR IGNORE INTO tidy_exception VALUES (?,?)", [(rule.pattern, h) for h in hashes])


def clear_exceptions(conn: sqlite3.Connection, rule: Rule) -> None:
    conn.execute("DELETE FROM tidy_exception WHERE rule=?", (rule.pattern,))


def remove_placement(conn: sqlite3.Connection, digest: str) -> None:
    conn.execute("DELETE FROM placement WHERE hash=?", (digest,))


def placed_count(conn: sqlite3.Connection, rule: Rule) -> int:
    """How many contents this rule has placed."""
    return conn.execute("SELECT COUNT(*) FROM placement WHERE basis=?", (f"path rule {rule.pattern}",)).fetchone()[0]


def exception_count(conn: sqlite3.Connection, rule: Rule) -> int:
    return conn.execute("SELECT COUNT(*) FROM tidy_exception WHERE rule=?", (rule.pattern,)).fetchone()[0]


def undo_rule(conn: sqlite3.Connection, rule: Rule) -> int:
    """Takes back the placements this rule made. Returns how many."""
    return conn.execute("DELETE FROM placement WHERE basis=?", (f"path rule {rule.pattern}",)).rowcount
