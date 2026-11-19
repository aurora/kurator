"""Annotations: the owner marks evidence in a text and says what it means (ADR-0011).

An annotation belongs to one content, so its offsets stay valid. It is a human decision and survives
every rebuild of the derived tables.
"""

import re
import sqlite3
from collections.abc import Callable
from datetime import datetime

from .dating import marked_year
from .textcodec import DEFAULT_ENCODING, MAX_READING_BYTES, check_encoding, reading_text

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
    conn: sqlite3.Connection, digest: str, text: str, start: int, end: int, meaning: str, encoding: str = DEFAULT_ENCODING
) -> None:
    """`text` is the decoded text that the offsets refer to, read under `encoding` (ADR-0022)."""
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
        """INSERT INTO annotation(hash, start, end, meaning, text, before, after, created_at, encoding)
           VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(hash, start, end, meaning) DO UPDATE SET
               text=excluded.text, before=excluded.before, after=excluded.after, encoding=excluded.encoding""",
        (digest, start, end, meaning, marked, before, after, _now(), encoding),
    )


def annotations_of(conn: sqlite3.Connection, digest: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM annotation WHERE hash=? ORDER BY start, end, meaning", (digest,)
    ).fetchall()


def detached_of(conn: sqlite3.Connection, digest: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM annotation_detached WHERE hash=? ORDER BY id", (digest,)).fetchall()


def remove_detached(conn: sqlite3.Connection, digest: str, detached_id: int) -> None:
    conn.execute("DELETE FROM annotation_detached WHERE id=? AND hash=?", (detached_id, digest))


def _find_in_bytes(data: bytes, row: sqlite3.Row) -> tuple[int, int] | None:
    """Where the marking lies in the bytes: its text with the context on both sides, in the encoding it was made
    under. Exactly one place, or None. Line ends in the marked text may be any of CR LF, LF and CR."""
    encoding = row["encoding"]
    try:
        before, after = row["before"].encode(encoding), row["after"].encode(encoding)
        parts = [part.encode(encoding) for part in row["text"].split("\n")]
    except (UnicodeEncodeError, LookupError):
        return None
    pattern = re.compile(re.escape(before) + rb"(?:\r\n|\n|\r)".join(re.escape(part) for part in parts) + re.escape(after))
    found = [m for m in pattern.finditer(data[:MAX_READING_BYTES])]
    if len(found) != 1:
        return None
    return found[0].start() + len(before), found[0].end() - len(after)


def reanchor(conn: sqlite3.Connection, digest: str, data: bytes, encoding: str, apply: bool = True) -> tuple[int, int]:
    """After the encoding of a content changed (ADR-0022): finds each marking again by its bytes, with its
    context, and gives it the offsets and text of the new reading. A marking not found exactly once, or whose
    new text does not agree, is detached. Returns (moved, detached). With `apply` false, nothing is written."""
    new_text = reading_text(data, encoding)
    moved = detached = 0
    for row in conn.execute("SELECT * FROM annotation WHERE hash=? AND encoding<>?", (digest, encoding)).fetchall():
        span = _find_in_bytes(data, row)
        target = None
        if span:
            start = len(reading_text(data[:span[0]], encoding))
            end = len(reading_text(data[:span[1]], encoding))
            marked = new_text[start:end]
            if start < end and marked == reading_text(data[span[0]:span[1]], encoding) and marked.strip() \
                    and len(marked) <= MAX_MARKED and (row["meaning"] != "year" or marked_year(marked) is not None):
                target = (start, end, marked)
        if target is None:
            detached += 1
            if apply:
                conn.execute(
                    """INSERT INTO annotation_detached(hash, meaning, text, before, after, encoding, detached_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (digest, row["meaning"], row["text"], row["before"], row["after"], row["encoding"], _now()),
                )
                conn.execute("DELETE FROM annotation WHERE id=?", (row["id"],))
            continue
        moved += 1
        if apply:
            start, end, marked = target
            before, after = _context(new_text, start, end)
            conn.execute("DELETE FROM annotation WHERE id=?", (row["id"],))
            conn.execute(
                """INSERT INTO annotation(hash, start, end, meaning, text, before, after, created_at, encoding)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(hash, start, end, meaning) DO UPDATE SET
                       text=excluded.text, before=excluded.before, after=excluded.after, encoding=excluded.encoding""",
                (digest, start, end, row["meaning"], marked, before, after, row["created_at"], encoding),
            )
    return moved, detached


def remove_annotation(conn: sqlite3.Connection, digest: str, annotation_id: int) -> None:
    conn.execute("DELETE FROM annotation WHERE id=? AND hash=?", (annotation_id, digest))


def export_annotations(conn: sqlite3.Connection) -> list[dict]:
    """Range and meaning only. The marked text and its context come from the content again on import."""
    rows = conn.execute("SELECT hash, start, end, meaning, encoding, created_at FROM annotation ORDER BY hash, start, end, meaning")
    return [dict(row) for row in rows]


def import_annotations(
    conn: sqlite3.Connection, rows: list[dict], load_text: Callable[[str, str], str | None]
) -> tuple[int, int]:
    """Returns (imported, skipped). `load_text(hash, encoding)` gives the text under the encoding the marking was
    made under (old files name none, which means cp437). A marking is skipped if its content is not in the
    catalog yet, or if the range does not fit the text. Nothing is invented: the text always comes from the content."""
    texts: dict[tuple[str, str], str | None] = {}
    imported = skipped = 0
    for row in rows:
        digest = row["hash"]
        try:
            encoding = check_encoding(row.get("encoding") or DEFAULT_ENCODING)
            if (digest, encoding) not in texts:
                texts[(digest, encoding)] = load_text(digest, encoding)
            text = texts[(digest, encoding)]
            if text is None:
                raise ValueError("Content not in the catalog")
            add_annotation(conn, digest, text, int(row["start"]), int(row["end"]), row["meaning"], encoding)
            imported += 1
        except (ValueError, KeyError, TypeError):
            skipped += 1
    return imported, skipped
