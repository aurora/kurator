"""Catalogues sources and recursively unpacks every archive found.

Each archive is processed once, however often it occurs. An interrupted run can resume, because
results are committed per archive.
"""

import hashlib
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .archive import extract, sniff_format
from .config import Config
from .rawnames import NameIndex, decode_auto, raw_of


def blob_path(workspace: Path, digest: str) -> Path:
    return workspace / "blobs" / digest[:2] / digest


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _clean_name(raw: str) -> str:
    """Paths from old archives can contain bytes that SQLite rejects as text."""
    data = os.fsencode(raw)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp437")


def _iso(timestamp: float, as_utc: bool) -> str | None:
    try:
        moment = datetime.fromtimestamp(timestamp, timezone.utc if as_utc else None)
    except (OSError, OverflowError, ValueError):
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def _ingest_file(conn: sqlite3.Connection, workspace: Path, path: Path, name: str, depth: int) -> str:
    digest = _hash_file(path)
    target = blob_path(workspace, digest)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        scratch = target.with_suffix(".tmp")
        shutil.copyfile(path, scratch, follow_symlinks=False)
        scratch.chmod(0o444)
        scratch.replace(target)
    row = conn.execute("SELECT depth FROM blob WHERE hash=?", (digest,)).fetchone()
    if row is None:
        sniffed = sniff_format(target, name)
        fmt = f"{sniffed[0]}:{sniffed[1]}" if sniffed else None
        conn.execute(
            "INSERT INTO blob(hash, size, container_format, depth) VALUES (?,?,?,?)",
            (digest, target.stat().st_size, fmt, depth),
        )
    elif depth < row["depth"]:
        conn.execute("UPDATE blob SET depth=? WHERE hash=?", (depth, digest))
    return digest


def _walk_named(root: Path, index: NameIndex | None = None):
    """Regular files inside root only; symbolic links are never followed. Yields the file, its path under the
    default reading of names, and the raw bytes of the name when they matter (ADR-0023, ADR-0025)."""
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(base, d)))
        for name in sorted(files):
            path = Path(base) / name
            if path.is_file() and not path.is_symlink():
                relative = str(path.relative_to(root))
                raw = raw_of(index, os.fsencode(relative))
                yield path, (decode_auto(raw) if raw is not None else _clean_name(relative)), raw


def scan_source(conn: sqlite3.Connection, workspace: Path, name: str, root: Path, log=print) -> int:
    if not root.is_dir():
        raise SystemExit(f"Source not found: {root}")
    conn.execute("INSERT OR IGNORE INTO source(name, root) VALUES (?,?)", (name, str(root)))
    source_id = conn.execute("SELECT id FROM source WHERE name=?", (name,)).fetchone()["id"]
    conn.execute("DELETE FROM occurrence WHERE source_id=?", (source_id,))
    count = 0
    for path, rel, raw in _walk_named(root):
        digest = _ingest_file(conn, workspace, path, path.name, 0)
        conn.execute(
            "INSERT INTO occurrence(source_id, path, hash, mtime, raw) VALUES (?,?,?,?,?)",
            (source_id, rel, digest, _iso(path.stat().st_mtime, as_utc=False), raw),
        )
        count += 1
        if count % 1000 == 0:
            conn.commit()
            log(f"  {count} files recorded")
    conn.execute(
        "UPDATE source SET root=?, scanned_at=? WHERE id=?",
        (str(root), datetime.now().isoformat(timespec="seconds"), source_id),
    )
    conn.commit()
    return count


def _pending(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT b.hash, b.container_format, b.depth FROM blob b
           LEFT JOIN archive a ON a.hash = b.hash
           WHERE b.container_format IS NOT NULL AND a.hash IS NULL
           ORDER BY b.depth, b.hash"""
    ).fetchall()


def _process(conn: sqlite3.Connection, workspace: Path, config: Config, row: sqlite3.Row, scratch_root: Path) -> str:
    digest = row["hash"]
    fmt, offset = row["container_format"].rsplit(":", 1)
    if row["depth"] >= config.max_depth:
        conn.execute(
            "INSERT INTO archive(hash, format, status, message) VALUES (?,?,?,?)",
            (digest, fmt, "too_deep", f"Tiefe {row['depth']}"),
        )
        return "too_deep"
    job = Path(tempfile.mkdtemp(dir=scratch_root))
    try:
        result = extract(
            blob_path(workspace, digest), fmt, int(offset), job,
            config.tool_timeout_seconds, config.max_archive_bytes,
        )
        conn.execute(
            "INSERT INTO archive(hash, format, status, tool, message) VALUES (?,?,?,?,?)",
            (digest, fmt, result.status, result.tool, result.message),
        )
        members = 0
        if result.out_dir is not None:
            for path, rel, raw in _walk_named(result.out_dir, result.names):
                member = _ingest_file(conn, workspace, path, path.name, row["depth"] + 1)
                conn.execute(
                    "INSERT OR REPLACE INTO archive_member(container, path, hash, mtime, raw) VALUES (?,?,?,?,?)",
                    (digest, rel, member, _iso(path.stat().st_mtime, as_utc=True), raw),
                )
                members += 1
        conn.execute("UPDATE archive SET member_count=? WHERE hash=?", (members, digest))
        return result.status
    finally:
        shutil.rmtree(job, ignore_errors=True)


def unpack_all(conn: sqlite3.Connection, workspace: Path, config: Config, log=print) -> dict[str, int]:
    scratch_root = workspace / "scratch"
    shutil.rmtree(scratch_root, ignore_errors=True)
    scratch_root.mkdir(parents=True)
    stats: dict[str, int] = {}
    try:
        while pending := _pending(conn):
            log(f"  {len(pending)} Archive in dieser Runde")
            for index, row in enumerate(pending, 1):
                status = _process(conn, workspace, config, row, scratch_root)
                conn.commit()
                stats[status] = stats.get(status, 0) + 1
                if index % 100 == 0:
                    log(f"  {index}/{len(pending)}: {stats}")
    finally:
        shutil.rmtree(scratch_root, ignore_errors=True)
    return stats
