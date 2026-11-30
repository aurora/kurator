"""What differs between two files, told by rules and without guessing why: only the name, only comments, only
comments and quoted texts, or which lines and routines."""

import difflib
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .pascal import routines, without_comments, without_comments_and_texts
from .scan import blob_path
from .textcodec import decode, encoding_of

LISTED = 6  # routine names shown of each list
MAX_LINES = 8000  # larger files are not compared
CONTEXT = 3  # lines shown around a differing one


@dataclass
class Difference:
    kind: str  # name | comments | texts | lines | large
    removed: int = 0  # lines only in the first file
    added: int = 0  # lines only in the second
    changed: list[str] = field(default_factory=list)  # routines in both, with other bodies
    new: list[str] = field(default_factory=list)  # routines only in the second
    gone: list[str] = field(default_factory=list)  # routines only in the first
    outside: bool = False  # the code outside routines differs


def _normal(lines: list[str], names: tuple[str, ...]) -> list[str]:
    """Lines as they are compared: without blanks and case, empty ones left out, the two names made one."""
    found = []
    own = re.compile(r"(?<![A-Z0-9_])(?:%s)(?![A-Z0-9_])" % "|".join(re.escape(n.upper()) for n in names))
    for line in lines:
        line = "".join(own.sub("\0", " ".join(line.split()).upper()).split())
        if line and line != "\x1a":
            found.append(line)
    return found


def compare(first: str, second: str, language: str | None, names: tuple[str, str]) -> Difference:
    """How the text `second` differs from `first`. `names` are what the two are called; that they differ is no
    difference by itself."""
    one, two = _normal(first.split("\n"), names), _normal(second.split("\n"), names)
    if one == two:
        return Difference("name")
    pascal = language == "pascal"
    if pascal:
        for kind, strip in (("comments", without_comments), ("texts", without_comments_and_texts)):
            if _normal(strip(first).split("\n"), names) == _normal(strip(second).split("\n"), names):
                return Difference(kind)
    if len(one) + len(two) > MAX_LINES:
        return Difference("large")
    same = sum(block.size for block in difflib.SequenceMatcher(None, one, two, autojunk=False).get_matching_blocks())
    result = Difference("lines", len(one) - same, len(two) - same)
    if pascal:
        before, rest_before = routines(first)
        after, rest_after = routines(second)
        result.changed = [n for n in after if n in before and _normal(before[n], names) != _normal(after[n], names)]
        result.new = [n for n in after if n not in before]
        result.gone = [n for n in before if n not in after]
        result.outside = _normal(rest_before, names) != _normal(rest_after, names)
    return result


def hunks(first: str, second: str) -> list[list[tuple[str, str]]]:
    """The places where two texts differ, each as (marker, line) with a few lines around: "-" only in the first,
    "+" only in the second, " " in both. The lines are those the review shows beside a pair."""
    found: list[list[tuple[str, str]]] = []
    for line in difflib.unified_diff(first.split("\n"), second.split("\n"), lineterm="", n=CONTEXT):
        if line.startswith("@@"):
            found.append([])
        elif found:  # the two file headers come before the first place
            found[-1].append((line[0], line[1:]))
    return found


def between(conn: sqlite3.Connection, workspace: Path, first: str, second: str, language: str | None,
            names: tuple[str, str]) -> Difference:
    """`compare` for two contents of the catalog, each read in its own encoding."""
    texts = [
        decode(blob_path(workspace, digest).read_bytes(), encoding_of(conn, digest)).replace("\r", "")
        for digest in (first, second)
    ]
    return compare(texts[0], texts[1], language, names)


def _count(number: int) -> str:
    return f"{number} line{'' if number == 1 else 's'}"


def _listed(names: list[str]) -> str:
    more = f" and {len(names) - LISTED} more" if len(names) > LISTED else ""
    return ", ".join(names[:LISTED]) + more


def sentence(difference: Difference, first: str, second: str) -> str:
    """The difference in words. `first` and `second` are the names to call the two files by."""
    fixed = {
        "name": "Only the name differs, apart from blanks and case.",
        "comments": "Only comments differ.",
        "texts": "Only comments and quoted texts differ.",
        "large": "Too large to compare.",
    }
    if difference.kind in fixed:
        return fixed[difference.kind]
    counts = f"{_count(difference.removed)} only in {first}, {_count(difference.added)} only in {second}"
    parts = [f"Apart from blanks and case: {counts}."]
    if difference.changed:
        parts.append(f"Changed: {_listed(difference.changed)}.")
    if difference.new:
        parts.append(f"Only in {second}: {_listed(difference.new)}.")
    if difference.gone:
        parts.append(f"Only in {first}: {_listed(difference.gone)}.")
    if difference.outside:
        named = difference.changed or difference.new or difference.gone
        parts.append("Also changes outside routines." if named else "Changes outside routines only.")
    return " ".join(parts)
