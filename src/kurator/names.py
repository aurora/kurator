"""Names inside archives (ADR-0023, ADR-0025): raw bytes for catalogs made before they were kept, the report,
and the owner's choice of encoding for one archive.

Kurator never picks an encoding for names by itself. The report shows what it found, and the owner decides.
"""

import shutil
import sqlite3
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .archive import EXTENSIONS, carve
from .classify import classify
from .config import Config
from .namecodec import AUTO, NameResolver, build_name_rules, check_names_encoding, decode_name
from .paths import glob_regex
from .rawnames import decode_auto, has_high_bytes, listing_pairs
from .scan import blob_path

SAMPLE_NAMES = 5


def _non_ascii(text: str) -> bool:
    return any(ord(char) > 127 for char in text)


def backfill_raw(conn: sqlite3.Connection, workspace: Path, log=print) -> tuple[int, int]:
    """Finds the raw bytes of names in archives that were unpacked before they were kept. The archive is listed
    again, nothing is unpacked. Returns (names found, names that no listing could match)."""
    candidates = conn.execute(
        """SELECT DISTINCT a.hash, a.format, a.tool, b.container_format FROM archive a JOIN blob b ON b.hash=a.hash
           JOIN archive_member m ON m.container=a.hash WHERE m.raw IS NULL AND a.status IN ('ok','partial')"""
    ).fetchall()
    found = unmatched = 0
    scratch = Path(tempfile.mkdtemp(dir=workspace))
    try:
        for row in candidates:
            members = conn.execute("SELECT path FROM archive_member WHERE container=? AND raw IS NULL", (row["hash"],)).fetchall()
            if not any(_non_ascii(m["path"]) for m in members):
                continue
            source = blob_path(workspace, row["hash"])
            offset = int(row["container_format"].rsplit(":", 1)[1])
            target = scratch / f"input.{EXTENSIONS.get(row['format'], row['format'])}"
            target.unlink(missing_ok=True)
            if offset:
                carve(source, offset, target)
            else:
                target.symlink_to(source)
            pairs = listing_pairs(target, scratch)
            if pairs is None:
                unmatched += sum(_non_ascii(m["path"]) for m in members)
                continue
            by_name = {}
            for under_cp437, under_iso in pairs:
                if under_cp437 == under_iso:
                    continue
                raw = under_iso.encode("latin-1", "ignore")
                for key in (under_cp437, decode_auto(raw), under_iso):
                    by_name.setdefault(key, raw)
            for member in members:
                if not _non_ascii(member["path"]):
                    continue
                raw = by_name.get(member["path"])
                if raw is None and "kurator-zip" in (row["tool"] or ""):
                    raw = _cp437_bytes(member["path"])  # the ZIP salvage read every name as cp437, which loses nothing
                if raw is None or not has_high_bytes(raw):
                    unmatched += 1
                    continue
                conn.execute("UPDATE archive_member SET raw=? WHERE container=? AND path=?", (raw, row["hash"], member["path"]))
                found += 1
            conn.commit()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    log(f"  raw name bytes found for {found} names; {unmatched} could not be matched")
    return found, unmatched


def _cp437_bytes(path: str) -> bytes | None:
    try:
        return path.encode("cp437")
    except UnicodeEncodeError:
        return None


@dataclass
class ArchiveNames:
    path: str
    source: str
    digest: str
    names: int = 0  # names with bytes above 127
    utf8: int = 0  # of those, valid UTF-8
    encoding: str = AUTO
    basis: str = "default"
    samples: list[tuple[str, str]] = field(default_factory=list)  # (as read now, as read by default)


@dataclass
class Analysis:
    default: str
    rules: int
    archives: list[ArchiveNames]
    without_raw: int  # members with a name above 127 whose raw bytes are not known
    unmatched_rules: list[str]  # patterns of [[names.rules]] that no archive matches


def _valid_utf8(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def analyse(conn: sqlite3.Connection, config: Config) -> Analysis:
    rules = build_name_rules(config.names_rules)
    resolver = NameResolver(conn, rules, config.names_default)
    places = defaultdict(list)
    for row in conn.execute("SELECT hash, source, logical_path FROM location ORDER BY source, logical_path"):
        places[row["hash"]].append((row["source"], row["logical_path"]))
    raws = defaultdict(list)
    without_raw = 0
    for row in conn.execute("SELECT container, path, raw FROM archive_member"):
        if row["raw"] is not None:
            raws[row["container"]].append(row["raw"])
        elif _non_ascii(row["path"]):
            without_raw += 1
    archives = []
    for digest, found in raws.items():
        if digest not in places:
            continue
        source, path = places[digest][0]
        encoding, basis = resolver.for_archive(digest, source, path)
        item = ArchiveNames(path, source, digest, len(found), sum(_valid_utf8(r) for r in found), encoding, basis)
        for raw in found[:SAMPLE_NAMES]:
            item.samples.append((decode_name(raw, encoding), decode_auto(raw)))
        archives.append(item)
    archives.sort(key=lambda a: (a.source, a.path))
    unmatched = []
    for rule in rules:
        if not any(rule.matches(s, p) for spots in places.values() for s, p in spots):
            unmatched.append(rule.pattern)
    return Analysis(config.names_default, len(rules), archives, without_raw, unmatched)


def format_report(analysis: Analysis, top: int = 20) -> str:
    lines = [f"Default for names: {analysis.default}; {analysis.rules} rule(s) in [[names.rules]]", ""]
    if analysis.without_raw:
        lines += [
            f"{analysis.without_raw} name(s) above 127 have no raw bytes (made before they were kept). "
            "Run: kurator names --backfill", "",
        ]
    lines.append(f"{len(analysis.archives)} archive(s) hold names with bytes above 127:")
    for item in analysis.archives[:top]:
        lines.append(
            f"  {item.digest[:12]}  {item.source}:{item.path}: {item.names} name(s), {item.utf8} valid UTF-8, read as {item.encoding} ({item.basis})"
        )
        for now, default in item.samples[:3]:
            lines.append(f"      {now}" + ("" if now == default else f"   (default: {default})"))
    if len(analysis.archives) > top:
        lines.append(f"  ... and {len(analysis.archives) - top} more")
    if analysis.unmatched_rules:
        lines += ["", "Rules that match no archive:"] + [f"  {pattern}" for pattern in analysis.unmatched_rules]
    return "\n".join(lines)


def _rebuild(conn: sqlite3.Connection, workspace: Path, config: Config, log) -> int:
    """Everything derived from the places is made again with the encodings in force: kinds, lineages and packages
    follow the names, as after `kurator classify`. Decisions are not touched."""
    classify(conn, workspace, config, log=log)
    return conn.execute("SELECT COUNT(*) FROM location").fetchone()[0]


def choose_names(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str, encoding: str, log=lambda *_: None) -> int:
    """The owner's choice for the names inside one archive. Classifies again, and returns how many places there are."""
    encoding = check_names_encoding(encoding)
    if conn.execute("SELECT 1 FROM archive WHERE hash=?", (digest,)).fetchone() is None:
        raise ValueError("This content is not an archive")
    conn.execute(
        "INSERT OR REPLACE INTO names_choice(hash, encoding, chosen_at) VALUES (?,?,?)",
        (digest, encoding, datetime.now().isoformat(timespec="seconds")),
    )
    return _rebuild(conn, workspace, config, log)


def clear_names_choice(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str, log=lambda *_: None) -> int:
    conn.execute("DELETE FROM names_choice WHERE hash=?", (digest,))
    return _rebuild(conn, workspace, config, log)


def archive_encoding(conn: sqlite3.Connection, config: Config, digest: str) -> tuple[str, str]:
    """(encoding, basis) for the names inside an archive, at its first place."""
    resolver = NameResolver(conn, build_name_rules(config.names_rules), config.names_default)
    place = conn.execute(
        "SELECT source, logical_path FROM location WHERE hash=? ORDER BY source, logical_path LIMIT 1", (digest,)
    ).fetchone()
    if place is None:
        return config.names_default, "default"
    return resolver.for_archive(digest, place["source"], place["logical_path"])


def preview_names(conn: sqlite3.Connection, config: Config, digest: str, encoding: str, limit: int = 12) -> list[tuple[str, str]]:
    """(the name as read now, as read with `encoding`) for names that differ. Nothing is written."""
    encoding = check_names_encoding(encoding)
    now, _ = archive_encoding(conn, config, digest)
    found = []
    for row in conn.execute("SELECT raw FROM archive_member WHERE container=? AND raw IS NOT NULL ORDER BY path", (digest,)):
        before, after = decode_name(row["raw"], now), decode_name(row["raw"], encoding)
        if before != after:
            found.append((before, after))
    return found[:limit]


def stale_patterns(conn: sqlite3.Connection, config: Config) -> list[str]:
    """Patterns of path rules that match no place (after a change of encoding, for example)."""
    places = [r["logical_path"] for r in conn.execute("SELECT logical_path FROM location")]
    stale = []
    for section, rules in (("tidy", config.tidy_rules), ("encoding", config.encoding_rules), ("names", config.names_rules)):
        for rule in rules:
            regex = glob_regex(rule["pattern"])
            if not any(regex.fullmatch(p) for p in places):
                stale.append(f"[[{section}.rules]] {rule['pattern']}")
    return stale
