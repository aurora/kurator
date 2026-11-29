"""Derives locations, file kinds, authorship and version lineages from the catalogued data."""

import json
import re
import sqlite3
import subprocess
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .config import Config
from .dating import estimate_year, marked_year
from .db import DERIVED_TABLES, classify_done
from .decisions import apply_decisions
from .filetypes import KINDS, extension_of as _ext
from .pascal import looks_like_pascal, parse_pascal
from .namecodec import AUTO, NameResolver, build_name_rules, decode_name
from .scan import blob_path
from .textcodec import DEFAULT_ENCODING, apply_encodings, build_rules, decode, encoding_of

MAX_TEXT_BYTES = 4_000_000
FIRST_PLAUSIBLE_YEAR = 1981
SIMILARITY_THRESHOLD = 0.3

BACKUP_LIKE = set(KINDS["backup"]) | {"", "TMP", "$$$", "PA_"}

_MARK = re.compile(
    r"(\(c\)|©|\bcopyright\b)\s*(\(c\))?\s*(by\b|\d{2}|[a-z]+ )"
    r"|\b(written|coded|code|programmed|programmiert|geschrieben)\s+(by|von)\b"
    r"|\b(autor|author|autoren|authors)\b\s*(:(?!=|\s*string\b)|by\b|von\b)",
    re.I,
)
_HEADER_LINES = 30
ESTIMATES = ('notice', 'marked')  # dates that know only their year
# The proposal always changes, the effective value only if no human has decided.
_SET_LIKELY_OWN = (
    "proposal='likely_own', "
    "authorship=COALESCE((SELECT d.authorship FROM decision d WHERE d.hash=blob.hash), 'likely_own')"
)
_BOILERPLATE = re.compile(r"(UNIT \w+;|PROGRAM \w+;|INTERFACE|IMPLEMENTATION|BEGIN|END[.;]?|VAR|CONST|TYPE|\{|\})")


def _stem(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0].upper()


def _date_ok(mtime: str | None) -> bool:
    if not mtime:
        return False
    return FIRST_PLAUSIBLE_YEAR <= int(mtime[:4]) <= datetime.now().year


def build_locations(conn: sqlite3.Connection, name_rules=(), name_default: str = AUTO) -> int:
    """Creates all locations of each content, for example VOL2/CODE.RAR!/LIB/UTILS.PAS.

    The names inside an archive are read with the encoding that applies to the archive (ADR-0023). The path under
    the default reading is kept next to it, so that sensitive patterns see both."""
    resolver = NameResolver(conn, name_rules, name_default)
    members = defaultdict(list)
    damages = {(r["container"], r["path"]): r["damage"] for r in conn.execute("SELECT * FROM damaged_member")}
    for row in conn.execute("SELECT container, path, raw, hash, mtime FROM archive_member"):
        damage = damages.get((row["container"], row["path"]))
        members[row["container"]].append((row["path"], row["raw"], row["hash"], row["mtime"], damage))

    rows = []

    def visit(digest, source, logical, default, mtime, depth, chain, damage, used, raw_path):
        name = logical.rsplit("/", 1)[-1]
        rows.append((
            digest, source, logical, name, mtime, int(_date_ok(mtime)), depth, damage,
            default if default != logical else None, used if used != AUTO else None, raw_path,
        ))
        if digest in chain:
            return
        encoding, _ = resolver.for_archive(digest, source, logical)
        for path, raw, child, child_time, child_damage in members.get(digest, ()):
            shown = decode_name(raw, encoding) if raw is not None and encoding != AUTO else path
            below = None
            if raw_path is not None or raw is not None:
                below = (raw_path if raw_path is not None else logical.encode("utf-8")) + b"!/" + (raw if raw is not None else path.encode("utf-8"))
            visit(child, source, f"{logical}!/{shown}", f"{default}!/{path}", child_time, depth + 1, chain | {digest}, child_damage, encoding, below)

    occurrences = conn.execute(
        "SELECT s.name AS source, o.path, o.raw, o.hash, o.mtime FROM occurrence o JOIN source s ON s.id=o.source_id"
    ).fetchall()
    for row in occurrences:
        encoding = resolver.for_loose(row["source"], row["path"]) if row["raw"] is not None else AUTO
        shown = decode_name(row["raw"], encoding) if row["raw"] is not None and encoding != AUTO else row["path"]
        visit(row["hash"], row["source"], shown, row["path"], row["mtime"], 0, frozenset(), None, encoding, row["raw"])
    conn.executemany("INSERT INTO location VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def _exclude_damaged(conn: sqlite3.Connection) -> int:
    """Content that exists only in damaged form is no version and says nothing about authors."""
    only_damaged = "SELECT hash FROM location GROUP BY hash HAVING SUM(damage IS NULL)=0"
    conn.execute(f"DELETE FROM pascal_module WHERE hash IN ({only_damaged})")
    conn.execute(f"DELETE FROM mark WHERE hash IN ({only_damaged})")
    conn.execute(f"DELETE FROM text_year WHERE hash IN ({only_damaged})")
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
            raise RuntimeError("`file` returned an unexpected number of lines")
        conn.executemany(
            "UPDATE blob SET mime=?, description=? WHERE hash=?",
            zip(mimes, [d[:200] for d in descriptions], batch),
        )
        conn.commit()
        log(f"  file types determined: {start + len(batch)}/{len(hashes)}")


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


def authorship_from_owners(owners: set[str]) -> str | None:
    """The value of the names that count (ADR-0031). The owner or a group of theirs together with others is
    "mixed": it stays open until the owner decides."""
    if owners & {"own", "group"} and "other" in owners:
        return "mixed"
    if "group" in owners:
        return "group"
    if "own" in owners:
        return "own"
    if "other" in owners:
        return "third_party"
    return None


def annotated_owners(conn: sqlite3.Connection, digest: str, own: re.Pattern | None, group: re.Pattern | None) -> set[str]:
    """Owners named in the markings of a human. They replace what the heuristic found in the same file. If an
    `owner` is marked, only those markings count, and otherwise the `author` markings (ADR-0031)."""
    rows = conn.execute(
        "SELECT meaning, text FROM annotation WHERE hash=? AND meaning IN ('owner','author')", (digest,)
    ).fetchall()
    counted = [row for row in rows if row["meaning"] == "owner"] or rows
    return {_owner_of(row["text"], own, group) for row in counted}


def texts_authorship(texts: list[str], config: Config) -> str | None:
    """The authorship that these texts, each naming an owner or author, propose together."""
    own, group = _identity_regex(config.names), _identity_regex(config.groups)
    return authorship_from_owners({_owner_of(text, own, group) for text in texts})


def document_authorship(conn: sqlite3.Connection, digest: str, config: Config) -> str | None:
    """What the markings of one content propose."""
    own, group = _identity_regex(config.names), _identity_regex(config.groups)
    return authorship_from_owners(annotated_owners(conn, digest, own, group))


def text_authorship(text: str, config: Config) -> str | None:
    """The authorship that a text naming an owner or author proposes."""
    return texts_authorship([text], config)


def apply_annotation_authorship(conn: sqlite3.Connection, digests: list[str], config: Config) -> None:
    """After markings changed: update the proposals of these contents without a full classify run."""
    own, group = _identity_regex(config.names), _identity_regex(config.groups)
    for digest in digests:
        owners = annotated_owners(conn, digest, own, group)
        if not owners:
            owners = {r["owner"] for r in conn.execute("SELECT DISTINCT owner FROM mark WHERE hash=?", (digest,))}
        proposal = authorship_from_owners(owners)
        conn.execute(
            """UPDATE blob SET proposal=?,
                   authorship=COALESCE((SELECT d.authorship FROM decision d WHERE d.hash=blob.hash), ?)
               WHERE hash=? AND kind<>'damaged'""",
            (proposal, proposal, digest),
        )
    _propagate_authorship(conn)
    _spread_family_authorship(conn)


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


def _languages_beside_backups(conn: sqlite3.Connection, config: Config) -> dict[str, str]:
    """For a content found only under backup names: the language of the source file of the same stem in the same
    folder, if there is exactly one such language (ADR-0032)."""
    beside = defaultdict(set)  # (source, folder, stem) -> languages of the source files there
    backups = defaultdict(list)  # hash -> the places of its backup names
    other = set()  # contents that also have a name that is no backup name
    for row in conn.execute("SELECT hash, source, logical_path, name FROM location"):
        kind, language = config.types.of(_ext(row["name"]))
        place = (row["source"], row["logical_path"].rsplit("/", 1)[0], _stem(row["name"]))
        if kind == "backup":
            backups[row["hash"]].append(place)
        else:
            other.add(row["hash"])
            if kind == "source":
                beside[place].add(language)
    found = {}
    for digest, places in backups.items():
        languages = {language for place in places for language in beside.get(place, ())}
        if digest not in other and len(languages) == 1:
            found[digest] = languages.pop()
    return found


def _analyze_blobs(conn: sqlite3.Connection, workspace: Path, config: Config, log, only: list[str] | None = None) -> None:
    names = defaultdict(Counter)
    for row in conn.execute("SELECT hash, name FROM location"):
        names[row["hash"]][row["name"]] += 1
    own = _identity_regex(config.names)
    group = _identity_regex(config.groups)
    archives = {
        r["hash"] for r in conn.execute("SELECT hash FROM archive WHERE status IN ('ok','partial','encrypted','failed')")
    }
    beside = _languages_beside_backups(conn, config)
    blobs = conn.execute("SELECT hash, size, mime, encoding FROM blob").fetchall()
    if only is not None:
        wanted = set(only)
        blobs = [blob for blob in blobs if blob["hash"] in wanted]
    for index, blob in enumerate(blobs, 1):
        digest = blob["hash"]
        counter = names.get(digest)
        common = counter.most_common() if counter else []
        extensions = [_ext(name) for name, _ in common]
        main_ext = next((e for e in extensions if e not in BACKUP_LIKE), extensions[0] if extensions else "")
        kind, language = config.types.of(main_ext)
        text = None
        if blob["size"] <= MAX_TEXT_BYTES:
            data = blob_path(workspace, digest).read_bytes()
            if _is_text(data, blob["mime"]):
                text = decode(data, blob["encoding"] or DEFAULT_ENCODING)
        if kind == "source" and text is None:
            kind, language = None, None
        if digest in archives:
            kind = "archive"
            language = None
        elif text is not None and (main_ext in BACKUP_LIKE or digest in beside):
            sniffed = _sniff_language(text) or beside.get(digest)  # the text first, then its neighbour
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
            authorship = authorship_from_owners(annotated_owners(conn, digest, own, group) or owners)
            if kind == "source":
                estimated = estimate_year(text)
                if estimated:
                    conn.execute("INSERT INTO text_year VALUES (?,?,?)", (digest, *estimated))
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
            log(f"  contents analysed: {index}/{len(blobs)}")


def reanalyse_content(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str) -> None:
    """After the encoding of one content changed: derives what depends on its text again, for this content only."""
    row = conn.execute("SELECT kind FROM blob WHERE hash=?", (digest,)).fetchone()
    if row is None or row["kind"] == "damaged":
        return
    for table in ("mark", "text_year", "pascal_module"):
        conn.execute(f"DELETE FROM {table} WHERE hash=?", (digest,))
    _analyze_blobs(conn, workspace, config, lambda _: None, only=[digest])
    conn.execute("UPDATE blob SET proposal=authorship WHERE hash=?", (digest,))
    apply_decisions(conn)
    apply_annotation_authorship(conn, [digest], config)


def _propagate_authorship(conn: sqlite3.Connection) -> int:
    """Unmarked code next to own code counts as "likely_own" and stays open for review."""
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


def _lines(conn: sqlite3.Connection, workspace: Path, digest: str) -> frozenset[str]:
    """Lines for comparing content, without the boilerplate that nearly every file contains."""
    text = decode(blob_path(workspace, digest).read_bytes(), encoding_of(conn, digest))
    normalized = (" ".join(line.split()).upper() for line in text.splitlines())
    return frozenset(line for line in normalized if line and not _BOILERPLATE.fullmatch(line))


def _lineages(conn: sqlite3.Connection, workspace: Path, hashes: list[str]) -> list[list[str]]:
    """Separates files of the same name into lineages: similar content belongs together."""
    parent = {h: h for h in hashes}

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    sets = {h: _lines(conn, workspace, h) for h in hashes}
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


def _best_date(conn: sqlite3.Connection, digest: str) -> tuple[str | None, bool, str]:
    """Returns date, whether it is usable, and its source: manual, marked, file, notice or none."""
    chosen = conn.execute("SELECT date FROM version_date WHERE hash=?", (digest,)).fetchone()
    if chosen:
        return chosen["date"], True, "manual"
    years = [marked_year(r["text"]) for r in conn.execute("SELECT text FROM annotation WHERE hash=? AND meaning='year'", (digest,))]
    if any(years):
        return f"{max(y for y in years if y)}-01-01T00:00:00", True, "marked"
    rows = conn.execute("SELECT mtime, date_ok FROM location WHERE hash=?", (digest,)).fetchall()
    good = Counter(r["mtime"] for r in rows if r["date_ok"])
    if good:
        return good.most_common(1)[0][0], True, "file"
    noted = conn.execute("SELECT year FROM text_year WHERE hash=?", (digest,)).fetchone()
    if noted:
        return f"{noted['year']}-01-01T00:00:00", True, "notice"
    return (rows[0]["mtime"] if rows else None), False, "none"


def _version_order(item: tuple[str, str | None, bool, str]) -> tuple:
    """An estimate knows only its year, and a notice is often older than its file: exact dates of that year go first."""
    digest, date, usable, source = item
    return not usable, (date or "")[:4], source in ESTIMATES, date or "", digest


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
    groups = list(pins.values()) + _lineages(conn, workspace, [h for h in hashes if h not in pinned])
    groups.sort(key=len, reverse=True)
    for lineage, members in enumerate(groups, 1):
        family_id = conn.execute(
            "INSERT INTO family(name, lineage, language) VALUES (?,?,?)", (name, lineage, language)
        ).lastrowid
        dated = [(digest, *_best_date(conn, digest)) for digest in members]
        dated.sort(key=_version_order)
        conn.executemany(
            "INSERT INTO family_member VALUES (?,?,?,?,?,?)",
            [(family_id, d, seq, date, int(ok), source) for seq, (d, date, ok, source) in enumerate(dated, 1)],
        )
    return len(groups)


def rebuild_family_group(conn: sqlite3.Connection, workspace: Path, digest: str) -> None:
    """After a correction, rebuilds only the lineages with the same name."""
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
    """If a lineage has an own or likely own version, its unmarked versions count as "likely_own"."""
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
    log(f"  {build_locations(conn, build_name_rules(config.names_rules), config.names_default)} places built")
    log(f"  {apply_encodings(conn, build_rules(config.encoding_rules), config.encoding_default)} contents read in a non-default encoding")
    conn.commit()
    _run_file(workspace, conn, log)
    _analyze_blobs(conn, workspace, config, log)
    log(f"  {_exclude_damaged(conn)} damaged contents excluded")
    conn.execute("UPDATE blob SET proposal=authorship")
    log(f"  {apply_decisions(conn)} decisions applied")
    conn.commit()
    log(f"  {_propagate_authorship(conn)} files next to own code marked as likely own")
    log(f"  {build_families(conn, workspace)} lineage groups built")
    log(f"  {_spread_family_authorship(conn)} more versions assigned through their family")
    classify_done(conn)
    conn.commit()
