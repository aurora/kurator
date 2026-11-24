"""The encoding of the names inside an archive (ADR-0023): the one place that turns raw name bytes into a path.

The names inside one archive are read with the owner's choice for that archive (keyed by its hash), then the
first matching `[[names.rules]]` pattern over the archive's path, then `[names] default`. The default is `auto`:
valid UTF-8 as it is, anything else as cp437. A path is built from the outside in, so the pattern of a rule
matches a path that is already decoded.
"""

import sqlite3
from collections.abc import Sequence

from .rawnames import decode_auto
from .textcodec import EncodingRule, build_rules, check_encoding

AUTO = "auto"


def check_names_encoding(name) -> str:
    """`auto`, or the canonical name of a codec."""
    if isinstance(name, str) and name.strip().lower() == AUTO:
        return AUTO
    return check_encoding(name)


def decode_name(raw: bytes, encoding: str) -> str:
    """Raw name bytes to a path. A byte that the encoding cannot read becomes U+FFFD, and the bytes stay in the catalog."""
    if encoding == AUTO:
        return decode_auto(raw)
    return raw.decode(encoding, "replace")


def build_name_rules(settings: Sequence[dict]) -> list[EncodingRule]:
    return build_rules(settings)


class NameResolver:
    """Which encoding applies to the names inside an archive, or to a loose file with a name that is not UTF-8."""

    def __init__(self, conn: sqlite3.Connection, rules: Sequence[EncodingRule], default: str = AUTO):
        self.rules, self.default = list(rules), default
        self.choices = {r["hash"]: r["encoding"] for r in conn.execute("SELECT hash, encoding FROM names_choice")}

    def _by_rule(self, source: str, path: str) -> tuple[str, str] | None:
        for number, rule in enumerate(self.rules, 1):
            if rule.matches(source, path):
                return rule.encoding, f"rule {number}"
        return None

    def for_archive(self, digest: str, source: str, logical: str) -> tuple[str, str]:
        """(encoding, basis) for the names inside the archive with this hash, at this place."""
        if digest in self.choices:
            return self.choices[digest], "choice"
        return self._by_rule(source, logical) or (self.default, "default")

    def for_loose(self, source: str, path: str) -> str:
        found = self._by_rule(source, path)
        return found[0] if found else self.default
