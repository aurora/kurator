"""How far the applications in the catalog could be put together again, measured and not changed.

For every place a program was found, each unit it uses, each `{$I}` include and each `{$L}` object is looked
up the way the compiler would look: first beside the program, then in the same archive, and only then in
the compiler's own library. A unit is found by its file name, not by the name it declares.
"""

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .filetypes import extension_of
from .pascal import directives
from .scan import blob_path

UNIT_SOURCES = (".PAS",)
UNIT_COMPILED = (".TPU", ".TPP", ".TPW")
TIERS = ("folder", "archive", "compiled", "standard", "elsewhere", "other", "missing")
MAX_HEADER = 4


@dataclass
class Analysis:
    with_header: int = 0
    without_header: int = 0
    instances: int = 0
    self_contained: int = 0
    units: Counter = field(default_factory=Counter)  # tier -> references
    includes: Counter = field(default_factory=Counter)
    objects: Counter = field(default_factory=Counter)
    shadowed: Counter = field(default_factory=Counter)  # standard unit name -> references that a local file overrides
    elsewhere: Counter = field(default_factory=Counter)  # unit name -> references found only outside the snapshot
    missing: Counter = field(default_factory=Counter)  # unit name -> references found nowhere
    missing_files: Counter = field(default_factory=Counter)  # include and object names that are not in the catalog
    blockers: Counter = field(default_factory=Counter)  # reason -> instances
    headers: Counter = field(default_factory=Counter)  # the first bytes of compiled units
    elsewhere_single: int = 0  # references found elsewhere where only one content has that name
    elsewhere_many: int = 0  # ... where several contents (versions) have it


def locate(source: str, path: str) -> tuple[str, str | None, str, list[str]]:
    """(source, archive or None, folder inside it, the archive and the archives that hold it)."""
    if "!" not in path:
        return source, None, path.rsplit("/", 1)[0] if "/" in path else "", []
    container, inner = path.rsplit("!", 1)
    ancestors = [path[:i] for i, char in enumerate(path) if char == "!"]
    return source, container, inner.rsplit("/", 1)[0] if "/" in inner else "", ancestors


class _Index:
    """The names of files by folder and by archive, so a lookup costs one dictionary access."""

    def __init__(self, conn: sqlite3.Connection):
        self.folder: dict[tuple, set[str]] = defaultdict(set)
        self.container: dict[tuple, set[str]] = defaultdict(set)
        self.anywhere: set[str] = set()
        self.in_source: dict[str, set[str]] = defaultdict(set)
        self.contents: dict[str, set[str]] = defaultdict(set)  # file name -> the contents that carry it
        # An empty file is no unit and no include: the compiler gets nothing from it.
        for row in conn.execute(
            "SELECT l.hash, l.source, l.logical_path, l.name FROM location l JOIN blob b ON b.hash=l.hash WHERE b.size>0"
        ):
            name = row["name"].upper()
            source, container, folder, ancestors = locate(row["source"], row["logical_path"])
            self.folder[(source, container, folder)].add(name)
            for ancestor in ancestors:
                self.container[(source, ancestor)].add(name)
            self.anywhere.add(name)
            self.in_source[source].add(name)
            self.contents[name].add(row["hash"])

    def find(self, names: tuple[str, ...], source: str, container: str | None, folder: str) -> str | None:
        if any(n in self.folder.get((source, container, folder), ()) for n in names):
            return "folder"
        if container is not None and any(n in self.container.get((source, container), ()) for n in names):
            return "archive"
        return None


def _farther(index: _Index, names: tuple[str, ...], source: str) -> str:
    """Not beside the program and not in its archive: in the same source (a tape, a drive), in another one, or nowhere."""
    if any(n in index.in_source.get(source, ()) for n in names):
        return "elsewhere"
    return "other" if any(n in index.anywhere for n in names) else "missing"


def _file_tier(index: _Index, name: str, default_extension: str, scope: tuple) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].upper()
    base = base if "." in base else base + default_extension
    return index.find((base,), *scope) or _farther(index, (base,), scope[0])


def _unit_tier(index: _Index, name: str, standard: set[str], scope: tuple) -> str:
    sources = tuple(name + ext for ext in UNIT_SOURCES)
    compiled = tuple(name + ext for ext in UNIT_COMPILED)
    local = index.find(sources, *scope)
    if local:
        return local
    if index.find(compiled, *scope):
        return "compiled"
    if name in standard:
        return "standard"
    return _farther(index, (*sources, *compiled), scope[0])


def _text_of(workspace: Path, digest: str) -> str:
    path = blob_path(workspace, digest)
    return path.read_bytes().decode("cp437") if path.is_file() else ""


def _headers(conn: sqlite3.Connection, workspace: Path) -> Counter:
    """One count per content, however many places it lies in."""
    hashes = {
        row["hash"] for row in conn.execute("SELECT hash, name FROM location")
        if "." + extension_of(row["name"]) in UNIT_COMPILED
    }
    found = Counter()
    for digest in sorted(hashes):
        if blob_path(workspace, digest).is_file():
            found[blob_path(workspace, digest).read_bytes()[:MAX_HEADER].decode("latin-1")] += 1
    return found


def analyse(conn: sqlite3.Connection, config: Config, workspace: Path) -> Analysis:
    result, index, standard = Analysis(), _Index(conn), set(config.standard_units)
    texts: dict[str, tuple[list[str], list[str]]] = {}
    programs = conn.execute(
        """SELECT l.hash, l.source, l.logical_path, p.decl_kind, p.uses FROM location l
           JOIN pascal_module p ON p.hash=l.hash
           WHERE p.decl_kind='program' OR (p.decl_kind IS NULL AND p.uses<>'[]')
           ORDER BY l.hash, l.logical_path"""
    ).fetchall()
    for program in programs:
        result.instances += 1
        result.with_header += program["decl_kind"] == "program"
        result.without_header += program["decl_kind"] is None
        source, container, folder, _ = locate(program["source"], program["logical_path"])
        scope = (source, container, folder)
        gaps = set()
        for unit in (name.upper() for name in json.loads(program["uses"])):
            tier = _unit_tier(index, unit, standard, scope)
            result.units[tier] += 1
            if tier in ("folder", "archive", "compiled") and unit in standard:
                result.shadowed[unit] += 1
            if tier in ("elsewhere", "other"):
                result.elsewhere[unit] += 1
                carriers = set().union(*(index.contents.get(unit + ext, set()) for ext in (*UNIT_SOURCES, *UNIT_COMPILED)))
                result.elsewhere_single += len(carriers) == 1
                result.elsewhere_many += len(carriers) > 1
                gaps.add("units only elsewhere")
            elif tier == "missing":
                result.missing[unit] += 1
                gaps.add("missing units")
        if program["hash"] not in texts:
            texts[program["hash"]] = directives(_text_of(workspace, program["hash"]))
        includes, objects = texts[program["hash"]]
        for kind, names, extension, counter in (
            ("includes", includes, ".PAS", result.includes), ("objects", objects, ".OBJ", result.objects),
        ):
            for name in names:
                tier = _file_tier(index, name, extension, scope)
                counter[tier] += 1
                if tier in ("elsewhere", "other"):
                    gaps.add(f"{kind} only elsewhere")
                elif tier == "missing":
                    result.missing_files[name.replace("\\", "/").rsplit("/", 1)[-1]] += 1
                    gaps.add(f"missing {kind}")
        result.blockers.update(gaps)
        result.self_contained += not gaps
    result.headers = _headers(conn, workspace)
    return result


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def format_report(analysis: Analysis, top: int) -> str:
    lines = [
        f"Programs: {analysis.with_header} with a header, {analysis.without_header} without (a USES clause but no "
        f"PROGRAM line). Found in {analysis.instances} places.",
        "",
    ]
    total = sum(analysis.units.values())
    labels = {
        "folder": "beside the program", "archive": "elsewhere in the same archive", "compiled": "compiled unit only",
        "standard": "standard unit", "elsewhere": "elsewhere in the same source", "other": "only in another source",
        "missing": "nowhere",
    }
    lines.append(f"Units used: {total} references")
    lines += [f"  {labels[t]:<32}{analysis.units[t]:>7}  {_percent(analysis.units[t], total)}" for t in TIERS]
    found_away = analysis.elsewhere_single + analysis.elsewhere_many
    if found_away:
        lines.append(
            f"  Of the {found_away} references found away from the program, {analysis.elsewhere_single} have one possible "
            f"content and {analysis.elsewhere_many} have several (versions) to choose from."
        )
    if analysis.shadowed:
        lines.append(
            "  A file of the archive overrides a standard unit: "
            + ", ".join(f"{name} {count}" for name, count in analysis.shadowed.most_common(top))
        )
    for title, counter in (("Includes ({$I})", analysis.includes), ("Objects ({$L})", analysis.objects)):
        if counter:
            lines.append(f"{title}: " + ", ".join(f"{t} {counter[t]}" for t in ("folder", "archive", "elsewhere", "other", "missing") if counter[t]))
    lines += [
        "",
        f"Self-contained places (every unit, include and object beside the program, in the archive, or standard): "
        f"{analysis.self_contained} of {analysis.instances} ({_percent(analysis.self_contained, analysis.instances)})",
    ]
    lines += [f"  not self-contained, {reason}: {count}" for reason, count in analysis.blockers.most_common()]
    for title, counter in (
        ("Units found only elsewhere in the catalog", analysis.elsewhere), ("Units found nowhere", analysis.missing),
        ("Includes and objects found nowhere", analysis.missing_files),
    ):
        if counter:
            lines += ["", f"{title} (most references first):"] + [f"  {name:<20}{count}" for name, count in counter.most_common(top)]
    if analysis.headers:
        lines += ["", "Compiled units by their first bytes (a compiler version leaves its mark):"]
        lines += [f"  {magic:<8}{count}" for magic, count in analysis.headers.most_common()]
    return "\n".join(lines)
