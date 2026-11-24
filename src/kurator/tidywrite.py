"""Writes the tidy archive (ADR-0020): every content once, at its placement, with the original bytes.

Nothing is converted. Each file is checked against its hash before it is written. Two contents for one
path both stay, the second with the start of its hash in the name. The manifest names the origin.
"""

import os
import re
import shutil
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .restore import checksum, safe_rel
from .scan import blob_path

MANIFEST = "TIDY-MANIFEST.tsv"
UNSORTED, PRIVATE = "_Unsorted", "Private"


@dataclass
class Item:
    hash: str
    target: str
    folder: str
    how: str  # placed, unsorted or private
    places: int
    first: str
    mtime: str | None
    note: str = ""
    first_raw: str = ""  # the first place as stored, in hex, when a name in it is stored as bytes (ADR-0023)


@dataclass
class Plan:
    items: list[Item] = field(default_factory=list)
    left_out: Counter = field(default_factory=Counter)
    collisions: int = 0


def _layout(path: str) -> str:
    return safe_rel(path)


def _rename(target: str, digest: str) -> str:
    base, dot, extension = target.rpartition(".") if "." in target.rsplit("/", 1)[-1] else (target, "", "")
    return f"{base}~{digest[:8]}{dot}{extension}"


def plan_tree(conn: sqlite3.Connection, config: Config, include_private: bool = False, unsorted: bool = True) -> Plan:
    """What would be written. Nothing is written."""
    plan = Plan()
    places = {}
    for row in conn.execute("SELECT hash, logical_path, default_path, name_raw, mtime, date_ok FROM location ORDER BY logical_path"):
        places.setdefault(row["hash"], []).append(row)
    placements = {r["hash"]: r for r in conn.execute("SELECT hash, folder, rel FROM placement")}
    items = []
    for blob in conn.execute("SELECT hash, kind FROM blob ORDER BY hash"):
        digest, spots = blob["hash"], places.get(blob["hash"], [])
        if blob["kind"] == "damaged" or not spots:
            plan.left_out["damaged"] += blob["kind"] == "damaged"
            continue
        first = spots[0]
        mtime = first["mtime"] if first["date_ok"] else None
        if any(config.is_sensitive(s["logical_path"], s["default_path"]) for s in spots):
            if not include_private:
                plan.left_out["sensitive path"] += 1
                continue
            folder, target, how = PRIVATE, f"{PRIVATE}/{_layout(first['logical_path'])}", "private"
        elif digest in placements:
            folder = safe_rel(placements[digest]["folder"])
            target, how = safe_rel(f"{placements[digest]['folder']}/{placements[digest]['rel']}"), "placed"
        elif unsorted:
            folder, target, how = UNSORTED, f"{UNSORTED}/{_layout(first['logical_path'])}", "unsorted"
        else:
            plan.left_out["not placed"] += 1
            continue
        items.append(Item(digest, target, folder, how, len(spots), first["logical_path"], mtime, first_raw=(first["name_raw"] or b"").hex()))
    _separate(plan, items)
    plan.items = sorted(items, key=lambda i: (i.target.lower(), i.hash))
    return plan


def _separate(plan: Plan, items: list[Item]) -> None:
    """Gives every content its own path: a collision or a file that is also a folder renames the later one."""
    items.sort(key=lambda i: (i.target.lower(), i.hash))
    used: dict[str, str] = {}
    for item in items:
        if used.setdefault(item.target.lower(), item.hash) != item.hash:
            item.target, item.note = _rename(item.target, item.hash), "name collision: renamed"
            plan.collisions += 1
            used[item.target.lower()] = item.hash
    folders = {"/".join(i.target.lower().split("/")[:n]) for i in items for n in range(1, i.target.count("/") + 1)}
    for item in items:
        if item.target.lower() in folders:
            item.target, item.note = _rename(item.target, item.hash), "name collision: renamed"
            plan.collisions += 1


def write_tree(plan: Plan, workspace: Path, target: Path) -> None:
    """Copies the files and writes the manifest. The target must not exist or must be empty."""
    target = Path(target)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"{target} exists and is not empty. A tidy run never changes an existing folder.")
    good = []
    for item in plan.items:
        source = blob_path(workspace, item.hash)
        if source.is_file() and checksum(source) == item.hash:
            good.append(item)
        else:
            plan.left_out["checksum failed"] += 1
    plan.items = good
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    for item in good:
        destination = target / item.target
        if not destination.resolve().is_relative_to(root):
            raise ValueError(f"{item.target} would leave the target folder.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(blob_path(workspace, item.hash), destination)
        destination.chmod(0o644)
        if item.mtime:
            stamp = datetime.fromisoformat(item.mtime).replace(tzinfo=timezone.utc).timestamp()
            os.utime(destination, (stamp, stamp))
    lines = ["\t".join(["hash", "path", "category", "places", "first place", "note", "first place bytes (hex)"])]
    for item in good:
        note = "; ".join(n for n in (item.note, "private" if item.how == "private" else "") if n)
        lines.append("\t".join([item.hash, item.target, item.folder, str(item.places), re.sub(r"\s", " ", item.first), note, item.first_raw]))
    (target / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")


def format_plan(plan: Plan, top: int) -> str:
    how = Counter(i.how for i in plan.items)
    lines = [f"{len(plan.items)} files: {how['placed']} placed, {how['unsorted']} unsorted, {how['private']} private."]
    folders = Counter(i.target.split("/")[0] for i in plan.items)
    lines += [f"  {name:<30}{count:>7}" for name, count in folders.most_common(top)]
    if plan.collisions:
        lines.append(f"Name collisions, written with the start of the hash in the name: {plan.collisions}")
    for reason, count in sorted(plan.left_out.items()):
        if count:
            lines.append(f"Left out, {reason}: {count}")
    return "\n".join(lines)
