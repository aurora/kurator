"""Restore an application folder with the original bytes (ADR-0019).

A snapshot is one place where a program was found, with what its compiler would use there: the units, includes
and objects, followed from one place, plus the other files in the program's folder. The files are the bytes of
the blob store, checked against their hash. Nothing is converted, guessed or made up.
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .buildability import UNIT_COMPILED, UNIT_SOURCES, locate
from .config import Config
from .pascal import directives
from .paths import SEPARATOR
from .scan import blob_path
from .textcodec import decode, encoding_of

MIN_HASH = 6
MAX_PART = 100
ELSEWHERE = "_elsewhere"
MANIFEST = "MANIFEST.TXT"
PROGRAM_KINDS = ("program", "library")


@dataclass
class Place:
    hash: str
    source: str
    path: str
    name: str
    mtime: str | None
    date: float | None  # a trusted date as a timestamp, if there is one
    raw: str = ""  # the path as stored, in hex, when a name in it is stored as bytes (ADR-0023)


@dataclass
class Entry:
    rel: str
    hash: str
    how: str
    mtime: str | None = None


@dataclass
class Snapshot:
    place: Place
    entries: list[Entry] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    standard: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.gaps


@dataclass
class _Loc:
    hash: str
    source: str
    path: str
    name: str
    mtime: str | None
    date_ok: bool
    container: str | None
    folder: str


def _timestamp(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


def find_places(conn: sqlite3.Connection, term: str) -> list[Place]:
    """The places where a program with this file name, declared name or hash was found. Raises ValueError if
    there is none. Units are not programs."""
    term = term.strip()
    prefix = term.lower() if len(term) >= MIN_HASH and re.fullmatch(r"[0-9a-fA-F]+", term) else "-"
    rows = conn.execute(
        """SELECT l.hash, l.source, l.logical_path, l.name, l.mtime, l.date_ok, l.name_raw FROM location l
           JOIN pascal_module p ON p.hash=l.hash
           WHERE (p.decl_kind IN ('program','library') OR (p.decl_kind IS NULL AND p.uses<>'[]'))
             AND (UPPER(l.name)=? OR p.decl_name=? OR l.hash LIKE ?)
           ORDER BY l.logical_path, l.source""",
        (term.upper(), term.upper(), prefix + "%"),
    ).fetchall()
    if not rows:
        raise ValueError(f"No program is called {term}.")
    family = {r["hash"]: r for r in conn.execute("SELECT hash, best_date, date_ok FROM family_member")}
    places = []
    for row in rows:
        date = None
        if row["date_ok"] and row["mtime"]:
            date = _timestamp(row["mtime"])
        elif row["hash"] in family and family[row["hash"]]["date_ok"] and family[row["hash"]]["best_date"]:
            date = _timestamp(family[row["hash"]]["best_date"])
        places.append(Place(row["hash"], row["source"], row["logical_path"], row["name"], row["mtime"], date, (row["name_raw"] or b"").hex()))
    return places


def safe_rel(rel: str) -> str:
    """A relative path that cannot leave the target. Names come from archives and are untrusted."""
    parts = []
    for part in (p for p in re.split(r"[\\/]+", rel) if p):
        part = re.sub(r"[\x00-\x1f\x7f:*?\"<>|]", "_", part)
        parts.append("_" if part in (".", "..") else part[:MAX_PART])
    return "/".join(parts) or "unnamed"


def _rel(container: str | None, loc: _Loc) -> str:
    if container is None:
        return safe_rel(loc.name)
    return safe_rel(loc.path[len(container) + len(SEPARATOR):].replace(SEPARATOR, "/"))


class CatalogIndex:
    """What a snapshot looks up in the catalog: the places by name and folder, and a few facts per content.
    Reading it takes far longer than planning a snapshot, so whoever plans many builds it once. It does not
    follow later changes of the catalog."""

    def __init__(self, conn: sqlite3.Connection):
        self.by_name: dict[str, list[_Loc]] = {}
        self.by_folder: dict[tuple, list[_Loc]] = {}
        for r in conn.execute("SELECT hash, source, logical_path, name, mtime, date_ok FROM location ORDER BY logical_path"):
            source, container, folder, _ = locate(r["source"], r["logical_path"])
            loc = _Loc(r["hash"], source, r["logical_path"], r["name"], r["mtime"], bool(r["date_ok"]), container, folder)
            self.by_name.setdefault(loc.name.upper(), []).append(loc)
            self.by_folder.setdefault((source, container, folder), []).append(loc)
        self.kinds = {r["hash"]: r["kind"] for r in conn.execute("SELECT hash, kind FROM blob")}
        self.empty = {r["hash"] for r in conn.execute("SELECT hash FROM blob WHERE size=0")}
        self.uses = {r["hash"]: json.loads(r["uses"]) for r in conn.execute("SELECT hash, uses FROM pascal_module")}
        self.family = {
            r["hash"]: r["best_date"] for r in conn.execute("SELECT hash, best_date FROM family_member WHERE date_ok=1")
        }


class _Planner:
    def __init__(
        self, conn: sqlite3.Connection, config: Config, workspace: Path, place: Place, choose: dict[str, str],
        index: CatalogIndex,
    ):
        self.conn, self.workspace, self.place, self.config = conn, workspace, place, config
        self.choose = {key.upper(): value.lower() for key, value in choose.items()}
        self.by_name, self.by_folder = index.by_name, index.by_folder
        self.kinds, self.empty, self.uses, self.family = index.kinds, index.empty, index.uses, index.family
        self.scope = locate(place.source, place.path)[:3]
        self.snapshot = Snapshot(place)
        self.used: dict[str, str] = {}

    # ---- looking things up the way the compiler does ----

    def _local(self, names: tuple[str, ...]) -> tuple[str, list[_Loc]] | None:
        source, container, folder = self.scope
        near = [l for n in names for l in self.by_name.get(n, ())
                if (l.source, l.container, l.folder) == self.scope and l.hash not in self.empty]
        if near:
            return "beside the program", near
        if container is not None:
            archive = [
                l for n in names for l in self.by_name.get(n, ())
                if l.source == source and l.container is not None and l.hash not in self.empty
                and (l.container == container or l.container.startswith(container + SEPARATOR))
            ]
            if archive:
                return "in the archive", archive
        return None

    def _date_of(self, digest: str, locs: list[_Loc]) -> float | None:
        if digest in self.family:
            return _timestamp(self.family[digest])
        trusted = [_timestamp(l.mtime) for l in locs if l.date_ok and l.mtime]
        return max(trusted) if trusted else None

    def _version(self, filename: str, key: str, candidates: list[_Loc]) -> tuple[_Loc, str] | str:
        """The chosen place and how, or a sentence that says why it is ambiguous."""
        by_hash: dict[str, list[_Loc]] = {}
        for loc in candidates:
            by_hash.setdefault(loc.hash, []).append(loc)
        wanted = self.choose.get(key) or self.choose.get(filename)
        if wanted:
            hit = [h for h in by_hash if h.startswith(wanted)]
            if len(hit) != 1:
                raise ValueError(f"No single version of {filename} starts with {wanted}.")
            return by_hash[hit[0]][0], "elsewhere, chosen by you"
        if len(by_hash) == 1:
            return candidates[0], "elsewhere, only version"
        if self.place.date is None:
            reason = "the program has no date"
        else:
            dated = {h: self._date_of(h, locs) for h, locs in by_hash.items()}
            before = {h: d for h, d in dated.items() if d is not None and d <= self.place.date}
            if not any(d is not None for d in dated.values()):
                reason = "no version has a date"
            elif not before:
                reason = "none is dated before the program"
            else:
                best = max(before.values())
                tied = [h for h, d in before.items() if d == best]
                if len(tied) == 1:
                    return by_hash[tied[0]][0], "elsewhere, latest dated before the program"
                reason = "several share the best date"
        return (
            f"ambiguous: {filename} has {len(by_hash)} versions and {reason}. "
            f"Choose one with --choose {key}=<start of the hash>"
        )

    def _find(self, key: str, names: tuple[str, ...]) -> tuple[_Loc, str] | str | None:
        """(place, how) for a file, a sentence for an ambiguous one, or None if it is nowhere."""
        local = self._local(names)
        if local:
            how, locs = local
            if len({l.hash for l in locs}) > 1:
                return f"ambiguous: {names[0]} exists in several places of the archive with different content"
            return locs[0], how
        everywhere = [l for n in names for l in self.by_name.get(n, ())]
        away = [l for l in everywhere if l.hash not in self.empty]
        if not away:
            return f"empty: {names[0]} exists only as an empty file" if everywhere else None
        return self._version(names[0], key, away)

    # ---- the closure ----

    def _add(self, loc: _Loc, how: str) -> bool:
        rel = ELSEWHERE + "/" + safe_rel(loc.name) if how.startswith("elsewhere") else _rel(self.scope[1], loc)
        if self.kinds.get(loc.hash) == "damaged":
            self.snapshot.gaps.append(f"damaged: {rel}")
            return False
        taken = self.used.get(rel.lower())
        if taken == loc.hash:
            return True
        if taken:
            self.snapshot.gaps.append(f"name collision: {rel}")
            return False
        self.used[rel.lower()] = loc.hash
        self.snapshot.entries.append(Entry(rel, loc.hash, how, loc.mtime if loc.date_ok else None))
        return True

    def _read(self, digest: str) -> str:
        path = blob_path(self.workspace, digest)
        return decode(path.read_bytes(), encoding_of(self.conn, digest)) if path.is_file() else ""

    def plan(self, companions: bool) -> Snapshot:
        place, snapshot = self.place, self.snapshot
        self._add(_Loc(place.hash, place.source, place.path, place.name, place.mtime, place.date is not None,
                       self.scope[1], self.scope[2]), "program")
        includes, objects = directives(self._read(place.hash))
        pending = [("unit", u.upper()) for u in self.uses.get(place.hash, [])]
        pending += [("include", n) for n in includes] + [("object", n) for n in objects]
        seen: set[tuple[str, str]] = set()
        standard: set[str] = set()
        while pending:
            kind, name = pending.pop(0)
            base = name.replace("\\", "/").rsplit("/", 1)[-1]
            if (kind, base.upper()) in seen:
                continue
            seen.add((kind, base.upper()))
            if kind == "unit":
                self._unit(name, standard, pending)
            else:
                filename = base.upper() if "." in base else base.upper() + (".PAS" if kind == "include" else ".OBJ")
                found = self._find(filename, (filename,))
                if found is None:
                    snapshot.gaps.append(f"missing {kind}: {base}")
                elif isinstance(found, str):
                    snapshot.gaps.append(found)
                elif self._add(*found) and kind == "include":
                    more_inc, more_obj = directives(self._read(found[0].hash))
                    pending += [("include", n) for n in more_inc] + [("object", n) for n in more_obj]
        if companions:
            for loc in self.by_folder.get(self.scope, ()):
                self._add(loc, "companion")
        snapshot.standard = sorted(standard)
        self._finish()
        return snapshot

    def _unit(self, name: str, standard: set[str], pending: list) -> None:
        """Beside the program or in its archive first, a compiled unit next, then the standard units, and only
        then away from the program (the same order as the report `kurator apps`)."""
        snapshot = self.snapshot
        sources = tuple(name + ext for ext in UNIT_SOURCES)
        compiled = tuple(name + ext for ext in UNIT_COMPILED)
        for names in (sources, compiled):
            if self._local(names):
                found = self._find(name, names)
                break
        else:
            if name in self.config.standard_units:
                standard.add(name)
                return
            found = self._find(name, sources) or self._find(name, compiled)
        if found is None:
            snapshot.gaps.append(f"missing unit: {name}")
            return
        if isinstance(found, str):
            snapshot.gaps.append(found)
            return
        loc, how = found
        is_compiled = loc.name.upper().endswith(UNIT_COMPILED)
        if is_compiled:
            how = "compiled only" if how in ("beside the program", "in the archive") else how
            snapshot.notes.append(f"compiled unit {name}: its own dependencies cannot be followed")
        if self._add(loc, how) and not is_compiled and loc.hash in self.uses:
            pending += [("unit", u.upper()) for u in self.uses[loc.hash]]
            inc, obj = directives(self._read(loc.hash))
            pending += [("include", n) for n in inc] + [("object", n) for n in obj]

    def _finish(self) -> None:
        snapshot = self.snapshot
        if any(e.rel.startswith(ELSEWHERE + "/") for e in snapshot.entries):
            snapshot.notes.append(f"Files found away from the program are in {ELSEWHERE}/. Add it to the unit directories.")
        heads = set()
        for entry in snapshot.entries:
            if entry.rel.upper().endswith(UNIT_COMPILED) and blob_path(self.workspace, entry.hash).is_file():
                heads.add(blob_path(self.workspace, entry.hash).read_bytes()[:4].decode("latin-1"))
        if len(heads) > 1:
            snapshot.gaps.append("mixed compiler versions: " + ", ".join(sorted(heads)))


def plan_snapshot(
    conn: sqlite3.Connection, config: Config, workspace: Path, place: Place, companions: bool = True,
    choose: dict[str, str] | None = None, index: CatalogIndex | None = None,
) -> Snapshot:
    """What a restore would write. Nothing is written. Raises ValueError for a choice that fits no version.
    Pass the `index` of this catalog when planning many snapshots."""
    return _Planner(conn, config, workspace, place, choose or {}, index or CatalogIndex(conn)).plan(companions)


def manifest_text(snapshot: Snapshot) -> str:
    place = snapshot.place
    date = datetime.fromtimestamp(place.date, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if place.date else "unknown"
    status = "complete" if snapshot.complete else f"INCOMPLETE ({len(snapshot.gaps)} gaps)"
    lines = [f"Kurator restore of {place.name}", f"Found at: {place.path}"]
    if place.raw:
        lines.append(f"Found at, as stored (hex): {place.raw}")
    lines += [f"Date of the program: {date}", f"Status: {status}", ""]
    if snapshot.gaps:
        lines += ["Gaps:"] + [f"  - {gap}" for gap in snapshot.gaps] + [""]
    lines += [f"Files ({len(snapshot.entries)}):"]
    lines += [f"  {e.hash}  {e.rel}  {e.how}" for e in snapshot.entries]
    if snapshot.standard:
        lines += ["", "Standard units, not written: " + ", ".join(snapshot.standard)]
    if snapshot.notes:
        lines += ["", "Notes:"] + [f"  - {note}" for note in dict.fromkeys(snapshot.notes)]
    return "\n".join(lines) + "\n"


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_snapshot(snapshot: Snapshot, workspace: Path, target: Path) -> None:
    """Writes the files and the manifest. The target must not exist or must be empty. A file whose bytes do not
    match their hash is not written, and the manifest says so."""
    target = Path(target)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"{target} exists and is not empty. A restore never changes an existing folder.")
    good = []
    for entry in snapshot.entries:
        source = blob_path(workspace, entry.hash)
        if source.is_file() and checksum(source) == entry.hash:
            good.append(entry)
        else:
            snapshot.gaps.append(f"damaged: {entry.rel}")
    snapshot.entries = good
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    for entry in good:
        destination = target / entry.rel
        if not destination.resolve().is_relative_to(root):
            raise ValueError(f"{entry.rel} would leave the target folder.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(blob_path(workspace, entry.hash), destination)
        destination.chmod(0o644)
        if entry.mtime:
            stamp = _timestamp(entry.mtime)
            os.utime(destination, (stamp, stamp))
    name = MANIFEST if not any(e.rel.upper() == MANIFEST for e in good) else "KURATOR-" + MANIFEST
    (target / name).write_text(manifest_text(snapshot), encoding="utf-8")
