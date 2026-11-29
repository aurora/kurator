"""How much two source files have in common: their lines, compared without case, blanks and boilerplate."""

import re
import sqlite3
from pathlib import Path

from .scan import blob_path
from .textcodec import decode, encoding_of

_BOILERPLATE = re.compile(r"(UNIT \w+;|PROGRAM \w+;|INTERFACE|IMPLEMENTATION|BEGIN|END[.;]?|VAR|CONST|TYPE|\{|\})")


def comparable_lines(conn: sqlite3.Connection, workspace: Path, digest: str) -> frozenset[str]:
    """Lines for comparing content, without the boilerplate that nearly every file contains."""
    text = decode(blob_path(workspace, digest).read_bytes(), encoding_of(conn, digest))
    normalized = (" ".join(line.split()).upper() for line in text.splitlines())
    return frozenset(line for line in normalized if line and not _BOILERPLATE.fullmatch(line))


def jaccard(first: frozenset[str], second: frozenset[str]) -> float:
    """Shared lines as a part of all lines of both; 0 if neither has a line."""
    union = len(first | second)
    return len(first & second) / union if union else 0.0
