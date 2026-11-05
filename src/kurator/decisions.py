"""Human decisions: store them, apply them and back them up to a file.

The values are keyed by content hash. They stay valid when the catalog is rebuilt, and the export
file contains no archive content.
"""

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .annotations import EVIDENCE_MEANINGS, export_annotations, import_annotations
from .preview import decode_text
from .scan import blob_path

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
    """The contents whose proposal this decision would overrule (ADR-0013). "Probably own" agrees with own."""
    found = []
    for digest in hashes:
        row = conn.execute("SELECT proposal FROM blob WHERE hash=?", (digest,)).fetchone()
        proposal = row["proposal"] if row else None
        if proposal is None or proposal == authorship or (proposal == "likely_own" and authorship == "own"):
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


def export_decisions(conn: sqlite3.Connection, target: Path) -> int:
    data = {
        "authorship": [dict(r) for r in conn.execute("SELECT * FROM decision ORDER BY hash")],
        "version_dates": [dict(r) for r in conn.execute("SELECT * FROM version_date ORDER BY hash")],
        "lineage_pins": [dict(r) for r in conn.execute("SELECT * FROM lineage_pin ORDER BY hash")],
        "annotations": export_annotations(conn),
    }
    target.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return sum(len(v) for v in data.values())


def import_decisions(conn: sqlite3.Connection, source: Path, workspace: Path) -> tuple[int, int]:
    """Returns (entries taken over, markings skipped). The workspace supplies the text of the markings."""
    data = json.loads(source.read_text(encoding="utf-8"))
    for row in data.get("authorship", []):
        if row["authorship"] in AUTHORSHIP_VALUES:
            conn.execute(
                "INSERT OR REPLACE INTO decision(hash, authorship, note, decided_at) VALUES (?,?,?,?)",
                (row["hash"], row["authorship"], row.get("note"), row["decided_at"]),
            )
    for row in data.get("version_dates", []):
        conn.execute("INSERT OR REPLACE INTO version_date VALUES (?,?)", (row["hash"], row["date"]))
    for row in data.get("lineage_pins", []):
        conn.execute("INSERT OR REPLACE INTO lineage_pin VALUES (?,?)", (row["hash"], row["label"]))
    imported, skipped = import_annotations(conn, data.get("annotations", []), lambda digest: _text_of(workspace, digest))
    taken = sum(len(v) for key, v in data.items() if key != "annotations")
    return taken + imported, skipped


def _text_of(workspace: Path, digest: str) -> str | None:
    path = blob_path(workspace, digest)
    return decode_text(path.read_bytes()) if path.is_file() else None
