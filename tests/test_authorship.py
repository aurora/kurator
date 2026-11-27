"""Whose name counts (ADR-0031): an owner outranks an author, and the owner's name beside others stays open."""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.aisuggest import derive_value
from kurator.annotations import add_annotation
from kurator.classify import apply_annotation_authorship, classify
from kurator.config import Config
from kurator.coverage import status_of
from kurator.db import connect
from kurator.decisions import contradicted, decide, unproven_decisions
from kurator.gitexport import reason_to_skip
from kurator.packages import find_offers
from kurator.review import App
from kurator.review_queries import family_rows
from kurator.scan import scan_source

CONFIG = Config(names=["Jane Doe"], groups=["Example Crew"])
QUIET = lambda *_: None


def unit(name, *notices):
    lines = "".join(f"{{ {n} }}\r\n" for n in notices)
    body = "".join(f"FUNCTION {name}F{i}:Byte;\r\n" for i in range(8))
    return f"{lines}UNIT {name};\r\nINTERFACE\r\n{body}IMPLEMENTATION\r\nEND.\r\n"


class Case(unittest.TestCase):
    FILES = {
        "A/ALONE.PAS": unit("ALONE", "(c) 1995 by Jane Doe"),
        "B/CREW.PAS": unit("CREW", "(c) 1995 by Jane Doe", "written by Example Crew"),
        "C/BOTH.PAS": unit("BOTH", "(c) 1995 by Jane Doe", "written by Somebody Else"),
        "C/BARE.PAS": unit("BARE"),  # no notice, beside BOTH only
        "D/GUEST.PAS": unit("GUEST", "written by Example Crew", "(c) 1990 by Somebody Else"),
        "E/PLAIN.PAS": unit("PLAIN", "contact: Acme Works", "contact: Jane Doe"),  # no notices
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        for name, text in self.FILES.items():
            path = root / "src" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, newline="")
        self.ws = root / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)
        scan_source(self.conn, self.ws, "t", root / "src", log=QUIET)
        classify(self.conn, self.ws, CONFIG, log=QUIET)

    def hash_of(self, path):
        return self.conn.execute("SELECT hash FROM location WHERE logical_path=?", (path,)).fetchone()["hash"]

    def value(self, path):
        return self.conn.execute("SELECT proposal FROM blob WHERE hash=?", (self.hash_of(path),)).fetchone()["proposal"]

    def mark(self, path, text, meaning):
        digest = self.hash_of(path)
        content = self.FILES[path]
        start = content.index(text)
        add_annotation(self.conn, digest, content, start, start + len(text), meaning)
        apply_annotation_authorship(self.conn, [digest], CONFIG)
        return digest


class Notices(Case):
    def test_each_combination_of_names(self):
        self.assertEqual(self.value("A/ALONE.PAS"), "own")
        self.assertEqual(self.value("B/CREW.PAS"), "group")
        self.assertEqual(self.value("C/BOTH.PAS"), "mixed")
        self.assertEqual(self.value("D/GUEST.PAS"), "mixed")

    def test_a_mixed_file_neither_makes_its_neighbours_own_nor_becomes_own(self):
        self.assertIsNone(self.value("C/BARE.PAS"))
        self.assertEqual(self.value("C/BOTH.PAS"), "mixed")


class Markings(Case):
    def test_an_owner_outranks_an_author(self):
        self.mark("E/PLAIN.PAS", "Jane Doe", "author")
        self.assertEqual(self.value("E/PLAIN.PAS"), "own")
        self.mark("E/PLAIN.PAS", "Acme Works", "owner")
        self.assertEqual(self.value("E/PLAIN.PAS"), "third_party")

    def test_an_own_owner_outranks_a_foreign_author(self):
        self.mark("E/PLAIN.PAS", "Jane Doe", "owner")
        self.mark("E/PLAIN.PAS", "Acme Works", "author")
        self.assertEqual(self.value("E/PLAIN.PAS"), "own")

    def test_authors_alone_can_be_mixed(self):
        self.mark("E/PLAIN.PAS", "Jane Doe", "author")
        self.mark("E/PLAIN.PAS", "Acme Works", "author")
        self.assertEqual(self.value("E/PLAIN.PAS"), "mixed")

    def test_classify_derives_the_same(self):
        self.mark("E/PLAIN.PAS", "Jane Doe", "author")
        self.mark("E/PLAIN.PAS", "Acme Works", "owner")
        classify(self.conn, self.ws, CONFIG, log=QUIET)
        self.assertEqual(self.value("E/PLAIN.PAS"), "third_party")


class WhatMixedMeans(Case):
    def test_a_lineage_with_an_open_mixed_version_is_a_conflict_and_says_so(self):
        row = next(r for r in family_rows(self.conn, {}) if r["name"] == "BOTH")
        self.assertEqual(row["state"], "conflict")
        self.conn.commit()
        app = App(self.ws, CONFIG)
        self.assertIn("Mixed names", app.page_family(self.conn, {"h": self.hash_of("C/BOTH.PAS")}))

    def test_it_is_not_exported_and_the_reason_is_named(self):
        member = self.conn.execute(
            "SELECT hash, kind, authorship FROM blob WHERE hash=?", (self.hash_of("C/BOTH.PAS"),)
        ).fetchone()
        self.assertEqual(reason_to_skip(self.conn, CONFIG, member, self.ws), "names of the owner and of others, not decided")

    def test_a_decision_is_the_owners_and_asks_for_no_evidence(self):
        digest = self.hash_of("C/BOTH.PAS")
        for value in ("own", "group", "third_party"):
            self.assertEqual(contradicted(self.conn, [digest], value), [])
        decide(self.conn, [digest], "own")
        self.assertEqual(unproven_decisions(self.conn), [])
        classify(self.conn, self.ws, CONFIG, log=QUIET)
        row = self.conn.execute("SELECT authorship, proposal FROM blob WHERE hash=?", (digest,)).fetchone()
        self.assertEqual((row["authorship"], row["proposal"]), ("own", "mixed"))

    def test_coverage_counts_it_apart(self):
        self.assertEqual(status_of("mixed"), "mixed")


class OtherSources(unittest.TestCase):
    def test_quotes_of_an_ai_suggestion(self):
        self.assertEqual(derive_value(["by Jane Doe", "by Somebody Else"], CONFIG), "mixed")
        self.assertEqual(derive_value(["by Jane Doe", "the Example Crew"], CONFIG), "group")

    def credit_package(self, *markings):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = connect(Path(tmp.name))
        self.addCleanup(conn.close)
        digests = []
        for name, kind in (("FILE_ID.DIZ", "document"), ("TUNE.MOD", "music")):
            digest = hashlib.sha256(name.encode()).hexdigest()
            conn.execute("INSERT INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, 10, 0, kind))
            conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", "T/P.RAR!/" + name, name, None, 0, 0),
            )
            digests.append(digest)
        text = " / ".join(t for t, _ in markings)
        for marked, meaning in markings:
            start = text.index(marked)
            add_annotation(conn, digests[0], text, start, start + len(marked), meaning)
        return find_offers(conn, CONFIG)

    def test_a_mixed_credit_document_offers_nothing_and_is_listed_with_the_conflicts(self):
        found = self.credit_package(("Jane Doe", "author"), ("Somebody Else", "author"))
        self.assertEqual(found.offers, [])
        self.assertEqual([[value for _, _, value in c.entries] for c in found.conflicts], [["mixed"]])

    def test_a_credit_document_follows_its_owner(self):
        found = self.credit_package(("Jane Doe", "author"), ("Somebody Else", "owner"))
        self.assertEqual([o.value for o in found.offers], ["third_party"])


if __name__ == "__main__":
    unittest.main()
