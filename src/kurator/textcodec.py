"""Text encoding of contents (ADR-0022): the one place that turns bytes into text.

The encoding of a content comes from the owner's choice, then the first matching rule, then the default.
It is stored in `blob.encoding`, which `classify` derives again. The bytes and their hash never change.
"""

import codecs
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .paths import glob_regex

DEFAULT_ENCODING = "cp437"  # the first archive is DOS-era, and existing annotations refer to it
MAX_READING_BYTES = 1_000_000  # what the owner reads and marks: the start of a text
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def check_encoding(name) -> str:
    """The canonical codec name. It must exist and be a text encoding, or this is an error."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("An encoding must be the name of a codec, such as cp437 or latin-1")
    try:
        info = codecs.lookup(name.strip())
    except LookupError:
        raise ValueError(f"Unknown encoding: {name.strip()}") from None
    if not getattr(info, "_is_text_encoding", True):
        raise ValueError(f"{name.strip()} is not a text encoding")
    return info.name


def decode(data: bytes, encoding: str = DEFAULT_ENCODING, strict: bool = False) -> str:
    """Bytes to text. Unless strict, a byte that is not valid becomes U+FFFD, so one bad byte hides nothing."""
    return data.decode(encoding, "strict" if strict else "replace")


def reading_text(data: bytes, encoding: str = DEFAULT_ENCODING) -> str:
    """The text exactly as the owner reads and marks it, so offsets agree everywhere: the start of the content,
    line ends as LF, control characters as a dot."""
    text = decode(data[:MAX_READING_BYTES], encoding).replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROLS.sub("·", text)


@dataclass
class EncodingRule:
    pattern: str
    encoding: str
    source: str | None = None
    regex: re.Pattern = field(default=None, repr=False)

    def matches(self, source: str, path: str) -> bool:
        return (self.source is None or self.source.lower() == source.lower()) and bool(self.regex.fullmatch(path))


def build_rules(settings: Sequence[dict]) -> list[EncodingRule]:
    return [EncodingRule(r["pattern"], r["encoding"], r.get("source"), glob_regex(r["pattern"])) for r in settings]


@dataclass
class Resolved:
    encoding: str
    basis: str  # choice, "rule N" or default
    others: list[str] = field(default_factory=list)  # other encodings that rules give for the other places


def resolve(conn: sqlite3.Connection, rules: Sequence[EncodingRule], default: str) -> dict[str, Resolved]:
    """The encoding of every content. Places are taken in the order of source and logical path, and the first
    place that matches a rule decides. Rules that give other encodings for other places are kept as `others`."""
    choices = {r["hash"]: r["encoding"] for r in conn.execute("SELECT hash, encoding FROM encoding_choice")}
    found: dict[str, Resolved] = {}
    for row in conn.execute("SELECT hash, source, logical_path FROM location ORDER BY hash, source, logical_path"):
        digest = row["hash"]
        if digest in choices:
            found[digest] = Resolved(choices[digest], "choice")
            continue
        for number, rule in enumerate(rules, 1):
            if rule.matches(row["source"], row["logical_path"]):
                current = found.get(digest)
                if current is None:
                    found[digest] = Resolved(rule.encoding, f"rule {number}")
                elif rule.encoding != current.encoding and rule.encoding not in current.others:
                    current.others.append(rule.encoding)
                break
    for row in conn.execute("SELECT hash FROM blob"):
        found.setdefault(row["hash"], Resolved(default, "default"))
    return found


def other_encodings(conn: sqlite3.Connection, digest: str, rules: Sequence[EncodingRule], current: str) -> list[str]:
    """The encodings that rules give for other places of this content, besides the one in use."""
    found: list[str] = []
    for row in conn.execute("SELECT source, logical_path FROM location WHERE hash=? ORDER BY source, logical_path", (digest,)):
        for rule in rules:
            if rule.matches(row["source"], row["logical_path"]):
                if rule.encoding != current and rule.encoding not in found:
                    found.append(rule.encoding)
                break
    return found


def apply_encodings(conn: sqlite3.Connection, rules: Sequence[EncodingRule], default: str) -> int:
    """Stores the encoding of every content in `blob`. Returns how many contents have an encoding other than the default."""
    resolved = resolve(conn, rules, default)
    conn.executemany(
        "UPDATE blob SET encoding=?, encoding_basis=? WHERE hash=?",
        [(r.encoding, r.basis, digest) for digest, r in resolved.items()],
    )
    return sum(1 for r in resolved.values() if r.encoding != default)


def encoding_of(conn: sqlite3.Connection, digest: str) -> str:
    row = conn.execute("SELECT encoding FROM blob WHERE hash=?", (digest,)).fetchone()
    return (row["encoding"] if row else None) or DEFAULT_ENCODING


class Texts:
    """Reads the text of contents with the encoding each one has. `load` is what the analysis, rules and the AI
    step take as `load_text`: None for a content that is not there or not text."""

    def __init__(self, conn: sqlite3.Connection, workspace: Path):
        self.conn, self.workspace = conn, workspace

    def data(self, digest: str) -> bytes | None:
        from .scan import blob_path

        path = blob_path(self.workspace, digest)
        return path.read_bytes() if path.is_file() else None

    def load(self, digest: str) -> str | None:
        from .preview import looks_like_text

        data = self.data(digest)
        if data is None or not looks_like_text(data):
            return None
        return reading_text(data, encoding_of(self.conn, digest))
