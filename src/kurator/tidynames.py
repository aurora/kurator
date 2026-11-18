"""Names the owner chose in the review (ADR-0021): a package folder, a library folder, a package's publisher."""

import re
import sqlite3

KINDS = ("package", "library", "publisher")
MAX_NAME = 80


def valid_name(text: str) -> str:
    """One folder name. Raises ValueError for anything that is not."""
    name = text.strip()
    if not name or len(name) > MAX_NAME or name in (".", ".."):
        raise ValueError(f"A name has 1 to {MAX_NAME} characters.")
    if re.search(r"[/\\\x00-\x1f\x7f]", name):
        raise ValueError("A name is one folder name: no slashes and no control characters.")
    return name


def set_name(conn: sqlite3.Connection, kind: str, key: str, name: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"Unknown kind of name: {kind}")
    conn.execute("INSERT OR REPLACE INTO tidy_name(kind, key, name) VALUES (?,?,?)", (kind, key, valid_name(name)))


def names_of(conn: sqlite3.Connection, kind: str) -> dict[str, str]:
    return {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM tidy_name WHERE kind=?", (kind,))}


def clear_name(conn: sqlite3.Connection, kind: str, key: str) -> None:
    conn.execute("DELETE FROM tidy_name WHERE kind=? AND key=?", (kind, key))
