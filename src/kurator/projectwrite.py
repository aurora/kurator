"""Writes the history of a project as git repositories (ADR-0027): the libraries first, then the project, whose
`DEPENDENCIES.TXT` names the commit of each library version it was built with.

The commits come from `projecthistory`. Nothing here changes the catalog. Libraries and projects are separate
repositories below the target: `libraries/NAME` and `projects/NAME`.
"""

import shutil
import sqlite3
from collections import Counter
from pathlib import Path

from .config import Config
from .gitexport import (
    Commit, authorship_line, commit_stream, import_stream, parse_identity, plain, prepare_target, safe_filename,
    to_text, write_repository, MAX_ORIGINS,
)
from .projecthistory import ProjectCommit, ProjectHistory, change_label, dependencies_text
from .scan import blob_path
from .textcodec import encoding_of

DEPENDENCIES = "DEPENDENCIES.TXT"
SHOWN_FILES = 12


def _safe_path(path: str, taken: set[str]) -> str:
    """Archive names are untrusted: every part is made safe, and two paths that become one get a number."""
    parts = [safe_filename(part) for part in path.split("/") if part]
    name = "/".join(parts) or "unnamed"
    candidate, number = name, 1
    while candidate in taken or candidate.upper() == DEPENDENCIES:
        number += 1
        candidate = f"{name}.{number}"
    taken.add(candidate)
    return candidate


def project_message(conn: sqlite3.Connection, commit: ProjectCommit) -> str:
    """The commit message of one version of a program (ADR-0018, ADR-0027, ADR-0028)."""
    row = conn.execute("SELECT authorship FROM blob WHERE hash=?", (commit.program,)).fetchone()
    decided = conn.execute("SELECT 1 FROM decision WHERE hash=?", (commit.program,)).fetchone() is not None
    origins = sorted({r["logical_path"] for r in conn.execute("SELECT logical_path FROM location WHERE hash=?", (commit.program,))})
    listed = [f"Origin: {plain(origins[0])}"] + [f"        {plain(o)}" for o in origins[1:MAX_ORIGINS]]
    if len(origins) > MAX_ORIGINS:
        listed.append(f"        (+{len(origins) - MAX_ORIGINS} more)")
    changed = [f"  {how:<7} {plain(path)}{change_label(commit, path)}" for how, path in commit.changes[:SHOWN_FILES]]
    if len(commit.changes) > SHOWN_FILES:
        changed.append(f"  (+{len(commit.changes) - SHOWN_FILES} more)")
    header = ["Header: none (taken as a program because it has a uses clause)"] if commit.headerless else []
    lines = [
        f"{commit.filename}: version {commit.number} of {commit.total}", "", *listed, f"Date: {commit.date_text}",
        f"Authorship: {authorship_line(row['authorship'], decided)}", *header, f"Original-SHA256: {commit.program}",
        f"Snapshot: {plain(commit.place)}", "", "Files changed:", *(changed or ["  (none)"]), "", "Generated-by: kurator", "",
    ]
    return "\n".join(lines)


def project_files(conn, workspace: Path, commit: ProjectCommit, deps: str) -> dict[str, bytes]:
    """The files of one commit: the tree converted to text, and `DEPENDENCIES.TXT`."""
    taken: set[str] = set()
    files = {}
    filename = commit.filename
    program = _safe_path(filename, taken)
    for path, digest in sorted(commit.tree.items(), key=lambda item: (item[0] != filename, item[0])):
        target = program if path == filename else _safe_path(path, taken)
        files[target] = to_text(blob_path(workspace, digest).read_bytes(), encoding_of(conn, digest))
    files[DEPENDENCIES] = deps.encode("utf-8")
    return files


def write_projects(
    conn: sqlite3.Connection, config: Config, workspace: Path, histories: list[ProjectHistory], target: Path,
) -> dict:
    """Writes the libraries that the projects refer to, each once, then the projects. Returns
    {"projects": {name: path}, "libraries": {name: path}, "commits": {name: n}}. Raises ValueError, before anything
    is written, if the identity is missing, a project has nothing to export or a target exists; a failed write
    removes what it made."""
    name, address = parse_identity(config.export_author)
    for history in histories:
        if not history.branches:
            raise ValueError(f"{history.name}: there is nothing to export.")
    target = Path(target)
    libraries = {lib: h for history in histories for lib, h in history.libraries.items()}
    library_dirs = {lib: target / "libraries" / safe_filename(lib.upper()) for lib in sorted(libraries)}
    project_dirs = {h.name: target / "projects" / safe_filename(h.name.upper()) for h in histories}
    for place in (*library_dirs.values(), *project_dirs.values()):
        if place.exists():
            raise ValueError(f"{place} exists. An export never changes an existing directory.")
    written, library_commits, counts = [], {}, {}
    try:
        for lib, lib_history in sorted(libraries.items()):
            library_commits[lib] = write_repository(lib_history, library_dirs[lib], config.export_author)
            written.append(library_dirs[lib])
        for history in histories:
            where, created = prepare_target(project_dirs[history.name])
            written.append(where)
            stream, count = bytearray(), 0
            for branch, commits in history.branches.items():
                for commit in commits:
                    count += 1
                    files = project_files(conn, workspace, commit, dependencies_text(commit, library_commits))
                    shell = Commit(branch, commit.filename, b"", project_message(conn, commit), commit.timestamp, "", commit.program)
                    who = f"{name} <{address}> {commit.timestamp} +0000".encode("utf-8")
                    stream += commit_stream(shell, count, who, files)
            import_stream(where, created, bytes(stream))
            counts[history.name] = count
    except Exception:
        for place in reversed(written):
            shutil.rmtree(place, ignore_errors=True)
        raise
    return {"projects": project_dirs, "libraries": library_dirs, "commits": counts}
