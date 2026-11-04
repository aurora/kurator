"""Rettet aus beschädigten Archiven, was noch zu retten ist.

Mehrere Werkzeuge versuchen dasselbe Archiv, pro Datei gewinnt das beste Ergebnis. Eine Datei
gilt nur als unversehrt, wenn ein Werkzeug ihre Prüfsumme bestätigt. Alles andere wird als
Schaden festgehalten und nie als normale Version behandelt. Fehlende Daten werden nicht erfunden.
"""

import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .archive import (
    DEFAULT_CHAIN, EXTENSIONS, TOOLCHAINS, carve, member_key, run_tool, unrar_keep_broken, zip_directory,
)
from .config import Config
from .scan import _ingest_file, _iso, _walk_files, blob_path, unpack_all

_FAILED_LINES = (
    re.compile(r"^\s*(.+?)\s+\(\d+ B\)\.\.\. Failed!", re.M),  # unar
    re.compile(r"^(.+?)\s+- (?:checksum error|.*corrupt.*)", re.M),  # unrar
    re.compile(r"^ERROR: [^:\n]*: (.+)$", re.M),  # 7z
)
_REPORTS_PER_FILE = {"unar", "unrar", "7z"}
_LOCAL_HEADER = re.compile(rb"PK\x03\x04")
_INFLATE_CHUNK = 256


@dataclass
class Recovered:
    path: str
    file: Path
    intact: bool
    expected_size: int | None = None
    clean_stop: bool = False        # endet genau an der Schadstelle, ohne angehängten Datenmüll


_key = member_key


def _failed_names(output: str) -> set[str]:
    cleaned = output.replace("\r", "\n").replace("\b", "")
    return {_key(name) for regex in _FAILED_LINES for name in regex.findall(cleaned)}


def _listing(path: Path, cwd: Path) -> dict[str, tuple[str, int]]:
    """Erwartete Dateien aus Inhaltsverzeichnissen, soweit diese noch lesbar sind."""
    expected: dict[str, tuple[str, int]] = {}
    try:
        done = subprocess.run(
            ["lsar", "-j", "-e", "IBM437", str(path)], cwd=cwd, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=60, env={**os.environ, "TZ": "UTC"},
        )
        for entry in json.loads(done.stdout).get("lsarContents", []):
            name = entry.get("XADFileName")
            if name and not entry.get("XADIsDirectory") and entry.get("XADFileSize") is not None:
                expected[_key(name)] = (name, entry["XADFileSize"])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {**zip_directory(path), **expected}


def _inflate_as_far_as_possible(data: bytes, limit: int) -> bytes:
    inflater = zlib.decompressobj(-15)
    output = bytearray()
    try:
        for start in range(0, len(data), _INFLATE_CHUNK):
            output += inflater.decompress(data[start:start + _INFLATE_CHUNK])
            if len(output) > limit:
                break
    except zlib.error:
        pass
    return bytes(output[:limit])


def salvage_zip(path: Path, out: Path, max_bytes: int) -> list[Recovered]:
    """Liest ZIP-Dateien über ihre lokalen Köpfe, kommt also ohne Inhaltsverzeichnis aus."""
    data = path.read_bytes()
    results = []
    resume_at = 0
    for match in _LOCAL_HEADER.finditer(data):
        pos = match.start()
        if pos < resume_at or pos + 30 > len(data):
            continue
        flags, method, _, _, crc, packed, size, name_len, extra_len = struct.unpack_from("<HHHHIIIHH", data, pos + 6)
        raw_name = data[pos + 30:pos + 30 + name_len]
        name = raw_name.decode("cp437")
        start = pos + 30 + name_len + extra_len
        if not name or name.endswith("/") or flags & 1 or method not in (0, 8):
            continue
        has_sizes = not flags & 8 and size > 0
        chunk = data[start:start + packed] if has_sizes else data[start:]
        limit = min(size, max_bytes) if has_sizes else max_bytes
        content = chunk[:limit] if method == 0 else _inflate_as_far_as_possible(chunk, limit)
        intact = has_sizes and len(content) == size and zlib.crc32(content) == crc
        # Bei Schaden sind die Größenangaben fragwürdig, also gleich hinter dem Kopf weitersuchen.
        resume_at = start + packed if intact else pos + 30
        if not content and size:
            results.append(Recovered(name, out / "empty", False, size))
            continue
        target = out / f"{len(results):06d}.bin"
        target.write_bytes(content)
        results.append(Recovered(name, target, intact, size if has_sizes else None, clean_stop=True))
    return results


def _attempt(fmt: str, path: Path, job: Path, index: int, listing, config: Config):
    """Führt alle Werkzeuge aus und liefert ihre Ergebnisse, das Python-Verfahren zuletzt."""
    chain = list(TOOLCHAINS.get(fmt, DEFAULT_CHAIN))
    if fmt == "rar":
        chain = [(tool, unrar_keep_broken if tool == "unrar" else build) for tool, build in chain]
    for tool, build in chain:
        out = job / f"out{index}-{tool}"
        out.mkdir()
        code, text = run_tool(
            build(path, out), job, out, config.tool_timeout_seconds, config.max_archive_bytes
        )
        if code == 124:
            shutil.rmtree(out, ignore_errors=True)
            continue
        failed = _failed_names(text)
        found = []
        for file, rel in _walk_files(out):
            key = _key(rel)
            expected = listing.get(key, (None, None))[1]
            size = file.stat().st_size
            # Nach einem Fehlerende zählt nur, wer Prüfsummen je Datei meldet. Die Länge allein
            # beweist nichts: Dekoder füllen eine Datei auch mit falschen Daten bis zur Sollgröße.
            verified = code == 0 or (tool in _REPORTS_PER_FILE and expected is not None and size == expected)
            found.append(Recovered(rel, file, key not in failed and verified, expected))
        yield tool, found
    if fmt == "zip":
        out = job / f"out{index}-python"
        out.mkdir()
        yield "kurator-zip", salvage_zip(path, out, config.max_archive_bytes)


def _choose(candidates: list[tuple[str, Recovered]], expected: int | None):
    """Unversehrt schlägt alles, dann sauberes Ende, sonst zählt die größte Menge.

    Fremde Werkzeuge hängen beim Abbruch teils Datenmüll an, mehr Bytes sind also nicht immer besser.
    """
    for tool, item in candidates:
        if item.intact:
            return tool, item
    usable = [(tool, item) for tool, item in candidates if item.file.exists() and item.file.stat().st_size > 0]
    if not usable:
        return None, None
    usable = [pair for pair in usable if pair[1].clean_stop] or usable

    def useful(pair):
        size = pair[1].file.stat().st_size
        return min(size, expected) if expected is not None else size

    return max(usable, key=useful)


def _drop_if_orphan(conn: sqlite3.Connection, workspace: Path, digest: str) -> None:
    for table, column in (("archive_member", "hash"), ("occurrence", "hash"), ("archive", "hash")):
        if conn.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (digest,)).fetchone():
            return
    conn.execute("DELETE FROM blob WHERE hash=?", (digest,))
    blob_path(workspace, digest).unlink(missing_ok=True)


def salvage_archive(conn: sqlite3.Connection, workspace: Path, config: Config, digest: str, scratch: Path) -> int:
    row = conn.execute(
        "SELECT a.format, b.container_format, b.depth FROM archive a JOIN blob b ON b.hash=a.hash WHERE a.hash=?",
        (digest,),
    ).fetchone()
    fmt = row["format"]
    offset = int(row["container_format"].rsplit(":", 1)[1])
    job = Path(tempfile.mkdtemp(dir=scratch))
    try:
        source = blob_path(workspace, digest)
        inputs = job / f"input.{EXTENSIONS.get(fmt, fmt)}"
        if offset:
            carve(source, offset, inputs)
        else:
            os.symlink(source, inputs)
        listing = _listing(inputs, job)

        candidates: dict[str, list[tuple[str, Recovered]]] = {}
        for tool, found in _attempt(fmt, inputs, job, 0, listing, config):
            for item in found:
                candidates.setdefault(_key(item.path), []).append((tool, item))

        existing = {
            _key(r["path"]): r
            for r in conn.execute("SELECT path, hash, mtime FROM archive_member WHERE container=?", (digest,))
        }
        conn.execute("DELETE FROM damaged_member WHERE container=?", (digest,))
        damaged = 0
        tools = set()
        for key in sorted(set(candidates) | set(listing) | set(existing)):
            known = listing.get(key)
            found = candidates.get(key, [])
            expected = known[1] if known else next((i.expected_size for _, i in found if i.expected_size is not None), None)
            tool, item = _choose(found, expected)
            old = existing.get(key)
            if item is None and old is not None and not found and not known:
                continue  # keine neue Erkenntnis zu dieser Datei
            display = old["path"] if old else (known[0] if known else item.path if item else key)
            recovered = 0
            if item is not None:
                if expected is not None and item.file.stat().st_size > expected:
                    os.truncate(item.file, expected)  # Werkzeuge schreiben bei Schäden teils zu viel
                recovered = item.file.stat().st_size
                new_hash = _ingest_file(conn, workspace, item.file, display.rsplit("/", 1)[-1], row["depth"] + 1)
                mtime = old["mtime"] if old else _iso(item.file.stat().st_mtime, as_utc=True)
                conn.execute(
                    "INSERT OR REPLACE INTO archive_member(container, path, hash, mtime) VALUES (?,?,?,?)",
                    (digest, display, new_hash, mtime),
                )
                tools.add(tool)
            else:
                conn.execute("DELETE FROM archive_member WHERE container=? AND path=?", (digest, display))
            if old is not None and (item is None or old["hash"] != new_hash):
                _drop_if_orphan(conn, workspace, old["hash"])
            if item is None or not item.intact:
                damage = "missing" if not recovered else "checksum" if recovered == expected else "fragment"
                conn.execute(
                    "INSERT OR REPLACE INTO damaged_member VALUES (?,?,?,?,?,?)",
                    (digest, display, damage, expected, recovered, tool),
                )
                damaged += 1
        members = conn.execute("SELECT COUNT(*) FROM archive_member WHERE container=?", (digest,)).fetchone()[0]
        status = "ok" if not damaged and members else "partial" if members else "failed"
        conn.execute(
            "UPDATE archive SET status=?, member_count=?, tool=?, message=? WHERE hash=?",
            (status, members, ",".join(sorted(tools)) or None, f"{damaged} Dateien beschädigt", digest),
        )
        conn.execute(
            "INSERT OR REPLACE INTO salvage_run VALUES (?,?)", (digest, datetime.now().isoformat(timespec="seconds"))
        )
        return damaged
    finally:
        shutil.rmtree(job, ignore_errors=True)


def salvage_all(conn: sqlite3.Connection, workspace: Path, config: Config, log=print) -> int:
    open_archives = conn.execute(
        """SELECT a.hash FROM archive a LEFT JOIN salvage_run s ON s.container=a.hash
           WHERE a.status IN ('partial','failed') AND s.container IS NULL"""
    ).fetchall()
    if not open_archives:
        return 0
    scratch = workspace / "scratch-salvage"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        for row in open_archives:
            damaged = salvage_archive(conn, workspace, config, row["hash"], scratch)
            conn.commit()
            log(f"  {row['hash'][:12]}: {damaged} Dateien bleiben beschädigt")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return len(open_archives)


def process_all(conn: sqlite3.Connection, workspace: Path, config: Config, log=print) -> dict[str, int]:
    """Entpackt und rettet, bis nichts mehr offen ist. Gerettete Dateien können selbst Archive sein."""
    totals: dict[str, int] = {}
    while True:
        for status, count in unpack_all(conn, workspace, config, log).items():
            totals[status] = totals.get(status, 0) + count
        if not salvage_all(conn, workspace, config, log):
            return totals
