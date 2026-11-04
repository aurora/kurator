"""SQLite-Katalog. Inhalte liegen genau einmal im Blob-Store, Fundorte verweisen darauf."""

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS source (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    root TEXT NOT NULL,
    scanned_at TEXT
);
CREATE TABLE IF NOT EXISTS blob (
    hash TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    container_format TEXT,          -- per Signatur erkanntes Archivformat
    depth INTEGER NOT NULL,         -- geringste Verschachtelungstiefe
    mime TEXT,
    description TEXT,
    kind TEXT,
    language TEXT,
    authorship TEXT,                -- gültiger Wert: Entscheidung, sonst Vorschlag
    proposal TEXT                   -- Vorschlag des Tools, bleibt nach einer Entscheidung erhalten
);
-- Entscheidungen des Menschen. Sie hängen am Inhalt und überleben jede Neuberechnung.
CREATE TABLE IF NOT EXISTS decision (
    hash TEXT PRIMARY KEY,
    authorship TEXT NOT NULL,       -- own, group, third_party
    note TEXT,
    decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS version_date (
    hash TEXT PRIMARY KEY,
    date TEXT NOT NULL
);
-- Gleiches Label: gleiche Linie. Festgelegte Inhalte nehmen nicht am Ähnlichkeitsvergleich teil.
CREATE TABLE IF NOT EXISTS lineage_pin (
    hash TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS occurrence (
    source_id INTEGER NOT NULL REFERENCES source(id),
    path TEXT NOT NULL,
    hash TEXT NOT NULL REFERENCES blob(hash),
    mtime TEXT,
    PRIMARY KEY (source_id, path)
);
CREATE TABLE IF NOT EXISTS archive (
    hash TEXT PRIMARY KEY REFERENCES blob(hash),
    format TEXT NOT NULL,
    status TEXT NOT NULL,           -- ok, partial, encrypted, failed, not_archive, too_deep
    tool TEXT,
    message TEXT,
    member_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS archive_member (
    container TEXT NOT NULL REFERENCES archive(hash),
    path TEXT NOT NULL,
    hash TEXT NOT NULL REFERENCES blob(hash),
    mtime TEXT,
    PRIMARY KEY (container, path)
);
-- Abgeleitet: kann mit "kurator classify" jederzeit neu erzeugt werden.
CREATE TABLE IF NOT EXISTS location (
    hash TEXT NOT NULL,
    source TEXT NOT NULL,
    logical_path TEXT NOT NULL,
    name TEXT NOT NULL,
    mtime TEXT,
    date_ok INTEGER NOT NULL,
    depth INTEGER NOT NULL,
    damage TEXT
);
-- Dateien, die sich nicht unversehrt aus ihrem Archiv lösen lassen.
CREATE TABLE IF NOT EXISTS damaged_member (
    container TEXT NOT NULL REFERENCES archive(hash),
    path TEXT NOT NULL,
    damage TEXT NOT NULL,           -- checksum (volle Länge), fragment (Anfang), missing (nichts)
    expected_size INTEGER,
    recovered_size INTEGER NOT NULL,
    tool TEXT,
    PRIMARY KEY (container, path)
);
CREATE TABLE IF NOT EXISTS salvage_run (
    container TEXT PRIMARY KEY REFERENCES archive(hash),
    finished_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS location_hash ON location(hash);
CREATE INDEX IF NOT EXISTS location_name ON location(name);
CREATE TABLE IF NOT EXISTS pascal_module (
    hash TEXT PRIMARY KEY,
    decl_kind TEXT,
    decl_name TEXT,
    uses TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mark (
    hash TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    text TEXT NOT NULL,
    owner TEXT NOT NULL             -- own, group, other
);
CREATE INDEX IF NOT EXISTS mark_hash ON mark(hash);
CREATE TABLE IF NOT EXISTS family (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    lineage INTEGER NOT NULL,       -- mehrere Linien = gleicher Name, anderer Inhalt
    language TEXT
);
CREATE TABLE IF NOT EXISTS family_member (
    family_id INTEGER NOT NULL REFERENCES family(id),
    hash TEXT NOT NULL,
    seq INTEGER NOT NULL,
    best_date TEXT,
    date_ok INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS family_member_hash ON family_member(hash);
"""

DERIVED_TABLES = ("location", "pascal_module", "mark", "family_member", "family")


def connect(workspace: Path) -> sqlite3.Connection:
    workspace.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(workspace / "catalog.sqlite")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # location ist abgeleitet und darf bei Schemaänderungen einfach neu entstehen.
    columns = [row["name"] for row in conn.execute("PRAGMA table_info(location)")]
    if columns and "damage" not in columns:
        conn.execute("DROP TABLE location")
    conn.executescript(SCHEMA)
    if "proposal" not in [row["name"] for row in conn.execute("PRAGMA table_info(blob)")]:
        conn.execute("ALTER TABLE blob ADD COLUMN proposal TEXT")
    return conn
