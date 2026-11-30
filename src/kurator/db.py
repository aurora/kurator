"""SQLite catalog. Each content exists once in the blob store, and locations point to it."""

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
    container_format TEXT,          -- archive format detected by signature
    depth INTEGER NOT NULL,         -- lowest nesting depth
    mime TEXT,
    description TEXT,
    kind TEXT,
    language TEXT,
    authorship TEXT,                -- effective value: the decision, otherwise the proposal
    proposal TEXT,                  -- the tool's proposal, kept after a decision
    encoding TEXT,                  -- how its bytes are read as text (ADR-0022), derived by classify
    encoding_basis TEXT             -- choice, rule N or default
);
-- The owner's choice of encoding for one content (ADR-0022). Human input, keyed by content hash.
CREATE TABLE IF NOT EXISTS encoding_choice (
    hash TEXT PRIMARY KEY,
    encoding TEXT NOT NULL,
    chosen_at TEXT NOT NULL
);
-- Human decisions. They are tied to the content and survive every recalculation.
CREATE TABLE IF NOT EXISTS decision (
    hash TEXT PRIMARY KEY,
    authorship TEXT NOT NULL,       -- own, group, third_party
    note TEXT,
    decided_at TEXT NOT NULL
);
-- Evidence the owner marked in a text (ADR-0011). Offsets refer to the decoded text of this content.
CREATE TABLE IF NOT EXISTS annotation (
    id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    meaning TEXT NOT NULL,          -- owner, author, year, licence, origin
    text TEXT NOT NULL,             -- the marked text
    before TEXT NOT NULL,           -- context on the same line, to find the range again
    after TEXT NOT NULL,
    created_at TEXT NOT NULL,
    encoding TEXT NOT NULL DEFAULT 'cp437',   -- the encoding the offsets were made under (ADR-0022)
    UNIQUE (hash, start, end, meaning)
);
CREATE INDEX IF NOT EXISTS annotation_hash ON annotation(hash);
-- Markings that were not found again after the encoding of their content changed (ADR-0022). Nothing uses them:
-- the owner reads their old text in the review and removes them or marks the evidence again.
CREATE TABLE IF NOT EXISTS annotation_detached (
    id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL,
    meaning TEXT NOT NULL,
    text TEXT NOT NULL,
    before TEXT NOT NULL,
    after TEXT NOT NULL,
    encoding TEXT NOT NULL,         -- the encoding the text was read under
    detached_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS annotation_detached_hash ON annotation_detached(hash);
-- Rules from annotations (ADR-0012). The owner's input: a text pattern and the meaning it suggests.
CREATE TABLE IF NOT EXISTS note_rule (
    id INTEGER PRIMARY KEY,
    pattern TEXT NOT NULL,          -- literal text; "<n>" matches any number
    meaning TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (pattern, meaning)
);
-- Contents the owner removed from a rule's suggestions.
CREATE TABLE IF NOT EXISTS rule_exception (
    rule_id INTEGER NOT NULL REFERENCES note_rule(id),
    hash TEXT NOT NULL,
    PRIMARY KEY (rule_id, hash)
);
-- What an AI provider found in the start of a file (ADR-0015, ADR-0016). Asking costs money, so this is not
-- derived data. The authorship value is not stored: it is computed from the quotes when it is shown.
CREATE TABLE IF NOT EXISTS ai_suggestion (
    hash TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    status TEXT NOT NULL,           -- open, accepted, dismissed, unverified (quotes failed the check), none
    reason TEXT NOT NULL,
    quotes TEXT NOT NULL,           -- JSON: the verified quotes with their range in the decoded text
    created_at TEXT NOT NULL,
    PRIMARY KEY (hash, model, prompt_version)
);
-- What an AI provider read in the difference of two contents (ADR-0033). Asking costs money, so this is not
-- derived data. It changes nothing else.
CREATE TABLE IF NOT EXISTS ai_reading (
    first TEXT NOT NULL,            -- the two contents in the order they were sent
    second TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    status TEXT NOT NULL,           -- open, dismissed, unverified (quotes failed the check), none
    points TEXT NOT NULL,           -- JSON: side (first or second), the verified quote, the model's sentence
    created_at TEXT NOT NULL,
    PRIMARY KEY (first, second, model, prompt_version)
);
-- Contents the owner removed from the list of one credit document (ADR-0017). Human input, like decisions.
CREATE TABLE IF NOT EXISTS package_exception (
    doc_hash TEXT NOT NULL,
    hash TEXT NOT NULL,
    PRIMARY KEY (doc_hash, hash)
);
-- Where a content belongs in the tidy archive (ADR-0020). The owner's input, keyed by content hash.
CREATE TABLE IF NOT EXISTS placement (
    hash TEXT PRIMARY KEY,
    folder TEXT NOT NULL,           -- the category folder, for example System/FreeDOS
    rel TEXT NOT NULL,              -- the path inside it
    basis TEXT NOT NULL,            -- how it was proposed, for example the path rule
    placed_at TEXT NOT NULL
);
-- Contents the owner removed from the list of one path rule (the rule is named by its pattern).
CREATE TABLE IF NOT EXISTS tidy_exception (
    rule TEXT NOT NULL,
    hash TEXT NOT NULL,
    PRIMARY KEY (rule, hash)
);
-- Names the owner chose in the review for a package, a library or the publisher of a package (ADR-0021).
CREATE TABLE IF NOT EXISTS tidy_name (
    kind TEXT NOT NULL,             -- package, library, publisher
    key TEXT NOT NULL,              -- "source:label" of a package, or the name of a unit
    name TEXT NOT NULL,
    PRIMARY KEY (kind, key)
);
-- Publishers made in the review, with the spellings that belong to them (ADR-0021). The configuration has its own.
CREATE TABLE IF NOT EXISTS tidy_publisher (
    name TEXT NOT NULL,
    spelling TEXT NOT NULL,
    PRIMARY KEY (name, spelling)
);
CREATE TABLE IF NOT EXISTS version_date (
    hash TEXT PRIMARY KEY,
    date TEXT NOT NULL
);
-- The owner's name for a project, or that a program lineage is not exported (ADR-0030). Human input, keyed by
-- content hash, one row for each version the lineage had.
CREATE TABLE IF NOT EXISTS project_choice (
    hash TEXT PRIMARY KEY,
    name TEXT,
    excluded INTEGER NOT NULL,
    chosen_at TEXT NOT NULL,
    CHECK ((excluded = 1) = (name IS NULL))
);
-- Same label, same lineage. Pinned content takes no part in the similarity comparison.
CREATE TABLE IF NOT EXISTS lineage_pin (
    hash TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS occurrence (
    source_id INTEGER NOT NULL REFERENCES source(id),
    path TEXT NOT NULL,
    hash TEXT NOT NULL REFERENCES blob(hash),
    mtime TEXT,
    raw BLOB,                       -- the name as the disk stored it, when it is not plain UTF-8 or ASCII (ADR-0023)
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
    raw BLOB,                       -- the name as the archive stored it; NULL when the format gave Unicode (ADR-0025)
    PRIMARY KEY (container, path)
);
-- The owner's choice of encoding for the names inside one archive (ADR-0023). Human input, keyed by content hash.
CREATE TABLE IF NOT EXISTS names_choice (
    hash TEXT PRIMARY KEY,
    encoding TEXT NOT NULL,         -- a codec name, or auto
    chosen_at TEXT NOT NULL
);
-- Derived: "kurator classify" can recreate this at any time.
CREATE TABLE IF NOT EXISTS location (
    hash TEXT NOT NULL,
    source TEXT NOT NULL,
    logical_path TEXT NOT NULL,
    name TEXT NOT NULL,
    mtime TEXT,
    date_ok INTEGER NOT NULL,
    depth INTEGER NOT NULL,
    damage TEXT,
    default_path TEXT,              -- the path under the default decoding of names; NULL when it is logical_path (ADR-0023)
    names_encoding TEXT,            -- how the names inside the innermost archive were read, NULL for auto
    name_raw BLOB                   -- the whole path as stored, levels joined by !/, when a name in it is stored as bytes
);
-- Files that cannot be extracted intact from their archive.
CREATE TABLE IF NOT EXISTS damaged_member (
    container TEXT NOT NULL REFERENCES archive(hash),
    path TEXT NOT NULL,
    damage TEXT NOT NULL,           -- checksum (full length), fragment (start only), missing (nothing)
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
    lineage INTEGER NOT NULL,       -- several lineages: same name, different content
    language TEXT
);
CREATE TABLE IF NOT EXISTS family_member (
    family_id INTEGER NOT NULL REFERENCES family(id),
    hash TEXT NOT NULL,
    seq INTEGER NOT NULL,
    best_date TEXT,
    date_ok INTEGER NOT NULL,
    date_source TEXT NOT NULL       -- manual, marked and notice (year only), file, none
);
CREATE INDEX IF NOT EXISTS family_member_hash ON family_member(hash);
-- Derived: pairs of lineages with different names that share much code (ADR-0032).
CREATE TABLE IF NOT EXISTS relation_candidate (
    first TEXT NOT NULL,            -- the most alike versions, of the older lineage and of the other
    second TEXT NOT NULL,
    similarity REAL NOT NULL,
    containment REAL NOT NULL,
    shared INTEGER NOT NULL,
    kind TEXT NOT NULL,             -- the suggestion: copy, successor, branch, shared
    same_folder INTEGER NOT NULL,
    users_first INTEGER NOT NULL,
    users_second INTEGER NOT NULL
);
-- The owner's word on two lineages (ADR-0032). Human input, keyed by the hashes of one version of each. For a
-- branch `first` is the version of the parent that it forked from.
CREATE TABLE IF NOT EXISTS lineage_relation (
    first TEXT NOT NULL,
    second TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('same', 'branch', 'unrelated')),
    chosen_at TEXT NOT NULL,
    PRIMARY KEY (first, second)
);
-- A row says that the catalog was upgraded and derived data waits for `kurator classify`.
CREATE TABLE IF NOT EXISTS needs_classify (id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS text_year (
    hash TEXT PRIMARY KEY,
    year INTEGER NOT NULL,
    evidence TEXT NOT NULL
);
"""

DERIVED_TABLES = ("location", "pascal_module", "mark", "text_year", "relation_candidate", "family_member", "family")

# Columns that came after the first version of a table, in the order of the schema, because classify inserts by
# position. An upgrade adds them and removes nothing: derived data is only replaced by `kurator classify`.
ADDED_COLUMNS = (
    ("blob", "proposal", "TEXT"),
    ("blob", "encoding", "TEXT"),
    ("blob", "encoding_basis", "TEXT"),
    ("location", "default_path", "TEXT"),
    ("location", "names_encoding", "TEXT"),
    ("location", "name_raw", "BLOB"),
    ("family_member", "date_source", "TEXT NOT NULL DEFAULT 'none'"),
    ("occurrence", "raw", "BLOB"),
    ("archive_member", "raw", "BLOB"),
    ("annotation", "encoding", "TEXT NOT NULL DEFAULT 'cp437'"),
)
FILLED_BY_CLASSIFY = ("blob", "location", "family_member")
CLASSIFY_NEEDED = (
    "This catalog was written by an earlier version of Kurator. Nothing was removed, but derived data such as "
    "dates and names is incomplete until you run `kurator classify`."
)


def _missing_columns(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    present = {}
    for table, _, _ in ADDED_COLUMNS:
        if table not in present:
            present[table] = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    return [(t, c, d) for t, c, d in ADDED_COLUMNS if c not in present[t]]


def _upgrade(conn: sqlite3.Connection) -> None:
    if not _missing_columns(conn):
        return  # the usual case, without taking the write lock
    conn.execute("BEGIN IMMEDIATE")  # so that no other connection adds the same columns, or misses the note
    missing = _missing_columns(conn)
    for table, column, definition in missing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    outdated = any(table in FILLED_BY_CLASSIFY for table, _, _ in missing)
    if outdated and conn.execute("SELECT 1 FROM blob UNION ALL SELECT 1 FROM location LIMIT 1").fetchone():
        conn.execute("INSERT OR IGNORE INTO needs_classify(id) VALUES (1)")
    conn.commit()


def needs_classify(conn: sqlite3.Connection) -> bool:
    """True after an upgrade of a catalog with content, until classify has run (`classify_done`)."""
    return conn.execute("SELECT 1 FROM needs_classify").fetchone() is not None


def classify_done(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM needs_classify")


def connect(workspace: Path) -> sqlite3.Connection:
    workspace.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(workspace / "catalog.sqlite")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    _upgrade(conn)
    return conn
