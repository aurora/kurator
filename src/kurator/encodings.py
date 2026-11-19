"""Report: how texts are read today, where rules disagree, and where UTF-8 is likely (ADR-0022).

Kurator never picks an encoding by itself. This report only shows what it found and proposes rules for the
owner to copy into `kurator.toml` or to make in the review.
"""

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .paths import SEPARATOR
from .scan import blob_path
from .textcodec import build_rules, resolve

TEXT_KINDS = ("source", "text", "document", "config")
SAMPLE_BYTES = 65_536
LIKELY_SHARE = 0.8  # of the texts with bytes above 127, this share must be valid UTF-8 for a proposal
MIN_TEXTS = 3  # and at least this many, so that one file is no proposal


@dataclass
class Group:
    label: str
    source: str
    pattern: str
    texts: int = 0
    high: int = 0  # texts with a byte above 127
    utf8: int = 0  # of those, valid UTF-8
    read_as: Counter = field(default_factory=Counter)


@dataclass
class Analysis:
    default: str
    rules: int
    read_as: Counter
    groups: list[Group]
    conflicts: list[tuple[str, list[str]]]  # name, the encodings that rules give for its places


def _valid_utf8(data: bytes, truncated: bool) -> bool:
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError as error:
        return truncated and error.start >= len(data) - 3 and error.reason == "unexpected end of data"


def group_of(source: str, path: str) -> tuple[str, str]:
    """(label, pattern): an archive or folder near the top, where a rule would start."""
    first = path.find(SEPARATOR)
    if first >= 0 and path[:first].count("/") < 2:
        prefix = path[:first + len(SEPARATOR)]  # an archive at the top
    else:
        folders = path.split("/")[:-1][:2]
        prefix = "/".join(folders) + "/" if folders else ""
    return f"{source}:{prefix or '(top)'}", f"{prefix}**" if prefix else "*"


def analyse(conn: sqlite3.Connection, workspace: Path, config: Config) -> Analysis:
    rules = build_rules(config.encoding_rules)
    resolved = resolve(conn, rules, config.encoding_default)
    kinds = ",".join("?" * len(TEXT_KINDS))
    texts = {r["hash"]: r["encoding"] or config.encoding_default for r in conn.execute(
        f"SELECT hash, encoding FROM blob WHERE kind IN ({kinds})", TEXT_KINDS)}
    first: dict[str, tuple[str, str]] = {}
    names: dict[str, str] = {}
    for row in conn.execute("SELECT hash, source, logical_path, name FROM location ORDER BY hash, source, logical_path"):
        first.setdefault(row["hash"], (row["source"], row["logical_path"]))
        names.setdefault(row["hash"], row["name"])
    groups: dict[str, Group] = {}
    read_as = Counter(resolved[h].encoding for h in texts if h in resolved)
    for digest, encoding in texts.items():
        if digest not in first:
            continue
        source, path = first[digest]
        label, pattern = group_of(source, path)
        group = groups.setdefault(label, Group(label, source, pattern))
        group.texts += 1
        group.read_as[encoding] += 1
        file = blob_path(workspace, digest)
        if not file.is_file():
            continue
        with open(file, "rb") as handle:
            sample = handle.read(SAMPLE_BYTES + 1)
        truncated = len(sample) > SAMPLE_BYTES
        sample = sample[:SAMPLE_BYTES]
        if any(byte > 127 for byte in sample):
            group.high += 1
            group.utf8 += _valid_utf8(sample, truncated)
    conflicts = sorted(
        ((names.get(h, h[:12]), [r.encoding, *r.others]) for h, r in resolved.items() if r.others), key=lambda item: item[0]
    )
    return Analysis(config.encoding_default, len(rules), read_as, list(groups.values()), conflicts)


def proposals(analysis: Analysis) -> list[Group]:
    """Groups where nearly every text with letters above 127 is valid UTF-8, but is not read as UTF-8."""
    found = []
    for group in analysis.groups:
        if group.utf8 >= MIN_TEXTS and group.utf8 / group.high >= LIKELY_SHARE and group.read_as.most_common(1)[0][0] != "utf-8":
            found.append(group)
    return sorted(found, key=lambda g: -g.utf8)


def format_report(analysis: Analysis, top: int = 15) -> str:
    lines = [f"Default encoding: {analysis.default}; {analysis.rules} rule(s) in [[encoding.rules]]", ""]
    lines.append("Texts read as:")
    for encoding, count in analysis.read_as.most_common():
        lines.append(f"  {encoding:<12} {count}")
    if not analysis.read_as:
        lines.append("  (no texts)")
    if analysis.conflicts:
        lines += ["", f"{len(analysis.conflicts)} content(s) lie in places for which rules give different encodings. The first place decides:"]
        for name, encodings in analysis.conflicts[:top]:
            lines.append(f"  {name}: {', '.join(encodings)}")
    found = proposals(analysis)
    lines += ["", "Where nearly every text with bytes above 127 is valid UTF-8 and is not read as UTF-8 (a rule is proposed):"]
    if not found:
        lines.append("  none")
    for group in found[:top]:
        lines += [
            f"  {group.label}: {group.utf8} of {group.high} texts with such bytes",
            "    [[encoding.rules]]",
            f'    source = "{group.source}"',
            f'    pattern = "{group.pattern}"',
            '    encoding = "utf-8"',
        ]
    mixed = sorted((g for g in analysis.groups if g.utf8 >= MIN_TEXTS and g not in found and g.utf8 != g.high), key=lambda g: -g.high)
    if mixed:
        lines += ["", "Places that mix texts valid as UTF-8 with texts that are not (decide per folder or per file):"]
        for group in mixed[:top]:
            lines.append(f"  {group.label}: {group.utf8} valid UTF-8 of {group.high} with bytes above 127")
    return "\n".join(lines)
