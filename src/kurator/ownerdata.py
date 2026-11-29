"""Everything the owner decided, named or confirmed, as one file and back (ADR-0004, ADR-0021).

The file holds hashes, the owner's notes, names, folder paths and the patterns of rules. It holds no archive
content. An import trusts nothing: every row is checked, a row that is not valid is skipped and counted, and
the valid ones still come in. Importing the same file again changes nothing.
"""

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .annotations import export_annotations, import_annotations, reanchor
from .decisions import AUTHORSHIP_VALUES
from .preview import decode_text
from .publishers import add_publisher
from .relationchoices import KINDS as RELATION_KINDS
from .restore import safe_rel
from .scan import blob_path
from .rules import normalise_pattern
from .namecodec import check_names_encoding
from .textcodec import DEFAULT_ENCODING, check_encoding
from .tidynames import KINDS as NAME_KINDS, valid_name

HASH = re.compile(r"[0-9a-f]{64}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
MAX_KEY = 500
MAX_TEXT = 2000
MAX_BASIS = 200

KINDS = (
    "authorship", "version_dates", "lineage_pins", "lineage_relations", "project_choices", "encoding_choices", "names_choices", "annotations", "placements", "tidy_names", "tidy_publishers",
    "tidy_exceptions", "package_exceptions", "note_rules", "rule_exceptions",
)


@dataclass
class Report:
    taken: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)
    ignored: list[str] = field(default_factory=list)  # parts of the file that this version does not know


def export_all(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    def rows(sql: str) -> list[dict]:
        return [dict(r) for r in conn.execute(sql)]

    return {
        "authorship": rows("SELECT * FROM decision ORDER BY hash"),
        "version_dates": rows("SELECT * FROM version_date ORDER BY hash"),
        "lineage_pins": rows("SELECT * FROM lineage_pin ORDER BY hash"),
        "lineage_relations": rows("SELECT * FROM lineage_relation ORDER BY first, second"),
        "project_choices": rows("SELECT * FROM project_choice ORDER BY hash"),
        "encoding_choices": rows("SELECT * FROM encoding_choice ORDER BY hash"),
        "names_choices": rows("SELECT * FROM names_choice ORDER BY hash"),
        "annotations": export_annotations(conn),
        "placements": rows("SELECT * FROM placement ORDER BY hash"),
        "tidy_names": rows("SELECT * FROM tidy_name ORDER BY kind, key"),
        "tidy_publishers": rows("SELECT * FROM tidy_publisher ORDER BY name, spelling"),
        "tidy_exceptions": rows("SELECT * FROM tidy_exception ORDER BY rule, hash"),
        "package_exceptions": rows("SELECT * FROM package_exception ORDER BY doc_hash, hash"),
        "note_rules": rows("SELECT pattern, meaning, created_at FROM note_rule ORDER BY id"),
        "rule_exceptions": rows(
            "SELECT r.pattern, r.meaning, e.hash FROM rule_exception e JOIN note_rule r ON r.id=e.rule_id ORDER BY r.id, e.hash"
        ),
    }


def _hash(value) -> bool:
    return isinstance(value, str) and bool(HASH.fullmatch(value))


def _text(value, limit: int, required: bool = True) -> bool:
    return isinstance(value, str) and len(value) <= limit and (bool(value.strip()) or not required)


def _folder_ok(value) -> bool:
    return _text(value, MAX_KEY) and safe_rel(value) == value and value != "unnamed"


def _authorship(conn, row) -> bool:
    if not (_hash(row.get("hash")) and row.get("authorship") in AUTHORSHIP_VALUES and _text(row.get("decided_at"), 40)):
        return False
    note = row.get("note")
    if note is not None and not _text(note, MAX_TEXT, required=False):
        return False
    conn.execute(
        "INSERT OR REPLACE INTO decision(hash, authorship, note, decided_at) VALUES (?,?,?,?)",
        (row["hash"], row["authorship"], note, row["decided_at"]),
    )
    return True


def _version_date(conn, row) -> bool:
    if not (_hash(row.get("hash")) and isinstance(row.get("date"), str) and DATE.fullmatch(row["date"])):
        return False
    conn.execute("INSERT OR REPLACE INTO version_date VALUES (?,?)", (row["hash"], row["date"]))
    return True


def _pin(conn, row) -> bool:
    if not (_hash(row.get("hash")) and _text(row.get("label"), MAX_KEY)):
        return False
    conn.execute("INSERT OR REPLACE INTO lineage_pin VALUES (?,?)", (row["hash"], row["label"]))
    return True


def _lineage_relation(conn, row) -> bool:
    first, second, kind = row.get("first"), row.get("second"), row.get("kind")
    if not (_hash(first) and _hash(second) and first != second and kind in RELATION_KINDS
            and _text(row.get("chosen_at"), 40)):
        return False
    conn.execute(
        "INSERT OR REPLACE INTO lineage_relation(first, second, kind, chosen_at) VALUES (?,?,?,?)",
        (first, second, kind, row["chosen_at"]),
    )
    return True


def _project_choice(conn, row) -> bool:
    name, excluded = row.get("name"), row.get("excluded")
    if not (_hash(row.get("hash")) and _text(row.get("chosen_at"), 40) and type(excluded) is int and excluded in (0, 1)):
        return False
    if excluded:
        if name is not None:
            return False
    else:
        try:
            name = valid_name(name) if isinstance(name, str) else None
        except ValueError:
            return False
        if name is None:
            return False
    conn.execute(
        "INSERT OR REPLACE INTO project_choice(hash, name, excluded, chosen_at) VALUES (?,?,?,?)",
        (row["hash"], name, excluded, row["chosen_at"]),
    )
    return True


def _encoding_choice(conn, row) -> bool:
    if not (_hash(row.get("hash")) and _text(row.get("chosen_at"), 40)):
        return False
    try:
        encoding = check_encoding(row.get("encoding"))
    except ValueError:
        return False
    conn.execute("INSERT OR REPLACE INTO encoding_choice(hash, encoding, chosen_at) VALUES (?,?,?)", (row["hash"], encoding, row["chosen_at"]))
    conn.execute("UPDATE blob SET encoding=?, encoding_basis='choice' WHERE hash=?", (encoding, row["hash"]))
    return True


def _names_choice(conn, row) -> bool:
    if not (_hash(row.get("hash")) and _text(row.get("chosen_at"), 40)):
        return False
    try:
        encoding = check_names_encoding(row.get("encoding"))
    except ValueError:
        return False
    conn.execute("INSERT OR REPLACE INTO names_choice(hash, encoding, chosen_at) VALUES (?,?,?)", (row["hash"], encoding, row["chosen_at"]))
    return True


def _placement(conn, row) -> bool:
    if not (_hash(row.get("hash")) and _folder_ok(row.get("folder")) and _folder_ok(row.get("rel"))
            and _text(row.get("basis"), MAX_BASIS) and _text(row.get("placed_at"), 40)):
        return False
    conn.execute(
        "INSERT OR REPLACE INTO placement(hash, folder, rel, basis, placed_at) VALUES (?,?,?,?,?)",
        (row["hash"], row["folder"], row["rel"], row["basis"], row["placed_at"]),
    )
    return True


def _name(conn, row) -> bool:
    kind, key, name = row.get("kind"), row.get("key"), row.get("name")
    if kind not in NAME_KINDS or not _text(key, MAX_KEY) or not isinstance(name, str):
        return False
    try:
        valid_name(name)
    except ValueError:
        return False
    conn.execute("INSERT OR REPLACE INTO tidy_name(kind, key, name) VALUES (?,?,?)", (kind, key, name.strip()))
    return True


def _publisher(conn, row) -> bool:
    name, spelling = row.get("name"), row.get("spelling")
    if not (isinstance(name, str) and isinstance(spelling, str)):
        return False
    try:
        add_publisher(conn, name, spelling)
    except ValueError:
        return False
    return True


def _tidy_exception(conn, row) -> bool:
    if not (_text(row.get("rule"), MAX_KEY) and _hash(row.get("hash"))):
        return False
    conn.execute("INSERT OR IGNORE INTO tidy_exception VALUES (?,?)", (row["rule"], row["hash"]))
    return True


def _package_exception(conn, row) -> bool:
    if not (_hash(row.get("doc_hash")) and _hash(row.get("hash"))):
        return False
    conn.execute("INSERT OR IGNORE INTO package_exception VALUES (?,?)", (row["doc_hash"], row["hash"]))
    return True


def _rule(conn, row) -> bool:
    pattern, meaning = row.get("pattern"), row.get("meaning")
    if not (isinstance(pattern, str) and isinstance(meaning, str) and _text(row.get("created_at"), 40)):
        return False
    try:
        if normalise_pattern(pattern, meaning) != pattern:
            return False
    except ValueError:
        return False
    conn.execute(
        "INSERT INTO note_rule(pattern, meaning, created_at) VALUES (?,?,?) ON CONFLICT(pattern, meaning) DO NOTHING",
        (pattern, meaning, row["created_at"]),
    )
    return True


def _rule_exception(conn, row) -> bool:
    if not (isinstance(row.get("pattern"), str) and isinstance(row.get("meaning"), str) and _hash(row.get("hash"))):
        return False
    rule = conn.execute("SELECT id FROM note_rule WHERE pattern=? AND meaning=?", (row["pattern"], row["meaning"])).fetchone()
    if rule is None:
        return False
    conn.execute("INSERT OR IGNORE INTO rule_exception VALUES (?,?)", (rule["id"], row["hash"]))
    return True


# The rules come before their exceptions.
_IMPORTERS: tuple[tuple[str, Callable], ...] = (
    ("authorship", _authorship), ("version_dates", _version_date), ("lineage_pins", _pin),
    ("lineage_relations", _lineage_relation), ("project_choices", _project_choice), ("encoding_choices", _encoding_choice),
    ("names_choices", _names_choice),
    ("placements", _placement),
    ("tidy_names", _name), ("tidy_publishers", _publisher), ("tidy_exceptions", _tidy_exception),
    ("package_exceptions", _package_exception), ("note_rules", _rule), ("rule_exceptions", _rule_exception),
)


def import_all(conn: sqlite3.Connection, data, workspace: Path, load_text: Callable[[str, str], str | None] | None = None) -> Report:
    """Takes over what is valid. `load_text(hash, encoding)` supplies the text of a content for the markings, which
    carry only their range and the encoding it was made under. Raises ValueError if the file is not an object."""
    if not isinstance(data, dict):
        raise ValueError("The file is not an export of Kurator: it should hold an object with the parts of the data.")
    report = Report(ignored=sorted(set(data) - set(KINDS)))
    for kind, importer in _IMPORTERS:
        rows = data.get(kind, [])
        if not isinstance(rows, list):
            report.skipped[kind] += 1
            continue
        for row in rows:
            if isinstance(row, dict) and importer(conn, row):
                report.taken[kind] += 1
            else:
                report.skipped[kind] += 1
    notes = data.get("annotations", [])
    if isinstance(notes, list) and load_text is not None:
        rows = [r for r in notes if isinstance(r, dict)]
        imported, skipped = import_annotations(conn, rows, load_text)
        report.taken["annotations"] += imported
        report.skipped["annotations"] += skipped + len(notes) - len(rows)
        _settle_annotations(conn, workspace, {r["hash"] for r in rows if _hash(r.get("hash"))})
    elif notes:
        report.skipped["annotations"] += len(notes) if isinstance(notes, list) else 1
    return report


def _text_of(workspace: Path, digest: str, encoding: str) -> str | None:
    path = blob_path(workspace, digest)
    return decode_text(path.read_bytes(), encoding) if path.is_file() else None


def _settle_annotations(conn: sqlite3.Connection, workspace: Path, digests: set[str]) -> None:
    """A marking was made under the encoding its exporter used. If this catalog reads the content differently
    (ADR-0022), the marking is found again in that reading, or detached."""
    for digest in sorted(digests):
        path = blob_path(workspace, digest)
        row = conn.execute("SELECT encoding FROM blob WHERE hash=?", (digest,)).fetchone()
        if path.is_file() and row is not None:
            reanchor(conn, digest, path.read_bytes(), row["encoding"] or DEFAULT_ENCODING)


def export_decisions(conn: sqlite3.Connection, target: Path) -> int:
    """Writes everything the owner decided, named or confirmed. Returns the number of entries."""
    data = export_all(conn)
    target.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return sum(len(v) for v in data.values())


def import_decisions(conn: sqlite3.Connection, source: Path, workspace: Path) -> Report:
    """Reads the file and takes over what is valid. Raises ValueError if it is not an export."""
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{source} is not a JSON file: {error}") from error
    return import_all(conn, data, workspace, lambda digest, encoding: _text_of(workspace, digest, encoding))
