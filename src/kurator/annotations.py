"""Annotations: the owner marks evidence in a text and says what it means (ADR-0011).

An annotation belongs to one content, so its offsets stay valid. It is a human decision and survives
every rebuild of the derived tables.
"""

import sqlite3
from collections.abc import Callable
from datetime import datetime

from .dating import marked_year

MEANINGS = ("owner", "author", "year", "licence", "origin")
# What explains an authorship decision. A year does not.
EVIDENCE_MEANINGS = ("owner", "author", "origin", "licence")
MAX_MARKED = 500
CONTEXT = 40


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _context(text: str, start: int, end: int) -> tuple[str, str]:
    """A few characters around the marking, on the same line, to find it again if offsets shift."""
    before = text[max(0, start - CONTEXT):start].rsplit("\n", 1)[-1]
    after = text[end:end + CONTEXT].split("\n", 1)[0]
    return before, after


def add_annotation(
    conn: sqlite3.Connection, digest: str, text: str, start: int, end: int, meaning: str
) -> None:
    """`text` is the decoded text that the offsets refer to."""
    if meaning not in MEANINGS:
        raise ValueError(f"Unknown meaning: {meaning}")
    if not 0 <= start < end <= len(text):
        raise ValueError(f"Range outside the text: {start}-{end}")
    marked = text[start:end]
    if not marked.strip():
        raise ValueError("Nothing is marked")
    if len(marked) > MAX_MARKED:
        raise ValueError(f"Marking is longer than {MAX_MARKED} characters")
    if meaning == "year" and marked_year(marked) is None:
        raise ValueError("The marking contains no year")
    before, after = _context(text, start, end)
    conn.execute(
        """INSERT INTO annotation(hash, start, end, meaning, text, before, after, created_at)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(hash, start, end, meaning) DO UPDATE SET
               text=excluded.text, before=excluded.before, after=excluded.after""",
        (digest, start, end, meaning, marked, before, after, _now()),
    )


def annotations_of(conn: sqlite3.Connection, digest: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM annotation WHERE hash=? ORDER BY start, end, meaning", (digest,)
    ).fetchall()


def remove_annotation(conn: sqlite3.Connection, digest: str, annotation_id: int) -> None:
    conn.execute("DELETE FROM annotation WHERE id=? AND hash=?", (annotation_id, digest))


def export_annotations(conn: sqlite3.Connection) -> list[dict]:
    """Range and meaning only. The marked text and its context come from the content again on import."""
    rows = conn.execute("SELECT hash, start, end, meaning, created_at FROM annotation ORDER BY hash, start, end, meaning")
    return [dict(row) for row in rows]


def import_annotations(
    conn: sqlite3.Connection, rows: list[dict], load_text: Callable[[str], str | None]
) -> tuple[int, int]:
    """Returns (imported, skipped). A marking is skipped if its content is not in the catalog yet, or if
    the range does not fit the text. Nothing is invented: the text always comes from the content."""
    texts: dict[str, str | None] = {}
    imported = skipped = 0
    for row in rows:
        digest = row["hash"]
        if digest not in texts:
            texts[digest] = load_text(digest)
        text = texts[digest]
        try:
            if text is None:
                raise ValueError("Content not in the catalog")
            add_annotation(conn, digest, text, int(row["start"]), int(row["end"]), row["meaning"])
            imported += 1
        except (ValueError, KeyError, TypeError):
            skipped += 1
    return imported, skipped
