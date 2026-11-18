"""Proposals by package for the tidy archive (ADR-0020).

A package is the archive or the folder that holds a content. What a package mostly consists of, and who wrote
it, proposes one folder for it. The owner confirms the list, and then every confirmed content has a placement.
"""

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from .config import Config
from .packages import credit_reach
from .paths import split_place
from .publishers import effective_publishers
from .restore import safe_rel
from .tidylibraries import library_members
from .tidynames import names_of

CODE = ("source", "compiled", "executable", "config")
MEDIA = {"music": ("music",), "graphics": ("image", "font"), "documents": ("document", "text")}
CODE_SHARE, MEDIA_SHARE = 0.4, 0.5
OWN = ("own", "group", "likely_own")
UNKNOWN_PUBLISHER = "_unknown"


@dataclass
class Item:
    hash: str
    kind: str | None
    authorship: str | None
    rel: str  # the path inside the package
    path: str  # the first place of the content


@dataclass
class Package:
    source: str
    label: str  # the archive path, or the folder path with a trailing slash
    name: str
    items: list[Item] = field(default_factory=list)
    key: str | None = None  # which template: own_projects, third_party, music, graphics or documents
    category: str | None = None  # the proposed folder, with the name and the publisher filled in
    publisher: str | None = None
    reason: str = ""
    renamed: bool = False  # the owner chose the name


def publisher_of(texts: list[str], publishers: dict[str, list[str]]) -> str | None:
    """The publisher whose spellings occur most often in these texts. A tie goes to the name that sorts first."""
    lowered = [t.lower() for t in texts]
    counts = {}
    for name in sorted(publishers):
        spellings = {name.lower(), *(s.lower() for s in publishers[name])}
        counts[name] = sum(text.count(spelling) for text in lowered for spelling in spellings)
    best = max(counts.values(), default=0)
    return next((name for name, count in counts.items() if count == best), None) if best else None


def _place(path: str) -> tuple[str, str, str]:
    """(label, name, path inside) of the package that a place belongs to."""
    container, inner = split_place(path)
    if container is not None:
        base = container.rsplit("/", 1)[-1].rsplit("!/", 1)[-1]
        return container, base.rsplit(".", 1)[0] if "." in base else base, inner
    folder = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
    return folder, (folder.rstrip("/").rsplit("/", 1)[-1] or "_root"), path[len(folder):]


def _decide(package: Package, config: Config, texts: list[str], publishers: dict, chosen: dict) -> None:
    items, total = package.items, len(package.items)
    code = [i for i in items if i.kind in CODE]
    shares = {name: sum(1 for i in items if i.kind in kinds) / total for name, kinds in MEDIA.items()}
    top_media = max(shares, key=lambda k: shares[k])
    key = None
    if code and len(code) / total >= CODE_SHARE and len(code) / total >= shares[top_media]:
        own = sum(1 for i in code if i.authorship in OWN)
        third = sum(1 for i in code if i.authorship == "third_party")
        package.reason = f"{len(code)} of {total} contents are code: {own} own, {third} third-party"
        key = "own_projects" if own > third else ("third_party" if third > own else None)
    elif shares[top_media] >= MEDIA_SHARE:
        key = top_media
        package.reason = f"{round(shares[top_media] * total)} of {total} contents are {top_media}"
    if key is None:
        return
    package.key = key
    if key == "third_party":
        package.publisher = chosen["publisher"].get(f"{package.source}:{package.label}") or publisher_of(texts, publishers)
    name = chosen["package"].get(f"{package.source}:{package.label}")
    package.renamed = bool(name)
    _format(package, config, name or package.name)


def _format(package: Package, config: Config, name: str) -> None:
    package.category = config.tidy_categories[package.key].format(
        package=safe_rel(name), publisher=safe_rel(package.publisher or UNKNOWN_PUBLISHER), library=safe_rel(name)
    )


def _above(label: str) -> list[str]:
    """The folders and archives above a package, outermost first."""
    return re.split(r"!/|/", label.rstrip("/"))[:-1]


def _separate_names(packages: list[Package], config: Config) -> None:
    """Two packages that would get one folder are told apart by the parts of their paths that differ, for
    example `EN_DOC` and `DE_DOC`. What still clashes is numbered in the order of the labels. A name that is
    alone stays as it is, and a name that the owner chose is never changed: the owner may have meant to merge."""
    groups = defaultdict(list)
    for package in packages:
        if package.category:
            groups[package.category].append(package)
    for clashing in (g for g in groups.values() if len(g) > 1 and not all(p.renamed for p in g)):
        clashing.sort(key=lambda p: (p.label, p.source))
        width = max(len(_above(p.label)) for p in clashing)
        columns = [[""] * (width - len(_above(p.label))) + _above(p.label) for p in clashing]
        differing = [i for i in range(width) if len({column[i] for column in columns}) > 1]
        used: Counter = Counter()
        for package in (p for p in clashing if p.renamed):
            used[safe_rel(package.category.rsplit("/", 1)[-1])] += 1
        for package, column in zip(clashing, columns):
            if package.renamed:
                continue
            name = "_".join([column[i] for i in differing if column[i]] + [package.name])
            used[name] += 1
            _format(package, config, name if used[name] == 1 else f"{name}~{used[name]}")


def find_packages(conn: sqlite3.Connection, config: Config) -> list[Package]:
    """The packages with contents that are not placed yet, biggest first. A content belongs to the package of
    its first place. Damaged contents and contents under a sensitive path are not listed."""
    placed = {r["hash"] for r in conn.execute("SELECT hash FROM placement")}
    rejected = defaultdict(set)
    for r in conn.execute("SELECT rule, hash FROM tidy_exception WHERE rule LIKE 'package %'"):
        rejected[r["rule"]].add(r["hash"])
    publishers = effective_publishers(conn, config)
    chosen = {"package": names_of(conn, "package"), "publisher": names_of(conn, "publisher")}
    reserved = library_members(conn, config)  # versions of units that several programs use: they go to a library
    blobs = {r["hash"]: r for r in conn.execute("SELECT hash, kind, authorship FROM blob")}
    spots = defaultdict(list)
    for r in conn.execute("SELECT hash, source, logical_path FROM location ORDER BY logical_path, source"):
        spots[r["hash"]].append(r)
    patterns = config.sensitive_regexes()
    packages: dict[tuple, Package] = {}
    members = defaultdict(list)
    for digest, places in spots.items():
        blob = blobs.get(digest)
        if blob is None or blob["kind"] == "damaged" or digest in placed or digest in reserved:
            continue
        if any(p.search(s["logical_path"]) for s in places for p in patterns):
            continue
        first = places[0]
        label, name, rel = _place(first["logical_path"])
        key = (first["source"], label)
        if digest in rejected.get(_basis(*key), ()):
            continue
        package = packages.setdefault(key, Package(first["source"], label, name))
        package.items.append(Item(digest, blob["kind"], blob["authorship"], rel, first["logical_path"]))
        members[key].append(digest)
    notes = defaultdict(list)
    for r in conn.execute("SELECT hash, text FROM annotation WHERE meaning IN ('owner','author','origin')"):
        notes[r["hash"]].append(r["text"])
    reach = credit_reach(conn, config)
    for key, package in packages.items():
        package.items.sort(key=lambda i: (i.rel.lower(), i.hash))
        docs = {d for h in members[key] for d in reach.get(h, ())}
        texts = [t for h in (*members[key], *docs) for t in notes.get(h, ())]
        _decide(package, config, texts, publishers, chosen)
    _separate_names(list(packages.values()), config)
    return sorted(packages.values(), key=lambda p: (-len(p.items), p.label, p.source))


def _basis(source: str, label: str) -> str:
    return f"package {source}:{label}"


def get_package(conn: sqlite3.Connection, config: Config, source: str, label: str) -> Package | None:
    return next((p for p in find_packages(conn, config) if (p.source, p.label) == (source, label)), None)


def confirm_package(
    conn: sqlite3.Connection, config: Config, source: str, label: str, hashes: list[str]
) -> tuple[int, int]:
    """Places the chosen contents of a package under its proposed folder. Returns (placed, skipped): a content
    that is not in the list of this package is skipped. Raises ValueError without a proposal."""
    package = get_package(conn, config, source, label)
    if package is None:
        raise ValueError("This package has nothing left to place.")
    if package.category is None:
        raise ValueError("This package has no proposal.")
    current = {i.hash: i for i in package.items}
    chosen = [h for h in dict.fromkeys(hashes) if h in current]
    now = datetime.now().isoformat(timespec="seconds")
    for digest in chosen:
        conn.execute(
            "INSERT OR REPLACE INTO placement(hash, folder, rel, basis, placed_at) VALUES (?,?,?,?,?)",
            (digest, package.category, current[digest].rel, _basis(source, label), now),
        )
    return len(chosen), len(set(hashes)) - len(chosen)


def reject_package(conn: sqlite3.Connection, source: str, label: str, hashes: list[str]) -> None:
    conn.executemany("INSERT OR IGNORE INTO tidy_exception VALUES (?,?)", [(_basis(source, label), h) for h in hashes])


def clear_package_exceptions(conn: sqlite3.Connection, source: str, label: str) -> None:
    conn.execute("DELETE FROM tidy_exception WHERE rule=?", (_basis(source, label),))


def undo_package(conn: sqlite3.Connection, source: str, label: str) -> int:
    return conn.execute("DELETE FROM placement WHERE basis=?", (_basis(source, label),)).rowcount


def package_counts(conn: sqlite3.Connection, source: str, label: str) -> tuple[int, int]:
    """(placed from this package, removed from its list)."""
    basis = _basis(source, label)
    placed = conn.execute("SELECT COUNT(*) FROM placement WHERE basis=?", (basis,)).fetchone()[0]
    removed = conn.execute("SELECT COUNT(*) FROM tidy_exception WHERE rule=?", (basis,)).fetchone()[0]
    return placed, removed
