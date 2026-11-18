"""The publisher list (ADR-0021): entries from the configuration and from the review, and candidates from the
owner's own markings. A publisher is a name with the spellings that belong to it."""

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from .classify import text_authorship
from .config import Config
from .tidynames import valid_name

MARKING_MEANINGS = ("owner", "author", "origin")
MIN_TEXT = 3
MIN_SPELLING = 2
_YEARS = re.compile(r"\b(?:19|20)\d{2}(?:\s*[-–]\s*(?:19|20)?\d{2,4})?\b")
_SIGNS = re.compile(r"\(c\)|©|copyright", re.I)
_LEAD = re.compile(r"^(?:(?:written|programmed|coded|code|made|created|produced)\s+)?by\b\s*", re.I)
_EDGES = " \t,.;:-–/()[]'\"*"


@dataclass
class Candidate:
    text: str
    contents: int  # how many contents carry a marking with this text
    example: str  # one marking as it was written


def clean_text(raw: str) -> str:
    """The name in a marking: without signs, years and lead words such as "by". Empty if nothing useful is left."""
    text = _SIGNS.sub(" ", raw)
    text = _YEARS.sub(" ", text)
    text = " ".join(text.split()).strip(_EDGES)
    text = _LEAD.sub("", text).strip(_EDGES)
    text = " ".join(text.split())
    letters = sum(char.isalpha() for char in text)
    return text if len(text) >= MIN_TEXT and letters >= 2 else ""


def effective_publishers(conn: sqlite3.Connection, config: Config) -> dict[str, list[str]]:
    """The list in use: the configuration and the catalog together. A name in both has all its spellings."""
    merged: dict[str, list[str]] = {name: list(spellings) for name, spellings in config.publishers.items()}
    for row in conn.execute("SELECT name, spelling FROM tidy_publisher ORDER BY name, spelling"):
        spellings = merged.setdefault(row["name"], [])
        if row["spelling"] not in spellings:
            spellings.append(row["spelling"])
    return merged


def publisher_sources(conn: sqlite3.Connection, config: Config) -> dict[str, dict[str, str]]:
    """For each publisher and spelling, whether it comes from the configuration or the catalog."""
    found: dict[str, dict[str, str]] = defaultdict(dict)
    for name, spellings in config.publishers.items():
        for spelling in spellings:
            found[name][spelling] = "configuration"
    for row in conn.execute("SELECT name, spelling FROM tidy_publisher ORDER BY name, spelling"):
        found[row["name"]].setdefault(row["spelling"], "catalog")
    return dict(found)


def add_publisher(conn: sqlite3.Connection, name: str, spelling: str) -> None:
    """A new publisher, or one more spelling of one. Raises ValueError for a bad name or spelling."""
    name, spelling = valid_name(name), spelling.strip()
    if len(spelling) < MIN_SPELLING:
        raise ValueError(f"A spelling has at least {MIN_SPELLING} characters.")
    conn.execute("INSERT OR IGNORE INTO tidy_publisher(name, spelling) VALUES (?,?)", (name, spelling))


def remove_publisher(conn: sqlite3.Connection, name: str, spelling: str | None = None) -> None:
    """Removes a spelling or the whole publisher from the catalog. The configuration is not touched."""
    if spelling is None:
        conn.execute("DELETE FROM tidy_publisher WHERE name=?", (name,))
    else:
        conn.execute("DELETE FROM tidy_publisher WHERE name=? AND spelling=?", (name, spelling))


def _covered(text: str, publishers: dict[str, list[str]]) -> bool:
    lowered = text.lower()
    return any(s.lower() in lowered for name, spellings in publishers.items() for s in (name, *spellings))


def candidates(conn: sqlite3.Connection, config: Config) -> list[Candidate]:
    """The most common names in the owner's markings, most first. Names of the owner or a group of the owner and
    names that the list already covers are left out. Spellings that differ only in case are one candidate."""
    publishers = effective_publishers(conn, config)
    rows = conn.execute(
        f"SELECT hash, text FROM annotation WHERE meaning IN ({','.join('?' * len(MARKING_MEANINGS))}) ORDER BY hash, text",
        MARKING_MEANINGS,
    )
    contents: dict[str, set[str]] = defaultdict(set)
    shown: dict[str, tuple[str, str]] = {}
    for row in rows:
        text = clean_text(row["text"])
        if not text or text_authorship(row["text"], config) in ("own", "group") or _covered(row["text"], publishers):
            continue
        key = text.casefold()
        contents[key].add(row["hash"])
        shown.setdefault(key, (text, " ".join(row["text"].split())))
    found = [Candidate(shown[key][0], len(hashes), shown[key][1]) for key, hashes in contents.items()]
    return sorted(found, key=lambda c: (-c.contents, c.text.lower()))
