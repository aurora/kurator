"""Leitet aus den erfassten Daten Fundorte, Dateiarten, Autorschaft und Versionsfamilien ab."""

import json
import re
import sqlite3
import subprocess
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .config import Config
from .db import DERIVED_TABLES
from .decisions import apply_decisions
from .pascal import looks_like_pascal, parse_pascal
from .scan import blob_path

MAX_TEXT_BYTES = 4_000_000
FIRST_PLAUSIBLE_YEAR = 1981
SIMILARITY_THRESHOLD = 0.3

SOURCE_LANGUAGES = {
    "PAS": "pascal", "PP": "pascal", "DPR": "pascal", "INC": "include", "ASM": "asm", "A86": "asm",
    "C": "c", "H": "c", "CPP": "cpp", "CC": "cpp", "HPP": "cpp", "BAS": "basic",
}
KINDS = {
    "compiled": "TPU TPP TPW OBJ LIB OVR".split(),
    "executable": "EXE COM SYS DLL DRV 386 OVL BIN".split(),
    "image": "PCX GIF JPG JPEG BMP TGA LBM IFF TIF TIFF".split(),
    "music": "MOD XM S3M DMF HSC MTM 669 IT STM MDL SAM SMP WAV VOC MID AMD".split(),
    "document": "TXT DOC DIZ NFO ASC ANS WRI HTM HTML 1ST ME RTF LST HLP".split(),
    "config": "CFG INI BAT PIF".split(),
    "font": "FNT TTF FOT CHR BGI".split(),
    "backup": "BAK OLD SAV".split(),
}
EXT_TO_KIND = {ext: kind for kind, exts in KINDS.items() for ext in exts}
BACKUP_LIKE = set(KINDS["backup"]) | {"", "TMP", "$$$", "PA_"}

_MARK = re.compile(
    r"(\(c\)|©|\bcopyright\b)\s*(\(c\))?\s*(by\b|\d{2}|[a-z]+ )"
    r"|\b(written|coded|code|programmed|programmiert|geschrieben)\s+(by|von)\b"
    r"|\b(autor|author|autoren|authors)\b\s*(:(?!=|\s*string\b)|by\b|von\b)",
    re.I,
)
_HEADER_LINES = 30
# Der Vorschlag ändert sich immer, der gültige Wert nur ohne menschliche Entscheidung.
_SET_LIKELY_OWN = (
    "proposal='likely_own', "
    "authorship=COALESCE((SELECT d.authorship FROM decision d WHERE d.hash=blob.hash), 'likely_own')"
)
_BOILERPLATE = re.compile(r"(UNIT \w+;|PROGRAM \w+;|INTERFACE|IMPLEMENTATION|BEGIN|END[.;]?|VAR|CONST|TYPE|\{|\})")


def _ext(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[-1].upper() if "." in base else ""


def _stem(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0].upper()


def _date_ok(mtime: str | None) -> bool:
    if not mtime:
        return False
    return FIRST_PLAUSIBLE_YEAR <= int(mtime[:4]) <= datetime.now().year


def build_locations(conn: sqlite3.Connection) -> int:
    """Erzeugt für jeden Inhalt alle Fundorte, z. B. VOL2/CODE.RAR!/BIB/MWORDS.PAS."""
    members = defaultdict(list)
    damages = {(r["container"], r["path"]): r["damage"] for r in conn.execute("SELECT * FROM damaged_member")}
    for row in conn.execute("SELECT container, path, hash, mtime FROM archive_member"):
        damage = damages.get((row["container"], row["path"]))
        members[row["container"]].append((row["path"], row["hash"], row["mtime"], damage))

    rows = []

    def visit(digest, source, logical, mtime, depth, chain, damage):
        name = logical.rsplit("/", 1)[-1]
        rows.append((digest, source, logical, name, mtime, int(_date_ok(mtime)), depth, damage))
        if digest in chain:
            return
        for path, child, child_time, child_damage in members.get(digest, ()):
            visit(child, source, f"{logical}!/{path}", child_time, depth + 1, chain | {digest}, child_damage)

    occurrences = conn.execute(
        "SELECT s.name AS source, o.path, o.hash, o.mtime FROM occurrence o JOIN source s ON s.id=o.source_id"
    ).fetchall()
    for row in occurrences:
        visit(row["hash"], row["source"], row["path"], row["mtime"], 0, frozenset(), None)
    conn.executemany("INSERT INTO location VALUES (?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def _exclude_damaged(conn: sqlite3.Connection) -> int:
    """Inhalte, die nur beschädigt vorliegen, sind keine Versionen und sagen nichts über Autoren aus."""
    only_damaged = "SELECT hash FROM location GROUP BY hash HAVING SUM(damage IS NULL)=0"
    conn.execute(f"DELETE FROM pascal_module WHERE hash IN ({only_damaged})")
    conn.execute(f"DELETE FROM mark WHERE hash IN ({only_damaged})")
    return conn.execute(
        f"UPDATE blob SET kind='damaged', language=NULL, authorship=NULL WHERE hash IN ({only_damaged})"
    ).rowcount


def _run_file(workspace: Path, conn: sqlite3.Connection, log) -> None:
    hashes = [r["hash"] for r in conn.execute("SELECT hash FROM blob WHERE mime IS NULL")]
    for start in range(0, len(hashes), 2000):
        batch = hashes[start:start + 2000]
        paths = [str(blob_path(workspace, h)) for h in batch]
        with tempfile.NamedTemporaryFile("w", suffix=".lst") as listing:
            listing.write("\n".join(paths) + "\n")
            listing.flush()
            mimes = subprocess.run(
                ["file", "-b", "--mime-type", "-f", listing.name], capture_output=True, text=True, errors="replace",
            ).stdout.splitlines()
            descriptions = subprocess.run(
                ["file", "-b", "-f", listing.name], capture_output=True, text=True, errors="replace",
            ).stdout.splitlines()
        if len(mimes) != len(batch) or len(descriptions) != len(batch):
            raise RuntimeError("file lieferte unerwartet viele Zeilen")
        conn.executemany(
            "UPDATE blob SET mime=?, description=? WHERE hash=?",
            zip(mimes, [d[:200] for d in descriptions], batch),
        )
        conn.commit()
        log(f"  Dateityp bestimmt: {start + len(batch)}/{len(hashes)}")


def _identity_regex(names: list[str]) -> re.Pattern | None:
    if not names:
        return None
    return re.compile("|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in names), re.I)


def _owner_of(line: str, own: re.Pattern | None, group: re.Pattern | None) -> str:
    if own and own.search(line):
        return "own"
    if group and group.search(line):
        return "group"
    return "other"


def _is_text(data: bytes, mime: str | None) -> bool:
    if not data or b"\x00" in data[:8192]:
        return False
    if mime and mime.startswith("text/"):
        return True
    sample = data[:8192]
    printable = sum(1 for b in sample if b >= 32 or b in (9, 10, 12, 13, 26))
    return printable / len(sample) > 0.97


def _sniff_language(text: str) -> str | None:
    if looks_like_pascal(text):
        return "pascal"
    if re.search(r"^\s*#\s*(include|define)\b", text, re.M):
        return "c"
    if re.search(r"^\s*(\w+\s+)?(proc|segment|assume)\b", text, re.M | re.I) and re.search(r"\bmov\s", text, re.I):
        return "asm"
    return None


def _analyze_blobs(conn: sqlite3.Connection, workspace: Path, config: Config, log) -> None:
    names = defaultdict(Counter)
    for row in conn.execute("SELECT hash, name FROM location"):
        names[row["hash"]][row["name"]] += 1
    own = _identity_regex(config.names)
    group = _identity_regex(config.groups)
    archives = {
        r["hash"] for r in conn.execute("SELECT hash FROM archive WHERE status IN ('ok','partial','encrypted','failed')")
    }
    blobs = conn.execute("SELECT hash, size, mime FROM blob").fetchall()
    for index, blob in enumerate(blobs, 1):
        digest = blob["hash"]
        counter = names.get(digest)
        common = counter.most_common() if counter else []
        extensions = [_ext(name) for name, _ in common]
        main_ext = next((e for e in extensions if e not in BACKUP_LIKE), extensions[0] if extensions else "")
        language = SOURCE_LANGUAGES.get(main_ext)
        kind = "source" if language else EXT_TO_KIND.get(main_ext)
        text = None
        if blob["size"] <= MAX_TEXT_BYTES:
            data = blob_path(workspace, digest).read_bytes()
            if _is_text(data, blob["mime"]):
                text = data.decode("cp437")
        if kind == "source" and text is None:
            kind, language = None, None
        if digest in archives:
            kind = "archive"
            language = None
        elif text is not None and main_ext in BACKUP_LIKE:
            sniffed = _sniff_language(text)
            if sniffed:
                kind, language = "source", sniffed
        if kind is None:
            kind = "text" if text is not None else "unknown"

        authorship = None
        if text is not None:
            owners = set()
            marks = []
            for line_no, line in enumerate(text.splitlines(), 1):
                if _MARK.search(line):
                    owner = _owner_of(line, own, group)
                    owners.add(owner)
                    marks.append((digest, line_no, " ".join(line.split())[:160], owner))
                elif line_no <= _HEADER_LINES and kind == "source":
                    owner = _owner_of(line, own, group)
                    if owner != "other":
                        owners.add(owner)
                        marks.append((digest, line_no, " ".join(line.split())[:160], owner))
                if len(marks) >= 20:
                    break
            conn.executemany("INSERT INTO mark VALUES (?,?,?,?)", marks)
            if "own" in owners:
                authorship = "own"
            elif "group" in owners:
                authorship = "group"
            elif "other" in owners:
                authorship = "third_party"
            if language == "pascal":
                info = parse_pascal(text)
                conn.execute(
                    "INSERT INTO pascal_module VALUES (?,?,?,?)",
                    (digest, info.decl_kind, info.decl_name, json.dumps(info.uses)),
                )
        conn.execute(
            "UPDATE blob SET kind=?, language=?, authorship=? WHERE hash=?",
            (kind, language, authorship, digest),
        )
        if index % 5000 == 0:
            log(f"  Inhalte ausgewertet: {index}/{len(blobs)}")


def _propagate_authorship(conn: sqlite3.Connection) -> int:
    """Unmarkierter Code neben eigenem Code gilt als "likely_own" und bleibt zur Prüfung offen."""
    own_dirs = set()
    for row in conn.execute(
        """SELECT DISTINCT l.source, l.logical_path FROM location l JOIN blob b ON b.hash=l.hash
           WHERE b.kind='source' AND b.authorship='own'"""
    ):
        own_dirs.add((row["source"], row["logical_path"].rsplit("/", 1)[0]))
    updates = set()
    for row in conn.execute(
        """SELECT l.hash, l.source, l.logical_path FROM location l JOIN blob b ON b.hash=l.hash
           WHERE b.kind='source' AND b.proposal IS NULL"""
    ):
        if (row["source"], row["logical_path"].rsplit("/", 1)[0]) in own_dirs:
            updates.add(row["hash"])
    conn.executemany(f"UPDATE blob SET {_SET_LIKELY_OWN} WHERE hash=?", [(h,) for h in updates])
    return len(updates)


def _lines(workspace: Path, digest: str) -> frozenset[str]:
    """Zeilen für den Inhaltsvergleich, ohne Grundgerüst, das fast jede Datei enthält."""
    text = blob_path(workspace, digest).read_bytes().decode("cp437")
    normalized = (" ".join(line.split()).upper() for line in text.splitlines())
    return frozenset(line for line in normalized if line and not _BOILERPLATE.fullmatch(line))


def _lineages(workspace: Path, hashes: list[str]) -> list[list[str]]:
    """Trennt gleichnamige Dateien in Linien: Ähnliche Inhalte gehören zusammen."""
    parent = {h: h for h in hashes}

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    sets = {h: _lines(workspace, h) for h in hashes}
    for i, first in enumerate(hashes):
        for second in hashes[i + 1:]:
            a, b = sets[first], sets[second]
            union = len(a | b)
            if union and len(a & b) / union >= SIMILARITY_THRESHOLD:
                parent[find(first)] = find(second)
    groups = defaultdict(list)
    for item in hashes:
        groups[find(item)].append(item)
    return sorted(groups.values(), key=len, reverse=True)


def _best_date(conn: sqlite3.Connection, digest: str) -> tuple[str | None, bool]:
    chosen = conn.execute("SELECT date FROM version_date WHERE hash=?", (digest,)).fetchone()
    if chosen:
        return chosen["date"], True
    rows = conn.execute("SELECT mtime, date_ok FROM location WHERE hash=?", (digest,)).fetchall()
    good = Counter(r["mtime"] for r in rows if r["date_ok"])
    if good:
        return good.most_common(1)[0][0], True
    return (rows[0]["mtime"] if rows else None), False


def build_families(conn: sqlite3.Connection, workspace: Path) -> int:
    by_name = defaultdict(list)
    query = """SELECT b.hash, b.language, p.decl_name FROM blob b
               LEFT JOIN pascal_module p ON p.hash=b.hash
               WHERE b.kind='source' AND b.size <= ?"""
    for row in conn.execute(query, (MAX_TEXT_BYTES,)).fetchall():
        name = row["decl_name"]
        if not name:
            names = conn.execute(
                "SELECT name, COUNT(*) AS n FROM location WHERE hash=? GROUP BY name ORDER BY n DESC LIMIT 1",
                (row["hash"],),
            ).fetchone()
            name = _stem(names["name"]) if names else row["hash"][:8]
        by_name[(name, row["language"])].append(row["hash"])

    count = 0
    for (name, language), hashes in sorted(by_name.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        count += _build_group(conn, workspace, name, language, hashes)
    return count


def _build_group(conn: sqlite3.Connection, workspace: Path, name: str, language: str | None, hashes: list[str]) -> int:
    pins = defaultdict(list)
    pinned = set()
    for digest in hashes:
        row = conn.execute("SELECT label FROM lineage_pin WHERE hash=?", (digest,)).fetchone()
        if row:
            pins[row["label"]].append(digest)
            pinned.add(digest)
    groups = list(pins.values()) + _lineages(workspace, [h for h in hashes if h not in pinned])
    groups.sort(key=len, reverse=True)
    for lineage, members in enumerate(groups, 1):
        family_id = conn.execute(
            "INSERT INTO family(name, lineage, language) VALUES (?,?,?)", (name, lineage, language)
        ).lastrowid
        dated = [(digest, *_best_date(conn, digest)) for digest in members]
        dated.sort(key=lambda item: (not item[2], item[1] or "", item[0]))
        conn.executemany(
            "INSERT INTO family_member VALUES (?,?,?,?,?)",
            [(family_id, d, seq, date, int(ok)) for seq, (d, date, ok) in enumerate(dated, 1)],
        )
    return len(groups)


def rebuild_family_group(conn: sqlite3.Connection, workspace: Path, digest: str) -> None:
    """Baut nach einer Korrektur nur die Linien mit demselben Namen neu auf."""
    row = conn.execute(
        "SELECT f.name, f.language FROM family f JOIN family_member m ON m.family_id=f.id WHERE m.hash=?", (digest,)
    ).fetchone()
    if row is None:
        return
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM family WHERE name=? AND language IS ?", (row["name"], row["language"])
    )]
    marks = ",".join("?" * len(ids))
    hashes = [r["hash"] for r in conn.execute(f"SELECT hash FROM family_member WHERE family_id IN ({marks})", ids)]
    conn.execute(f"DELETE FROM family_member WHERE family_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM family WHERE id IN ({marks})", ids)
    _build_group(conn, workspace, row["name"], row["language"], hashes)


def _spread_family_authorship(conn: sqlite3.Connection) -> int:
    """(Wahrscheinlich) eigene Version in einer Linie: Unmarkierte Versionen gelten als "likely_own"."""
    cursor = conn.execute(
        f"""UPDATE blob SET {_SET_LIKELY_OWN} WHERE proposal IS NULL AND hash IN (
             SELECT m.hash FROM family_member m WHERE m.family_id IN (
               SELECT m2.family_id FROM family_member m2 JOIN blob b ON b.hash=m2.hash
               WHERE b.authorship IN ('own','likely_own')))"""
    )
    return cursor.rowcount


def classify(conn: sqlite3.Connection, workspace: Path, config: Config, log=print) -> None:
    for table in DERIVED_TABLES:
        conn.execute(f"DELETE FROM {table}")
    log(f"  {build_locations(conn)} Fundorte aufgebaut")
    conn.commit()
    _run_file(workspace, conn, log)
    _analyze_blobs(conn, workspace, config, log)
    log(f"  {_exclude_damaged(conn)} beschädigte Inhalte ausgeschlossen")
    conn.execute("UPDATE blob SET proposal=authorship")
    log(f"  {apply_decisions(conn)} Entscheidungen angewendet")
    conn.commit()
    log(f"  {_propagate_authorship(conn)} Dateien neben eigenem Code als wahrscheinlich eigen markiert")
    log(f"  {build_families(conn, workspace)} Versionsfamilien gebildet")
    log(f"  {_spread_family_authorship(conn)} weitere Versionen über ihre Familie zugeordnet")
    conn.commit()
