"""The owner changes how one content is read as text (ADR-0022), and what follows from it.

The choice is stored by content hash. Then the markings are found again in the new reading, and what the
analysis derived from the text is derived again for this content. The bytes and the hash never change.
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from .annotations import reanchor
from .classify import rebuild_family_group, reanalyse_content
from .config import Config
from .scan import blob_path
from .textcodec import build_rules, check_encoding, encoding_of, resolve


def _bytes(workspace: Path, digest: str) -> bytes:
    path = blob_path(workspace, digest)
    if not path.is_file():
        raise ValueError("The content is not in the blob store")
    return path.read_bytes()


def preview_change(conn: sqlite3.Connection, workspace: Path, digest: str, encoding: str) -> tuple[int, int]:
    """(markings that would move, markings that would be detached). Nothing is written."""
    return reanchor(conn, digest, _bytes(workspace, digest), check_encoding(encoding), apply=False)


def _follow(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str, encoding: str, basis: str) -> tuple[int, int]:
    conn.execute("UPDATE blob SET encoding=?, encoding_basis=? WHERE hash=?", (encoding, basis, digest))
    result = reanchor(conn, digest, _bytes(workspace, digest), encoding)
    reanalyse_content(conn, workspace, config, digest)
    rebuild_family_group(conn, workspace, digest)
    return result


def choose_encoding(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str, encoding: str) -> tuple[int, int]:
    """Returns (moved, detached) markings."""
    encoding = check_encoding(encoding)
    _bytes(workspace, digest)
    conn.execute(
        "INSERT OR REPLACE INTO encoding_choice(hash, encoding, chosen_at) VALUES (?,?,?)",
        (digest, encoding, datetime.now().isoformat(timespec="seconds")),
    )
    return _follow(conn, workspace, config, digest, encoding, "choice")


def clear_choice(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str) -> tuple[int, int]:
    """Back to what the rules and the default say."""
    conn.execute("DELETE FROM encoding_choice WHERE hash=?", (digest,))
    resolved = resolve(conn, build_rules(config.encoding_rules), config.encoding_default).get(digest)
    if resolved is None:
        return 0, 0
    return _follow(conn, workspace, config, digest, resolved.encoding, resolved.basis)


def current(conn: sqlite3.Connection, digest: str) -> tuple[str, str]:
    """(encoding, basis) as stored."""
    row = conn.execute("SELECT encoding_basis FROM blob WHERE hash=?", (digest,)).fetchone()
    return encoding_of(conn, digest), (row["encoding_basis"] if row else None) or "default"
