"""Rules from annotations: a text pattern and a meaning (ADR-0012).

A rule searches the catalog for the same evidence. Its hits are suggestions. Only the owner's
confirmation turns a hit into an annotation, and annotations feed authorship and dating.
"""

import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .annotations import MEANINGS, add_annotation
from .preview import decode_text, looks_like_text
from .scan import blob_path

ANY_NUMBER = "<n>"
MIN_LITERAL = 4
MAX_PATTERN = 200
SEARCHED_KINDS = ("source", "text", "document", "config")
MAX_SEARCHED_BYTES = 1_000_000
# Meanings that propose the same thing can contradict each other. Origin and licence do not.
_DIMENSIONS = {"owner": "authorship", "author": "authorship", "year": "year"}


@dataclass(frozen=True)
class Hit:
    rule_id: int
    meaning: str
    digest: str
    start: int
    end: int
    before: str
    matched: str
    after: str


def text_of(workspace: Path, digest: str) -> str | None:
    """The text exactly as the preview shows it, so offsets agree. None for anything that is not text."""
    path = blob_path(workspace, digest)
    if not path.is_file():
        return None
    data = path.read_bytes()
    return decode_text(data) if looks_like_text(data) else None


def pattern_from_text(text: str, any_number: bool) -> str:
    pattern = " ".join(text.split())
    return re.sub(r"\d+", ANY_NUMBER, pattern) if any_number else pattern


def compile_pattern(pattern: str) -> re.Pattern:
    """Literal text. Spaces match any run of blanks, a number marker matches any digits. One line only."""
    def literal(part: str) -> str:
        return r"[ \t]+".join(re.escape(word) for word in part.split(" "))

    regex = r"\d+".join(literal(part) for part in pattern.split(ANY_NUMBER))
    if pattern[:1].isalnum():
        regex = r"(?<!\w)" + regex
    if pattern[-1:].isalnum():
        regex += r"(?!\w)"
    return re.compile(regex, re.I)


def normalise_pattern(pattern: str, meaning: str) -> str:
    """The pattern as it is stored, or ValueError if it is not acceptable."""
    if meaning not in MEANINGS:
        raise ValueError(f"Unknown meaning: {meaning}")
    if "\n" in pattern or "\r" in pattern:
        raise ValueError("A pattern covers one line")
    pattern = " ".join(pattern.split())
    if len(pattern) > MAX_PATTERN:
        raise ValueError(f"A pattern has at most {MAX_PATTERN} characters")
    if len(pattern.replace(ANY_NUMBER, "").replace(" ", "")) < MIN_LITERAL:
        raise ValueError(f"A pattern needs at least {MIN_LITERAL} characters besides the number marker")
    return pattern


def create_rule(conn: sqlite3.Connection, pattern: str, meaning: str) -> int:
    pattern = normalise_pattern(pattern, meaning)
    conn.execute(
        "INSERT INTO note_rule(pattern, meaning, created_at) VALUES (?,?,?) ON CONFLICT(pattern, meaning) DO NOTHING",
        (pattern, meaning, datetime.now().isoformat(timespec="seconds")),
    )
    return conn.execute("SELECT id FROM note_rule WHERE pattern=? AND meaning=?", (pattern, meaning)).fetchone()["id"]


def list_rules(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM note_rule ORDER BY id").fetchall()


def get_rule(conn: sqlite3.Connection, rule_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM note_rule WHERE id=?", (rule_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown rule")
    return row


def delete_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute("DELETE FROM rule_exception WHERE rule_id=?", (rule_id,))
    conn.execute("DELETE FROM note_rule WHERE id=?", (rule_id,))


def reject_hits(conn: sqlite3.Connection, rule_id: int, hashes: list[str]) -> None:
    """The rule does not suggest these contents again."""
    get_rule(conn, rule_id)
    conn.executemany("INSERT OR IGNORE INTO rule_exception VALUES (?,?)", [(rule_id, digest) for digest in hashes])


def clear_exceptions(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute("DELETE FROM rule_exception WHERE rule_id=?", (rule_id,))


def exception_count(conn: sqlite3.Connection, rule_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM rule_exception WHERE rule_id=?", (rule_id,)).fetchone()[0]


def _hit(rule: sqlite3.Row, digest: str, text: str, found: re.Match) -> Hit:
    line_start = text.rfind("\n", 0, found.start()) + 1
    line_end = text.find("\n", found.end())
    line_end = len(text) if line_end < 0 else line_end
    return Hit(
        rule["id"], rule["meaning"], digest, found.start(), found.end(),
        text[line_start:found.start()][-80:], found.group(), text[found.end():line_end][:80],
    )


def scan_hits(
    conn: sqlite3.Connection, rules: list[sqlite3.Row], load_text: Callable[[str], str | None]
) -> dict[int, list[Hit]]:
    """Pending hits per rule: the first match in each content, unless rejected or already marked there.
    Every content is read once, however many rules there are."""
    if not rules:
        return {}
    compiled = {rule["id"]: compile_pattern(rule["pattern"]) for rule in rules}
    rejected = {(r["rule_id"], r["hash"]) for r in conn.execute("SELECT rule_id, hash FROM rule_exception")}
    marked = defaultdict(list)
    for row in conn.execute("SELECT hash, start, end, meaning FROM annotation"):
        marked[row["hash"]].append((row["start"], row["end"], row["meaning"]))
    kinds = ",".join("?" * len(SEARCHED_KINDS))
    candidates = conn.execute(
        f"SELECT hash FROM blob WHERE kind IN ({kinds}) AND size<=? ORDER BY hash", (*SEARCHED_KINDS, MAX_SEARCHED_BYTES)
    ).fetchall()
    found: dict[int, list[Hit]] = defaultdict(list)
    for candidate in candidates:
        digest = candidate["hash"]
        text = load_text(digest)
        if text is None:
            continue
        for rule in rules:
            if (rule["id"], digest) in rejected:
                continue
            match = compiled[rule["id"]].search(text)
            if match is None:
                continue
            if any(m == rule["meaning"] and s < match.end() and match.start() < e for s, e, m in marked[digest]):
                continue
            found[rule["id"]].append(_hit(rule, digest, text, match))
    return dict(found)


def confirm_hits(
    conn: sqlite3.Connection, rule_id: int, hashes: list[str], load_text: Callable[[str], str | None]
) -> tuple[int, int]:
    """Turns the chosen hits into annotations. Returns (confirmed, skipped)."""
    rule = get_rule(conn, rule_id)
    regex = compile_pattern(rule["pattern"])
    confirmed = skipped = 0
    for digest in hashes:
        text = load_text(digest)
        match = regex.search(text) if text is not None else None
        try:
            if match is None:
                raise ValueError("No match")
            add_annotation(conn, digest, text, match.start(), match.end(), rule["meaning"])
            confirmed += 1
        except ValueError:
            skipped += 1
    return confirmed, skipped


def find_conflicts(
    hits: dict[int, list[Hit]], value_of: Callable[[str, str], str]
) -> list[tuple[str, list[tuple[int, str, str]]]]:
    """Contents where two rules suggest different values for the same thing. Neither rule wins silently.
    Returns (digest, [(rule id, value, matched text)])."""
    by_content = defaultdict(lambda: defaultdict(list))
    for rule_hits in hits.values():
        for hit in rule_hits:
            dimension = _DIMENSIONS.get(hit.meaning)
            if dimension:
                by_content[hit.digest][dimension].append((hit.rule_id, value_of(hit.meaning, hit.matched), hit.matched))
    conflicts = []
    for digest in sorted(by_content):
        entries = [
            entry
            for group in by_content[digest].values()
            if len({value for _, value, _ in group}) > 1
            for entry in group
        ]
        if entries:
            conflicts.append((digest, sorted(entries)))
    return conflicts
