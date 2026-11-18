"""Package credit (ADR-0017): a credit document such as FILE_ID.DIZ proposes authorship for its package.

Only the owner's authorship markings on the document count. The list of what it would cover is derived
from the catalog each time. What is stored is the owner's input: exceptions, and the decisions made when a
list is confirmed.
"""

import fnmatch
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from .aigate import Candidate
from .classify import text_authorship
from .config import Config
from .decisions import decide

_ORDER = ("own", "group", "third_party")


@dataclass
class Item:
    hash: str
    kind: str | None
    name: str


@dataclass
class Offer:
    doc_hash: str
    name: str
    value: str
    items: list[Item] = field(default_factory=list)


@dataclass
class Conflict:
    hash: str
    name: str
    entries: list[tuple[str, str, str]]  # (document hash, document name, value)


@dataclass
class Offers:
    offers: list[Offer] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)


def is_credit_name(name: str, patterns: list[str]) -> bool:
    base = name.rsplit("/", 1)[-1].upper()
    return any(fnmatch.fnmatchcase(base, pattern.upper()) for pattern in patterns)


def _folder_of(inner: str) -> str:
    return inner.rsplit("/", 1)[0] if "/" in inner else ""


def _scope_of(source: str, path: str) -> tuple:
    """(source, container, folder). The container is the archive path, or None for a loose file."""
    if "!" in path:
        container, inner = path.rsplit("!", 1)
        return (source, container, _folder_of(inner))
    return (source, None, _folder_of(path))


def _covering_scopes(scopes: dict, source: str, path: str) -> list[tuple]:
    """The scopes that reach this location. A document in an archive reaches its folder and below, also
    into nested archives. A document in a loose folder reaches only the files directly in it."""
    found = []
    for index, char in enumerate(path):
        if char != "!":
            continue
        container, rest = path[:index], path[index + 1:].replace("!", "/")
        for scope in scopes.get((source, container), ()):
            if scope[2] == "" or rest.startswith(scope[2] + "/"):
                found.append(scope)
    if "!" not in path and (source, None, _folder_of(path)) in scopes.get((source, None), {}):
        found.append((source, None, _folder_of(path)))
    return found


def _nearest(scope: tuple) -> tuple:
    container = scope[1]
    return (0 if container is None else container.count("!") + 1, len(scope[2]))


def _document_value(conn: sqlite3.Connection, doc_hash: str, config: Config) -> str | None:
    texts = [
        row["text"]
        for row in conn.execute(
            "SELECT text FROM annotation WHERE hash=? AND meaning IN ('owner','author')", (doc_hash,)
        )
    ]
    values = {text_authorship(text, config) for text in texts}
    return next((value for value in _ORDER if value in values), None)


def _name_of(conn: sqlite3.Connection, digest: str) -> str:
    row = conn.execute("SELECT MIN(name) AS name FROM location WHERE hash=?", (digest,)).fetchone()
    return (row["name"] if row else None) or digest[:12]


def _reach(conn: sqlite3.Connection, config: Config, with_evidence: bool) -> tuple[dict, dict]:
    """(content -> the credit documents whose nearest scope reaches it, document -> its value). Decided,
    marked and damaged contents and the documents themselves are left out. With `with_evidence`, only
    documents that carry a marking count, but every document still shadows the scope it sits in."""
    locations = conn.execute("SELECT hash, source, logical_path, name FROM location").fetchall()
    documents = {r["hash"] for r in locations if is_credit_name(r["name"], config.credit_files)}
    docs_in_scope = defaultdict(set)
    scopes = defaultdict(dict)  # (source, container) -> {scope: True}
    for row in locations:
        if row["hash"] in documents and is_credit_name(row["name"], config.credit_files):
            scope = _scope_of(row["source"], row["logical_path"])
            docs_in_scope[scope].add(row["hash"])
            scopes[(scope[0], scope[1])][scope] = True
    values = {doc: _document_value(conn, doc, config) for doc in documents}
    skip = {r["hash"] for r in conn.execute("SELECT hash FROM decision")}
    skip |= {r["hash"] for r in conn.execute("SELECT hash FROM annotation WHERE meaning IN ('owner','author')")}
    skip |= {r["hash"] for r in conn.execute("SELECT hash FROM blob WHERE kind='damaged'")}
    skip |= documents

    reached = defaultdict(set)  # content -> {document hash}
    for row in locations:
        if row["hash"] in skip:
            continue
        covering = _covering_scopes(scopes, row["source"], row["logical_path"])
        if not covering:
            continue
        best = max(_nearest(scope) for scope in covering)
        for scope in covering:
            if _nearest(scope) == best:
                reached[row["hash"]] |= {doc for doc in docs_in_scope[scope] if values[doc] or not with_evidence}
    return reached, values


def credit_reach(conn: sqlite3.Connection, config: Config) -> dict[str, set[str]]:
    """The contents that lie in the scope of some credit document, marked or not, and which documents."""
    reached, _ = _reach(conn, config, with_evidence=False)
    return {digest: docs for digest, docs in reached.items() if docs}


def find_offers(conn: sqlite3.Connection, config: Config) -> Offers:
    """Every credit document with a marking, the contents it would cover, and the conflicts."""
    reached, values = _reach(conn, config, with_evidence=True)
    kinds = {r["hash"]: r["kind"] for r in conn.execute("SELECT hash, kind FROM blob")}
    exceptions = {(r["doc_hash"], r["hash"]) for r in conn.execute("SELECT doc_hash, hash FROM package_exception")}

    result, per_doc = Offers(), defaultdict(list)
    for digest, docs in sorted(reached.items()):
        if not docs:
            continue
        if len({values[doc] for doc in docs}) > 1:
            result.conflicts.append(
                Conflict(digest, _name_of(conn, digest), sorted((d, _name_of(conn, d), values[d]) for d in docs))
            )
            continue
        for doc in docs:
            if (doc, digest) not in exceptions:
                per_doc[doc].append(Item(digest, kinds.get(digest), _name_of(conn, digest)))
    for doc, items in sorted(per_doc.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        result.offers.append(Offer(doc, _name_of(conn, doc), values[doc], items))
    return result


def confirm_offer(conn: sqlite3.Connection, config: Config, doc_hash: str, hashes: list[str]) -> tuple[int, int]:
    """Decides the chosen contents as the document says, with a note that names it. Returns (decided,
    skipped): a content that is not in the current list of this document is skipped, never guessed."""
    offer = next((o for o in find_offers(conn, config).offers if o.doc_hash == doc_hash), None)
    if offer is None:
        raise ValueError("This document offers nothing to confirm.")
    allowed = {item.hash for item in offer.items}
    chosen = [h for h in dict.fromkeys(hashes) if h in allowed]
    decide(conn, chosen, offer.value, f"package credit: {offer.name}")
    return len(chosen), len(set(hashes)) - len(chosen)


def reject_contents(conn: sqlite3.Connection, doc_hash: str, hashes: list[str]) -> None:
    conn.executemany("INSERT OR IGNORE INTO package_exception VALUES (?,?)", [(doc_hash, h) for h in hashes])


def clear_exceptions(conn: sqlite3.Connection, doc_hash: str) -> None:
    conn.execute("DELETE FROM package_exception WHERE doc_hash=?", (doc_hash,))


def credit_first(conn: sqlite3.Connection, candidates: list[Candidate], patterns: list[str]) -> list[Candidate]:
    """Credit documents before other files, each group in its own order: one answer can cover many files."""
    def is_document(candidate: Candidate) -> bool:
        names = conn.execute("SELECT name FROM location WHERE hash=?", (candidate.digest,))
        return any(is_credit_name(row["name"], patterns) for row in names)

    flags = [(is_document(c), c) for c in candidates]
    return [c for flag, c in flags if flag] + [c for flag, c in flags if not flag]
