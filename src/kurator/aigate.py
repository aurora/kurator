"""The gate before any AI request (ADR-0015, ADR-0033): what may be sent, decided in code and without a request.

Nothing here talks to a provider. It only builds the list of what would be sent, and counts what is held
back and why, so the owner sees both before a run.
"""

import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import Config
from .differences import MAX_LINES, hunks

SENDABLE_KINDS = ("source", "text", "document", "config")
HEAD_CHARS = 4000  # authorship evidence sits in headers
ASKED_PROPOSALS = ("likely_own",)  # and no proposal at all

REASON_SENSITIVE = "sensitive path"
REASON_PERSONAL = "looks like personal data"
REASON_NOT_TEXT = "not readable as text"
REASON_KIND = "not a text file"
REASON_SAME = "no line differs"
REASON_TOO_LARGE = "the files are too large to compare"

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(
    r"(?<![\w.])(?:\+|00)\d{1,3}[ /-]?\(?\d[\d /().-]{5,}\d"  # international: +49 30 1234567
    r"|(?<![\w.])\(?0\d{2,5}\)?[ /-]\d{4,}"  # national: 0221/123456
)


_PLZ = re.compile(r"(?<![<>=:+*/\d.$#-])\b(?:[A-Z]{1,2}-)?\d{5}[ \t]+[A-ZÄÖÜ][a-zäöüß]{3,}\b")
_STREET = re.compile(
    r"\b[A-Za-zÄÖÜäöüß.-]*[ \t]?(?:straße|strasse|str\.)[ \t]*\d+|\b\d+[ \t]+[A-Za-z]+[ \t]+(?:street|road|avenue|lane)\b",
    re.I,
)
_PHONE_LABEL = re.compile(r"\b(?:tel|telefon|fon|fax|phone|handy|mobil|mobile|voice)\b", re.I)


@dataclass
class Candidate:
    """All that leaves the machine for one content: no name, no path."""
    digest: str
    head: str


@dataclass
class Plan:
    send: list[Candidate] = field(default_factory=list)
    withheld: Counter = field(default_factory=Counter)  # reason -> contents

    @property
    def characters(self) -> int:
        return sum(len(c.head) for c in self.send)


def _labelled_number(text: str) -> bool:
    """A word like "Tel" or "Fax" followed on the same line by something with six or more digits."""
    for match in _PHONE_LABEL.finditer(text):
        rest = text[match.end():match.end() + 40].split("\n", 1)[0]
        if sum(char.isdigit() for char in rest) >= 6:
            return True
    return False


def looks_personal(text: str) -> bool:
    """E-mail addresses, phone numbers and postal addresses. It errs towards holding a file back."""
    return bool(
        _EMAIL.search(text) or _PHONE.search(text) or _PLZ.search(text) or _STREET.search(text)
        or _labelled_number(text)
    )


def _open_questions(conn: sqlite3.Connection) -> list[str]:
    """Contents that no decision, marking or clear proposal has settled yet."""
    kinds = ",".join("?" * len(SENDABLE_KINDS))
    asked = ",".join("?" * len(ASKED_PROPOSALS))
    rows = conn.execute(
        f"""SELECT hash FROM blob
            WHERE kind IN ({kinds}) AND (proposal IS NULL OR proposal IN ({asked}))
              AND hash NOT IN (SELECT hash FROM decision) AND hash NOT IN (SELECT hash FROM annotation)
            ORDER BY hash""",
        (*SENDABLE_KINDS, *ASKED_PROPOSALS),
    )
    return [row["hash"] for row in rows]


def _is_sensitive(conn: sqlite3.Connection, config: Config, digest: str) -> bool:
    rows = conn.execute("SELECT logical_path, default_path FROM location WHERE hash=?", (digest,))
    return any(config.is_sensitive(row["logical_path"], row["default_path"]) for row in rows)


def gate_content(
    conn: sqlite3.Connection, config: Config, digest: str, load_text: Callable[[str], str | None]
) -> tuple[Candidate | None, str | None]:
    """What may leave the machine for one content: its head, or the reason it is held back.
    The sensitive-path check comes first, so the content of such a file is never even read."""
    if _is_sensitive(conn, config, digest):
        return None, REASON_SENSITIVE
    text = load_text(digest)
    if text is None:
        return None, REASON_NOT_TEXT
    head = text[:HEAD_CHARS]
    if looks_personal(head):
        return None, REASON_PERSONAL
    return Candidate(digest, head), None


def plan_run(conn: sqlite3.Connection, config: Config, load_text: Callable[[str], str | None]) -> Plan:
    plan = Plan()
    for digest in _open_questions(conn):
        candidate, reason = gate_content(conn, config, digest, load_text)
        if candidate:
            plan.send.append(candidate)
        else:
            plan.withheld[reason] += 1
    return plan


@dataclass
class Pair:
    """All that leaves the machine to ask what differs between two contents: the differing places, with a few
    lines around them. No name, no path."""
    first: str
    second: str
    places: list[list[tuple[str, str]]]  # (marker, line), see `differences.hunks`

    @property
    def text(self) -> str:
        return "\n".join("\n".join(["@@", *(marker + line for marker, line in place)]) for place in self.places)


def gate_pair(
    conn: sqlite3.Connection, config: Config, first: str, second: str, load_text: Callable[[str], str | None]
) -> tuple[Pair | None, str | None]:
    """What may leave the machine about two contents (ADR-0033), or the reason it is held back. Kind and place
    of both are checked before either is read. A difference over the limit is held back whole, never cut."""
    for digest in (first, second):
        row = conn.execute("SELECT kind FROM blob WHERE hash=?", (digest,)).fetchone()
        if row is None or row["kind"] not in SENDABLE_KINDS:
            return None, REASON_KIND
    if _is_sensitive(conn, config, first) or _is_sensitive(conn, config, second):
        return None, REASON_SENSITIVE
    texts = [load_text(first), load_text(second)]
    if None in texts:
        return None, REASON_NOT_TEXT
    one, two = (text.replace("\r", "") for text in texts)
    if one.count("\n") + two.count("\n") > MAX_LINES:
        return None, REASON_TOO_LARGE
    pair = Pair(first, second, hunks(one, two))
    if not pair.places:
        return None, REASON_SAME
    limit = config.ai.max_diff_characters
    if len(pair.text) > limit:
        return None, f"the difference is larger than {limit} characters"
    # on the lines without their markers: a "+" or "-" before a number would hide a postal code from the check
    if looks_personal("\n".join(line for place in pair.places for _, line in place)):
        return None, REASON_PERSONAL
    return pair, None
