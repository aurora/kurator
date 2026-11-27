"""Git export (ADR-0018): one commit per lineage version, built from the catalog and written with fast-import.

The repositories are generated output. Nothing here changes the catalog. The same catalog gives the same
commits, so a review correction shows up as a change in the commits after it.
"""

import os
import re
import shutil
import sqlite3
import subprocess
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from .classify import ESTIMATES
from .config import Config
from .filetypes import extension_of
from .scan import blob_path
from .textcodec import DEFAULT_ENCODING, decode, encoding_of

EPOCH_START = "1980-01-01T00:00:00"  # the start of the DOS file clock
EXPORTED_AUTHORSHIP = ("own", "group", "likely_own")
MAX_ORIGINS = 5
MAX_NAME = 100


@dataclass
class Commit:
    branch: str
    path: str
    content: bytes
    message: str
    timestamp: int
    summary: str  # one line for the dry run
    digest: str = ""  # the hash of the original content
    number: int = 0  # the version number in its lineage
    total: int = 0  # the versions in its lineage


@dataclass
class History:
    name: str
    branches: dict[str, list[Commit]] = field(default_factory=dict)
    skipped: Counter = field(default_factory=Counter)


def to_text(data: bytes, encoding: str = DEFAULT_ENCODING) -> bytes:
    """The encoding of the content to UTF-8 with LF line ends. A final Ctrl-Z, the DOS end-of-file mark, is
    dropped. Strict: bytes that are not valid raise UnicodeDecodeError, and nothing is replaced (ADR-0022)."""
    text = decode(data, encoding, strict=True).replace("\r\n", "\n")
    return text.removesuffix("\x1a").encode("utf-8")


def safe_filename(name: str) -> str:
    """The last part of a name, with only letters, digits and a few signs. It is archive content: untrusted."""
    base = re.sub(r"[^A-Za-z0-9_.+-]", "_", name.replace("\\", "/").rsplit("/", 1)[-1])
    base = ("_" + base[1:]) if base.startswith(".") and base.strip(".") else base
    if not base.strip("."):
        return "unnamed"
    return base[:MAX_NAME]


def parse_identity(text: str | None) -> tuple[str, str]:
    found = re.fullmatch(r"([^<>\n]+) <([^<>\s]+)>", (text or "").strip())
    if not found:
        raise ValueError('Set [export] author = "Name <address>" in kurator.toml.')
    return found.group(1).strip(), found.group(2)


def plain(text: str) -> str:
    """One line of archive text for a commit message: control characters become a question mark."""
    return re.sub(r"[\x00-\x1f\x7f]", "?", text)


def date_of(member: sqlite3.Row, previous: int | None) -> tuple[int, str, str]:
    """(timestamp, text for the message, short text). A date is never shown as more exact than it is."""
    date, source = member["best_date"], member["date_source"]
    if date and member["date_ok"] and source in ("file", "manual", *ESTIMATES):
        stamp = int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())
        if source in ESTIMATES:
            year = date[:4]
            return stamp, f"{year} (estimated: the year comes from a notice or marking, shown as January 1st)", f"~{year}"
        how = "set by the owner" if source == "manual" else "date of the file"
        return stamp, f"{date}Z ({how})", date + "Z"
    if previous is None:
        start = int(datetime.fromisoformat(EPOCH_START).replace(tzinfo=timezone.utc).timestamp())
        return start, "unknown (no date known; set to 1980-01-01)", "unknown"
    return previous, "unknown (placed after the previous version)", "unknown"


def authorship_line(value: str, decided: bool) -> str:
    if decided:
        return f"{value} (decided by the owner)"
    if value == "likely_own":
        return "likely_own (not confirmed)"
    return f"{value} (from notices and markings, not decided)"


def reason_to_skip(conn, config: Config, member: sqlite3.Row, workspace: Path) -> str | None:
    if member["kind"] == "damaged":
        return "damaged"
    places = conn.execute("SELECT logical_path, default_path FROM location WHERE hash=?", (member["hash"],)).fetchall()
    if any(config.is_sensitive(r["logical_path"], r["default_path"]) for r in places):
        return "sensitive path"
    if member["authorship"] == "third_party":
        return "third-party code"
    if member["authorship"] == "mixed":
        return "names of the owner and of others, not decided"
    if member["authorship"] not in EXPORTED_AUTHORSHIP:
        return "no authorship"
    if not blob_path(workspace, member["hash"]).is_file():
        return "original missing"
    return None


def lineage_filename(conn: sqlite3.Connection, config: Config, hashes: list[str], fallback: str) -> str:
    """The most common name of the contents of a lineage, made safe. It names the file in the repository, since the
    versions of one lineage were found under different names (backups, renamed copies). Of names that are equally
    common, one of a source file wins, so that `X.PAS` is not named after its backup `X.BAK`."""
    marks = ",".join("?" * len(hashes))
    rows = conn.execute(
        f"SELECT name, COUNT(*) AS found FROM location WHERE hash IN ({marks}) GROUP BY name", hashes
    ).fetchall()
    if not rows:
        return safe_filename(fallback)
    is_source = lambda name: config.types.of(extension_of(name))[0] == "source"
    return safe_filename(min(rows, key=lambda r: (-r["found"], not is_source(r["name"]), r["name"]))["name"])


def build_history(
    conn: sqlite3.Connection, config: Config, workspace: Path, name: str, units_only: bool = False,
) -> History:
    """The commits for all lineages of this name, or with `units_only` (a library) for those that hold a unit.
    The lineage with the most commits is `main`, the others are `variant-1`, `variant-2` and so on, by size and
    then by lineage number. Raises ValueError if no lineage is left."""
    units = """AND EXISTS (SELECT 1 FROM family_member m JOIN pascal_module p ON p.hash=m.hash
                  WHERE m.family_id=family.id AND p.decl_kind='unit')""" if units_only else ""
    families = conn.execute(
        f"SELECT id FROM family WHERE UPPER(name)=UPPER(?) {units} ORDER BY language, lineage", (name,)
    ).fetchall()
    if not families:
        raise ValueError(f"No lineage is called {name}.")
    decided = {r["hash"] for r in conn.execute("SELECT hash FROM decision")}
    history = History(name)
    built = []
    for family in families:
        members = conn.execute(
            """SELECT m.hash, m.seq, m.best_date, m.date_ok, m.date_source, b.kind, b.authorship
               FROM family_member m JOIN blob b ON b.hash=m.hash WHERE m.family_id=? ORDER BY m.seq""",
            (family["id"],),
        ).fetchall()
        filename = lineage_filename(conn, config, [m["hash"] for m in members], name)
        commits, previous = [], None
        for number, member in enumerate(members, 1):
            reason = reason_to_skip(conn, config, member, workspace)
            if reason:
                history.skipped[reason] += 1
                continue
            encoding = encoding_of(conn, member["hash"])
            data = blob_path(workspace, member["hash"]).read_bytes()
            try:
                content = to_text(data, encoding)
            except UnicodeDecodeError:
                history.skipped[f"not valid {encoding}"] += 1
                continue
            stamp, date_text, date_short = date_of(member, previous)
            previous = stamp
            origins = sorted({r["logical_path"] for r in conn.execute("SELECT logical_path FROM location WHERE hash=?", (member["hash"],))})
            listed = [f"Origin: {plain(origins[0])}"] + [f"        {plain(o)}" for o in origins[1:MAX_ORIGINS]]
            if len(origins) > MAX_ORIGINS:
                listed.append(f"        (+{len(origins) - MAX_ORIGINS} more)")
            value = authorship_line(member["authorship"], member["hash"] in decided)
            message = "\n".join([
                f"{filename}: version {number} of {len(members)}", "", *listed, f"Date: {date_text}",
                f"Authorship: {value}", f"Original-SHA256: {member['hash']}", "Generated-by: kurator", "",
            ])
            summary = f"version {number}/{len(members)}  {date_short}  {value}"
            commits.append(Commit("", filename, content, message, stamp, summary, member["hash"], number, len(members)))
        if commits:
            built.append(commits)
    built.sort(key=lambda commits: -len(commits))  # stable: equal sizes keep the order of language and lineage
    for index, commits in enumerate(built):
        branch = "main" if index == 0 else f"variant-{index}"
        history.branches[branch] = [replace(c, branch=branch) for c in commits]
    return history


def format_dry_run(history: History) -> str:
    lines = []
    for branch, commits in history.branches.items():
        lines.append(f"{history.name}: branch {branch}, {len(commits)} commits")
        lines += [f"  {c.path}  {c.summary}" for c in commits]
    if not history.branches:
        lines.append(f"{history.name}: nothing to export")
    for reason, count in sorted(history.skipped.items()):
        lines.append(f"Left out: {count} versions, {reason}")
    return "\n".join(lines)


def _git(target: Path, *args: str, data: bytes | None = None) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    done = subprocess.run(["git", "-C", str(target), *args], input=data, capture_output=True, env=env)
    if done.returncode:
        raise ValueError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()[:300]}")


def prepare_target(target: Path) -> tuple[Path, bool]:
    """The target must not exist or must be empty: an export never changes an existing directory. Returns the
    path and whether this call created it."""
    target = Path(target)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"{target} exists and is not empty. An export never changes an existing directory.")
    created = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    return target, created


def commit_stream(commit: Commit, mark: int, who: bytes, files: dict[str, bytes], folder: str = "") -> bytes:
    """One commit for `git fast-import`, with exactly these files, marked so its hash can be read back. They
    replace the whole tree, or with `folder` only what lies in that folder."""
    message = commit.message.encode("utf-8")
    out = bytearray(b"commit refs/heads/" + commit.branch.encode() + b"\nmark :%d\nauthor " % mark + who + b"\ncommitter " + who + b"\n")
    out += b"data %d\n" % len(message) + message + b"\n"
    out += b"D " + folder.encode() + b"\n" if folder else b"deleteall\n"
    for path, content in files.items():
        path = f"{folder}/{path}" if folder else path
        out += b"M 100644 inline " + path.encode() + b"\ndata %d\n" % len(content) + content + b"\n"
    return bytes(out) + b"\n"


def import_stream(target: Path, created: bool, stream: bytes) -> dict[int, str]:
    """Initialises the repository, imports the stream and checks out `main`. Returns mark -> commit hash. On
    failure what this call made is removed again."""
    try:
        _git(target, "init", "-q", "-b", "main")
        marks = target / ".git" / "kurator-marks"
        inside = marks.relative_to(target)  # git runs inside the target, which may be given as a relative path
        _git(target, "fast-import", "--quiet", f"--export-marks={inside}", data=stream)
        found = {int(line.split()[0][1:]): line.split()[1] for line in marks.read_text().splitlines()}
        marks.unlink()
        _git(target, "reset", "--hard", "-q")
        return found
    except Exception:
        shutil.rmtree(target) if created else shutil.rmtree(target / ".git", ignore_errors=True)
        raise


def write_repository(history: History, target: Path, identity: str | None) -> dict[str, str]:
    """Writes the history with `git fast-import`. The target must not exist or must be empty, and an existing
    repository is never changed. Nothing is written if the identity is missing or there is nothing to export.
    Returns the hash of the commit of each original content (the first branch that holds it)."""
    name, address = parse_identity(identity)
    if not history.branches:
        raise ValueError(f"{history.name}: there is nothing to export.")
    target, created = prepare_target(target)
    stream, marked = bytearray(), {}
    for branch, commits in history.branches.items():
        for commit in commits:
            who = f"{name} <{address}> {commit.timestamp} +0000".encode("utf-8")
            marked[len(marked) + 1] = commit.digest
            stream += commit_stream(commit, len(marked), who, {commit.path: commit.content})
    hashes = import_stream(target, created, bytes(stream))
    found: dict[str, str] = {}
    for mark, digest in marked.items():
        found.setdefault(digest, hashes[mark])
    return found
