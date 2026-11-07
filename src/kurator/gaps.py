"""Where detection runs out: contents the catalog could not name, grouped by extension.

It shows what to teach the tool next. Nothing here changes the catalog.
"""

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass

from .filetypes import extension_of

GAP_KINDS = ("unknown", "text", "backup")
EXAMPLES = 3


@dataclass
class Gap:
    extension: str  # "" for names without one
    contents: int
    size: int
    examples: list[str]
    description: str | None  # what `file` says most often


def _grouped(rows) -> list[Gap]:
    groups = defaultdict(list)
    for row in rows:
        groups[extension_of(row["name"])].append(row)
    gaps = []
    for extension, members in groups.items():
        descriptions = Counter(m["description"] for m in members if m["description"])
        gaps.append(Gap(
            extension, len(members), sum(m["size"] for m in members),
            sorted(m["name"] for m in members)[:EXAMPLES],
            descriptions.most_common(1)[0][0] if descriptions else None,
        ))
    return sorted(gaps, key=lambda g: (-g.contents, g.extension))


def gaps_of_kind(conn: sqlite3.Connection, kind: str) -> list[Gap]:
    return _grouped(conn.execute(
        """SELECT b.size, b.description, MIN(l.name) AS name FROM blob b JOIN location l ON l.hash=b.hash
           WHERE b.kind=? GROUP BY b.hash""",
        (kind,),
    ))


def undeclared_pascal(conn: sqlite3.Connection) -> list[Gap]:
    """Pascal without a unit, program or library line: fragments, includes, or a case the parser misses."""
    return _grouped(conn.execute(
        """SELECT b.size, b.description, MIN(l.name) AS name FROM blob b
           JOIN location l ON l.hash=b.hash JOIN pascal_module p ON p.hash=b.hash
           WHERE b.language='pascal' AND p.decl_name IS NULL GROUP BY b.hash"""
    ))


def _size(size: int) -> str:
    return f"{size / 1024:.0f} KB" if size >= 1024 else f"{size} B"


def format_gaps(title: str, gaps: list[Gap], top: int) -> str:
    total = sum(g.contents for g in gaps)
    lines = [f"{title}: {total} contents in {len(gaps)} groups"]
    if not gaps:
        return "\n".join(lines + ["  nothing to report"])
    for gap in gaps[:top]:
        label = f".{gap.extension}" if gap.extension else "(no extension)"
        said = f"  [{gap.description}]" if gap.description else ""
        lines.append(f"  {label:<16}{gap.contents:>6}  {_size(gap.size):>9}  {', '.join(gap.examples)}{said}")
    if len(gaps) > top:
        lines.append(f"  ... {len(gaps) - top} more")
    return "\n".join(lines)
