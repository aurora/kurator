"""Erkennt Archive anhand ihrer Signatur und entpackt sie mit externen Werkzeugen.

Archivinhalte sind nicht vertrauenswürdig: Sie werden nie ausgeführt, landen in einem
frischen Verzeichnis, und Laufzeit und Größe der Werkzeuge sind begrenzt.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

SFX_SEARCH_LIMIT = 8_000_000
LHA_RE = re.compile(rb"..-lh[0-7ds]-", re.S)
SFX_SIGNATURES = (
    ("rar", re.compile(rb"Rar!\x1a\x07")),
    ("zip", re.compile(rb"PK\x03\x04")),
    ("lha", LHA_RE),
    ("arj", re.compile(rb"\x60\xea.{2}[\x1e-\x30]", re.S)),
)


def sniff_format(path: Path, name: str) -> tuple[str, int] | None:
    """Liefert (Format, Offset) oder None. Offset > 0 bedeutet selbstentpackend."""
    with open(path, "rb") as f:
        head = f.read(64)
        if head[:2] == b"MZ":
            f.seek(0)
            data = f.read(SFX_SEARCH_LIMIT)
            for fmt, regex in SFX_SIGNATURES:
                match = regex.search(data, 64)
                if match:
                    return fmt, match.start()
            return None
    ext = name.rsplit(".", 1)[-1].upper() if "." in name else ""
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip", 0
    if head[:6] == b"Rar!\x1a\x07":
        return "rar", 0
    if head[:2] == b"\x60\xea":
        return "arj", 0
    if LHA_RE.match(head):
        return "lha", 0
    if head[:4] == b"ZOO ":
        return "zoo", 0
    if head[7:14] == b"**ACE**":
        return "ace", 0
    if head[:4] == b"MSCF":
        return "cab", 0
    if head[:2] == b"\x1f\x8b":
        return "gzip", 0
    if head[:3] == b"BZh":
        return "bzip2", 0
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z", 0
    if head[:4] == b"UC2\x1a":
        return "uc2", 0
    if head[:5] == b"HLSQZ":
        return "sqz", 0
    if head[:4] in (b"SZDD", b"KWAJ"):
        return "mscompress", 0
    if ext in ("ARC", "PAK") and head[:1] == b"\x1a" and 1 <= head[1] <= 11:
        return "arc", 0
    if ext == "HA" and head[:2] == b"HA":
        return "ha", 0
    with open(path, "rb") as f:
        f.seek(257)
        if f.read(5) == b"ustar":
            return "tar", 0
    return None


@dataclass
class ExtractResult:
    status: str
    tool: str | None
    message: str
    out_dir: Path | None


def _unar(path: Path, out: Path) -> list[str]:
    return ["unar", "-q", "-o", str(out), "-D", "-r", "-e", "IBM437", "-p", "", str(path)]


def _unrar(path: Path, out: Path) -> list[str]:
    return ["unrar", "x", "-y", "-p-", str(path), f"{out}/"]


def unrar_keep_broken(path: Path, out: Path) -> list[str]:
    return ["unrar", "x", "-kb", "-y", "-p-", str(path), f"{out}/"]


def _7z(path: Path, out: Path) -> list[str]:
    return ["7z", "x", "-y", "-aou", "-bd", "-p-", f"-o{out}", str(path)]


def _bsdtar(path: Path, out: Path) -> list[str]:
    return ["bsdtar", "-xf", str(path), "-C", str(out)]


def _lha(path: Path, out: Path) -> list[str]:
    return ["lha", f"xqfw={out}", str(path)]


def _arj(path: Path, out: Path) -> list[str]:
    return ["arj", "x", "-y", f"-ht{out}", str(path)]


TOOLCHAINS = {
    "zip": [("unar", _unar), ("7z", _7z)],
    # bsdtar fehlt hier bewusst: Es dekodiert RAR 1.5 falsch und liefert trotzdem die volle Länge.
    "rar": [("unar", _unar), ("unrar", _unrar)],
    "arj": [("unar", _unar), ("arj", _arj), ("7z", _7z)],
    "lha": [("unar", _unar), ("lha", _lha), ("7z", _7z)],
    "cab": [("unar", _unar), ("7z", _7z), ("bsdtar", _bsdtar)],
}
DEFAULT_CHAIN = [("unar", _unar), ("7z", _7z)]
EXTENSIONS = {"lha": "lzh", "gzip": "gz", "bzip2": "bz2"}


def _tree_size(root: Path) -> int:
    total = 0
    for base, _, files in os.walk(root):
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total


def run_tool(cmd: list[str], cwd: Path, out: Path, timeout: int, max_bytes: int) -> tuple[int, str]:
    env = {**os.environ, "TZ": "UTC", "LC_ALL": "C.UTF-8"}
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.Popen(
                cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True,
            )
        except FileNotFoundError:
            return 127, f"Werkzeug fehlt: {cmd[0]}"
        started = time.monotonic()
        last_check = started
        reason = ""
        while proc.poll() is None:
            time.sleep(0.02)
            now = time.monotonic()
            if now - started > timeout:
                reason = f"Zeitlimit {timeout}s überschritten"
            elif now - last_check > 1:
                last_check = now
                if _tree_size(out) > max_bytes:
                    reason = f"Größenlimit {max_bytes} Bytes überschritten"
            if reason:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                return 124, reason
        if _tree_size(out) > max_bytes:
            return 124, f"Größenlimit {max_bytes} Bytes überschritten"
        log.seek(max(0, log.seek(0, os.SEEK_END) - 20000))
        return proc.returncode, log.read().decode("utf-8", "replace")


def member_key(path: str) -> str:
    """Werkzeuge schreiben Sonderzeichen und ../ verschieden, verglichen wird daher ein Normalname."""
    upper = path.replace("\\", "/").upper()
    ascii_only = "".join(c for c in upper if c.isascii() and c.isprintable()).strip()
    return "/".join(part for part in ascii_only.split("/") if part not in ("", ".", "..", "__PARENT__"))


def zip_directory(path: Path) -> dict[str, tuple[str, int]]:
    """Dateien laut ZIP-Inhaltsverzeichnis; leer, wenn es nicht lesbar ist."""
    try:
        with zipfile.ZipFile(path) as archive:
            return {
                member_key(info.filename): (info.filename, info.file_size)
                for info in archive.infolist() if not info.is_dir()
            }
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError):
        return {}


def _zip_lacks_files(archive: Path, out: Path) -> bool:
    """Manche Werkzeuge überspringen kaputte Dateien und melden trotzdem Erfolg."""
    listed = zip_directory(archive)
    extracted = {
        member_key(os.path.relpath(os.path.join(base, name), out))
        for base, _, files in os.walk(out) for name in files
    }
    return bool(set(listed) - extracted)


def _has_files(root: Path) -> bool:
    return any(files for _, _, files in os.walk(root))


def _is_encrypted(path: Path, cwd: Path) -> bool:
    try:
        done = subprocess.run(
            ["lsar", "-j", str(path)], cwd=cwd, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=60, env={**os.environ, "TZ": "UTC"},
        )
        contents = json.loads(done.stdout).get("lsarContents", [])
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return any(entry.get("XADIsEncrypted") for entry in contents)


def carve(path: Path, offset: int, target: Path) -> None:
    with open(path, "rb") as src, open(target, "wb") as dst:
        src.seek(offset)
        shutil.copyfileobj(src, dst)


def extract(path: Path, fmt: str, offset: int, job: Path, timeout: int, max_bytes: int) -> ExtractResult:
    """Entpackt in job/out. Selbstentpackende Dateien werden zuvor auf den Archivteil gekürzt."""
    ext = EXTENSIONS.get(fmt, fmt)
    candidates = []
    plain = job / f"input.{ext}"
    if offset:
        carve(path, offset, plain)
        candidates.append(plain)
        whole = job / "whole.exe"
        os.symlink(path, whole)
        candidates.append(whole)
    else:
        os.symlink(path, plain)
        candidates.append(plain)

    out = job / "out"
    best: ExtractResult | None = None
    messages = []
    for candidate in candidates:
        for tool, build in TOOLCHAINS.get(fmt, DEFAULT_CHAIN):
            shutil.rmtree(out, ignore_errors=True)
            out.mkdir()
            code, text = run_tool(build(candidate, out), job, out, timeout, max_bytes)
            messages.append(f"{tool}: rc={code} {text.strip()[-300:]}")
            if code == 124:
                # Limit überschritten: Das Ergebnis wird verworfen, kein weiterer Versuch.
                shutil.rmtree(out, ignore_errors=True)
                return ExtractResult("failed", tool, text, None)
            if not _has_files(out):
                continue
            if code == 0 and fmt == "zip" and _zip_lacks_files(candidate, out):
                code, text = 1, "Das Inhaltsverzeichnis nennt Dateien, die nicht entpackt wurden"
            if code == 0:
                return ExtractResult("ok", tool, "", out)
            if best is None:
                # Teilergebnis sichern, damit ein späterer Versuch es nicht löscht.
                keep = job / "partial"
                shutil.rmtree(keep, ignore_errors=True)
                shutil.move(out, keep)
                best = ExtractResult("partial", tool, text.strip()[-500:], keep)
    if best is not None:
        return best
    if _is_encrypted(candidates[0], job):
        return ExtractResult("encrypted", None, "passwortgeschützt", None)
    return ExtractResult("not_archive" if offset else "failed", None, "\n".join(messages)[-1000:], None)
