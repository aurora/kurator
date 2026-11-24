"""The raw bytes of names inside archives (ADR-0023, ADR-0025).

An unpack tool writes a name to disk in its own way, and Kurator would lose the bytes the archive stored. `lsar`
lists the entries of an archive under two encodings. If a name is the same under both, the format gave Unicode.
If it differs, the name is stored as bytes, and the ISO-8859-1 listing is a lossless view of them. The index built
from this tells, for a file on disk, which raw bytes its name had.
"""

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

LISTING_TIMEOUT = 60


def decode_auto(raw: bytes) -> str:
    """The default reading of a name: valid UTF-8 as it is, anything else as cp437."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp437")


def has_high_bytes(raw: bytes) -> bool:
    return any(byte > 127 for byte in raw)


def _list(path: Path, cwd: Path, encoding: str) -> list[dict] | None:
    try:
        done = subprocess.run(
            ["lsar", "-j", "-nr", "-jss", "-e", encoding, str(path)], cwd=cwd, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=LISTING_TIMEOUT, env={**os.environ, "TZ": "UTC"},
        )
        return json.loads(done.stdout).get("lsarContents", [])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def listing_pairs(path: Path, cwd: Path) -> list[tuple[str, str]] | None:
    """(name under IBM437, name under ISO-8859-1) for each file entry, or None if the archive cannot be listed."""
    first, second = _list(path, cwd, "IBM437"), _list(path, cwd, "ISO-8859-1")
    if first is None or second is None or len(first) != len(second):
        return None
    pairs = []
    for left, right in zip(first, second):
        if left.get("XADIsDirectory") or not isinstance(left.get("XADFileName"), str) or not isinstance(right.get("XADFileName"), str):
            continue
        pairs.append((left["XADFileName"], right["XADFileName"]))
    return pairs


@dataclass
class NameIndex:
    """Raw bytes of the names that an archive stores as bytes, found by the name a tool wrote to disk."""

    stored: dict[bytes, bytes] = field(default_factory=dict)  # a disk name -> the raw name
    given: set[bytes] = field(default_factory=set)  # disk names of entries that the format gives as Unicode

    @classmethod
    def from_pairs(cls, pairs: list[tuple[str, str]]) -> "NameIndex":
        index = cls()
        for under_cp437, under_iso in pairs:
            if under_cp437 == under_iso:
                index.given.add(under_iso.encode("utf-8", "surrogateescape"))
                continue
            try:
                raw = under_iso.encode("latin-1")
            except UnicodeEncodeError:
                index.given.add(under_iso.encode("utf-8", "surrogateescape"))
                continue
            index.stored[raw] = raw  # a tool that writes the bytes unchanged
            index.stored[under_iso.encode("utf-8")] = raw  # unar, started with -e ISO-8859-1
        return index

    @classmethod
    def for_archive(cls, path: Path, cwd: Path) -> "NameIndex | None":
        pairs = listing_pairs(path, cwd)
        return None if pairs is None else cls.from_pairs(pairs)

    def raw_of(self, disk: bytes) -> bytes | None:
        """The raw bytes of a name, or None when the format gave Unicode or the name is plain ASCII."""
        if disk in self.stored:
            raw = self.stored[disk]
            return raw if has_high_bytes(raw) else None
        if disk in self.given:
            return None
        return fallback_raw(disk)


def fallback_raw(disk: bytes) -> bytes | None:
    """What is known without a listing: bytes that are not valid UTF-8 are raw, the rest is taken as Unicode."""
    try:
        disk.decode("utf-8")
        return None
    except UnicodeDecodeError:
        return disk


def raw_of(index: NameIndex | None, disk: bytes) -> bytes | None:
    return index.raw_of(disk) if index is not None else fallback_raw(disk)
