"""Writes the histories of projects and their libraries into one repository (ADR-0029).

The commits are those of the separate repositories (ADR-0027). Here every history has a folder of its own,
`libraries/NAME/main` or `projects/NAME/main`, a variant beside `main`, and the histories are merged into one
branch by date. Nothing here changes the catalog.
"""

import heapq
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .gitexport import Commit, commit_stream, import_stream, parse_identity, prepare_target, safe_filename
from .projecthistory import ProjectHistory, dependencies_text
from .projectwrite import project_files, project_message

REPOSITORY = "monorepo"


@dataclass
class _History:
    folder: str
    rank: int  # at the same date libraries come first
    commits: list[tuple[int, Callable[[], tuple[str, dict[str, bytes]]]]]  # (timestamp, message and files)


def _folder(kind: str, name: str, branch: str) -> str:
    return f"{kind}/{safe_filename(name.upper())}/{branch}"


def _library_histories(histories: list[ProjectHistory]) -> list[_History]:
    libraries = {name: history for project in histories for name, history in project.libraries.items()}
    return [
        _History(_folder("libraries", name, branch), 0, [
            (c.timestamp, lambda c=c: (c.message, {c.path: c.content})) for c in commits
        ])
        for name, history in sorted(libraries.items()) for branch, commits in history.branches.items()
    ]


def _project_histories(conn: sqlite3.Connection, workspace: Path, histories: list[ProjectHistory]) -> list[_History]:
    def content(commit):
        deps = dependencies_text(commit, folder_of_library=lambda name, branch: _folder("libraries", name, branch))
        return project_message(conn, commit), project_files(conn, workspace, commit, deps)

    return [
        _History(_folder("projects", project.name, branch), 1, [
            (c.timestamp, lambda c=c: content(c)) for c in commits
        ])
        for project in histories for branch, commits in project.branches.items()
    ]


def _merged(histories: list[_History]):
    """(history, position) in the order of the common branch. A history keeps its own order; between histories
    the next commit is the earliest dated of their next ones, then a library, then the folder name."""
    def entry(number: int, position: int):
        history = histories[number]
        return history.commits[position][0], history.rank, history.folder, number, position

    waiting = [entry(number, 0) for number, history in enumerate(histories) if history.commits]
    heapq.heapify(waiting)
    while waiting:
        *_, number, position = heapq.heappop(waiting)
        yield histories[number], position
        if position + 1 < len(histories[number].commits):
            heapq.heappush(waiting, entry(number, position + 1))


def write_monorepo(
    conn: sqlite3.Connection, config: Config, workspace: Path, histories: list[ProjectHistory], target: Path,
) -> dict:
    """Writes `target/monorepo`. Returns {"repository": path, "commits": n, "folders": n}. Raises ValueError,
    before anything is written, if the identity is missing, a project has nothing to export, two histories
    would share a folder or the repository exists; a failed write removes what it made."""
    name, address = parse_identity(config.export_author)
    for history in histories:
        if not history.branches:
            raise ValueError(f"{history.name}: there is nothing to export.")
    found = _library_histories(histories) + _project_histories(conn, workspace, histories)
    folders = [history.folder for history in found]
    shared = sorted({folder for folder in folders if folders.count(folder) > 1})
    if shared:
        raise ValueError(f"Two histories would lie in one folder: {', '.join(shared)}")
    where = Path(target) / REPOSITORY
    if where.exists():
        raise ValueError(f"{where} exists. An export never changes an existing directory.")
    where, created = prepare_target(where)
    try:
        stream, count = bytearray(), 0
        for history, position in _merged(found):
            timestamp, content = history.commits[position]
            message, files = content()
            count += 1
            who = f"{name} <{address}> {timestamp} +0000".encode("utf-8")
            commit = Commit("main", "", b"", f"{history.folder}: {message}", timestamp, "")
            stream += commit_stream(commit, count, who, files, folder=history.folder)
        import_stream(where, created, bytes(stream))
    except Exception:
        shutil.rmtree(where, ignore_errors=True)
        raise
    return {"repository": where, "commits": count, "folders": len(found)}
