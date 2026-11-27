"""Human decisions: store them and apply them.

The values are keyed by content hash and stay valid when the catalog is rebuilt. The backup file of everything
the owner decided is in `ownerdata`.
"""

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .annotations import EVIDENCE_MEANINGS

AUTHORSHIP_VALUES = ("own", "group", "third_party")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def decide(conn: sqlite3.Connection, hashes: list[str], authorship: str, note: str | None = None) -> None:
    if authorship not in AUTHORSHIP_VALUES:
        raise ValueError(f"Unknown classification: {authorship}")
    for digest in hashes:
        conn.execute(
            "INSERT OR REPLACE INTO decision(hash, authorship, note, decided_at) VALUES (?,?,?,?)",
            (digest, authorship, note or None, _now()),
        )
        conn.execute("UPDATE blob SET authorship=? WHERE hash=?", (authorship, digest))


def contradicted(conn: sqlite3.Connection, hashes: list[str], authorship: str) -> list[str]:
    """The contents whose proposal this decision would overrule (ADR-0013). "Probably own" agrees with own, and
    "mixed" takes no side (ADR-0031)."""
    found = []
    for digest in hashes:
        row = conn.execute("SELECT proposal FROM blob WHERE hash=?", (digest,)).fetchone()
        proposal = row["proposal"] if row else None
        if proposal in (None, "mixed") or proposal == authorship or (proposal == "likely_own" and authorship == "own"):
            continue
        found.append(digest)
    return found


def has_evidence(conn: sqlite3.Connection, hashes: list[str]) -> bool:
    """True if the owner marked authorship evidence in any of these contents."""
    marks = ",".join("?" * len(EVIDENCE_MEANINGS))
    return any(
        conn.execute(
            f"SELECT 1 FROM annotation WHERE hash=? AND meaning IN ({marks})", (digest, *EVIDENCE_MEANINGS)
        ).fetchone()
        for digest in hashes
    )


def unproven_decisions(conn: sqlite3.Connection) -> list[dict]:
    """Decisions that overrule the proposal and have no marked evidence (ADR-0013), for the owner to look at again.
    Each entry has the hash, the decision, the proposal, the note, the date and the first place."""
    found = []
    rows = conn.execute(
        """SELECT d.hash, d.authorship, d.note, d.decided_at, b.proposal,
                  (SELECT MIN(logical_path) FROM location l WHERE l.hash=d.hash) AS path
           FROM decision d JOIN blob b ON b.hash=d.hash ORDER BY path, d.hash"""
    ).fetchall()
    for row in rows:
        if contradicted(conn, [row["hash"]], row["authorship"]) and not has_evidence(conn, [row["hash"]]):
            found.append(dict(row))
    return found


def clear_decision(conn: sqlite3.Connection, hashes: list[str]) -> None:
    for digest in hashes:
        conn.execute("DELETE FROM decision WHERE hash=?", (digest,))
        conn.execute("UPDATE blob SET authorship=proposal WHERE hash=?", (digest,))


def set_version_date(conn: sqlite3.Connection, digest: str, date: str) -> None:
    """An empty date removes the setting."""
    if not date:
        conn.execute("DELETE FROM version_date WHERE hash=?", (digest,))
        return
    if not _DATE.fullmatch(date):
        raise ValueError(f"Invalid date: {date}")
    datetime.strptime(date, "%Y-%m-%d")
    conn.execute("INSERT OR REPLACE INTO version_date VALUES (?,?)", (digest, f"{date}T00:00:00"))


def apply_decisions(conn: sqlite3.Connection) -> int:
    return conn.execute(
        """UPDATE blob SET authorship=(SELECT d.authorship FROM decision d WHERE d.hash=blob.hash)
           WHERE kind<>'damaged' AND hash IN (SELECT hash FROM decision)"""
    ).rowcount
