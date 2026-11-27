"""How much of the catalog already has what a curated archive needs: a kind, an origin, and a place to belong.

A report only. It counts contents by kind and authorship, how many of the unknown ones lie in the scope of a
credit document (ADR-0017), where the rest lies, and which names would collide in one folder.
"""

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .config import Config
from .paths import SEPARATOR
from .packages import credit_reach, is_credit_name

DOCUMENTS = "credit documents"
GROUPS = {
    "source": "source", "compiled": "compiled", "executable": "executable", "document": "text and documents",
    "text": "text and documents", "image": "images", "music": "music", "font": "fonts", "config": "config",
    "archive": "archives", "backup": "backups",
}
STATUSES = ("own", "group", "likely own", "third-party", "mixed", "unknown")
_STATUS = {"own": "own", "group": "group", "likely_own": "likely own", "third_party": "third-party", "mixed": "mixed"}


def group_of(kind: str | None) -> str:
    return GROUPS.get(kind, "unknown")


def status_of(authorship: str | None) -> str:
    return _STATUS.get(authorship, "unknown")


@dataclass
class Coverage:
    contents: int = 0
    places: int = 0
    repeated: int = 0  # contents that lie in more than one place
    damaged: int = 0
    sensitive: int = 0
    grid: Counter = field(default_factory=Counter)  # (group, status) -> contents
    reachable: Counter = field(default_factory=Counter)  # group -> unknown contents inside a credit document's scope
    alone: Counter = field(default_factory=Counter)  # group -> unknown contents with no such document
    where: list = field(default_factory=list)  # (label, count, Counter of groups), biggest first
    collisions: dict = field(default_factory=dict)  # group -> [(file name, contents)], most first


def _label(path: str) -> str:
    """The archive or the folder a place lies in."""
    return path.rsplit(SEPARATOR, 1)[0] if SEPARATOR in path else path.rsplit("/", 1)[0] + "/"


def analyse(conn: sqlite3.Connection, config: Config) -> Coverage:
    result = Coverage()
    blobs = {r["hash"]: r for r in conn.execute("SELECT hash, kind, authorship FROM blob")}
    paths, names = defaultdict(list), defaultdict(set)
    sensitive_paths = defaultdict(list)  # the path in use and the path under the default decoding of names
    for row in conn.execute("SELECT hash, logical_path, default_path, name FROM location ORDER BY logical_path"):
        paths[row["hash"]].append(row["logical_path"])
        sensitive_paths[row["hash"]] += [row["logical_path"], row["default_path"]]
        names[row["hash"]].add(row["name"].upper())
        result.places += 1
    documents = {h for h, found in names.items() if any(is_credit_name(n, config.credit_files) for n in found)}
    reach = credit_reach(conn, config)
    by_place, by_name = defaultdict(Counter), defaultdict(lambda: defaultdict(set))
    for digest, blob in blobs.items():
        if blob["kind"] == "damaged":
            result.damaged += 1
            continue
        result.contents += 1
        result.repeated += len(paths.get(digest, ())) > 1
        result.sensitive += config.is_sensitive(*sensitive_paths.get(digest, ()))
        group = DOCUMENTS if digest in documents else group_of(blob["kind"])
        status = status_of(blob["authorship"])
        result.grid[(group, status)] += 1
        if group == DOCUMENTS:
            continue
        for name in names.get(digest, ()):
            by_name[group][name].add(digest)
        if status == "unknown":
            if digest in reach:
                result.reachable[group] += 1
            else:
                result.alone[group] += 1
                if paths.get(digest):
                    by_place[_label(paths[digest][0])][group] += 1
    result.where = sorted(
        ((label, sum(groups.values()), groups) for label, groups in by_place.items()), key=lambda r: (-r[1], r[0])
    )
    for group, found in by_name.items():
        shared = sorted(((n, len(h)) for n, h in found.items() if len(h) > 1), key=lambda r: (-r[1], r[0]))
        if shared:
            result.collisions[group] = shared
    return result


def format_report(coverage: Coverage, top: int) -> str:
    c = coverage
    lines = [
        f"Catalog: {c.contents} contents at {c.places} places ({c.repeated} contents lie in more than one place). "
        f"Damaged: {c.damaged}. Under a sensitive path: {c.sensitive}.",
        "",
        "Authorship by kind (contents):",
        f"  {'':<20}" + "".join(f"{s:>12}" for s in STATUSES) + f"{'total':>9}",
    ]
    groups = sorted({g for g, _ in c.grid}, key=lambda g: (-sum(v for (x, _), v in c.grid.items() if x == g), g))
    for group in groups:
        row = [c.grid[(group, s)] for s in STATUSES]
        lines.append(f"  {group:<20}" + "".join(f"{n:>12}" for n in row) + f"{sum(row):>9}")
    reachable, alone = sum(c.reachable.values()), sum(c.alone.values())
    lines += [
        "",
        f"Unknown authorship, apart from credit documents: {reachable + alone} contents.",
        f"  {reachable} could be settled through a credit document (FILE_ID.DIZ, NFO, README) in their archive or folder.",
        f"  {alone} have no such document near them.",
    ]
    for group in sorted(set(c.reachable) | set(c.alone), key=lambda g: -(c.reachable[g] + c.alone[g])):
        lines.append(f"    {group:<20}{c.reachable[group]:>6} reachable{c.alone[group]:>7} alone")
    if c.where:
        lines += ["", f"Where the {alone} are (an archive or a folder, most first):"]
        for label, count, groups in c.where[:top]:
            mix = ", ".join(f"{n} {g}" for g, n in groups.most_common(3))
            lines.append(f"  {count:>5}  {label}  ({mix})")
        if len(c.where) > top:
            lines.append(f"  ... {len(c.where) - top} more places")
    if c.collisions:
        lines += ["", "File names carried by different contents (one folder per kind would need a rule):"]
        for group, shared in sorted(c.collisions.items(), key=lambda kv: -len(kv[1])):
            name, count = shared[0]
            lines.append(f"  {group:<20}{len(shared):>6} names, most often {name} ({count} contents)")
    return "\n".join(lines)
