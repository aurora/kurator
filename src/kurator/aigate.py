"""The gate before any AI request (ADR-0015): what may be sent, decided in code and without a request.

Nothing here talks to a provider. It only builds the list of what would be sent, and counts what is held
back and why, so the owner sees both before a run.
"""

import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import Config

SENDABLE_KINDS = ("source", "text", "document", "config")
HEAD_CHARS = 4000  # authorship evidence sits in headers
ASKED_PROPOSALS = ("likely_own",)  # and no proposal at all

REASON_SENSITIVE = "sensitive path"
REASON_PERSONAL = "looks like personal data"
REASON_NOT_TEXT = "not readable as text"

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
    patterns = config.sensitive_regexes()
    paths = (row["logical_path"] for row in conn.execute("SELECT logical_path FROM location WHERE hash=?", (digest,)))
    return any(pattern.search(path) for path in paths for pattern in patterns)


def plan_run(conn: sqlite3.Connection, config: Config, load_text: Callable[[str], str | None]) -> Plan:
    """The sensitive-path check comes first, so the content of such a file is never even read."""
    plan = Plan()
    for digest in _open_questions(conn):
        if _is_sensitive(conn, config, digest):
            plan.withheld[REASON_SENSITIVE] += 1
            continue
        text = load_text(digest)
        if text is None:
            plan.withheld[REASON_NOT_TEXT] += 1
            continue
        head = text[:HEAD_CHARS]
        if looks_personal(head):
            plan.withheld[REASON_PERSONAL] += 1
            continue
        plan.send.append(Candidate(digest, head))
    return plan
