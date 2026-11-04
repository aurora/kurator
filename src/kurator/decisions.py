"""Menschliche Entscheidungen: speichern, anwenden und als Datei sichern.

Die Werte hängen am Inhalts-Hash. So bleiben sie gültig, wenn der Katalog neu entsteht, und die
Exportdatei enthält keine Archivinhalte.
"""

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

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


def clear_decision(conn: sqlite3.Connection, hashes: list[str]) -> None:
    for digest in hashes:
        conn.execute("DELETE FROM decision WHERE hash=?", (digest,))
        conn.execute("UPDATE blob SET authorship=proposal WHERE hash=?", (digest,))


def set_version_date(conn: sqlite3.Connection, digest: str, date: str) -> None:
    """Leeres Datum nimmt die Festlegung zurück."""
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
    }
    target.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return sum(len(v) for v in data.values())


def import_decisions(conn: sqlite3.Connection, source: Path) -> int:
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
    return sum(len(v) for v in data.values())
