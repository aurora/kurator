import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.aigate import (
    HEAD_CHARS, REASON_NOT_TEXT, REASON_PERSONAL, REASON_SENSITIVE, gate_content, looks_personal, plan_run,
)
from kurator.annotations import add_annotation
from kurator.config import Config
from kurator.db import connect
from kurator.decisions import decide

NOTICE = "{ (c) 1995 by Jane Doe }\nUNIT X;\n"


class GateCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)
        self.config = Config(sensitive_patterns=["/PRIVATE/"])
        self.texts = {}
        self.count = 0

    def content(self, paths=("A/X.PAS",), text=NOTICE, kind="source", proposal=None):
        self.count += 1
        digest = f"{self.count:064x}"
        self.conn.execute(
            "INSERT INTO blob(hash, size, depth, kind, proposal, authorship) VALUES (?,?,?,?,?,?)",
            (digest, len(text), 0, kind, proposal, proposal),
        )
        for path in paths:
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", path, path.rsplit("/", 1)[-1], None, 0, 0),
            )
        self.texts[digest] = text
        return digest

    def plan(self):
        return plan_run(self.conn, self.config, self.texts.get)

    def sent(self):
        return [c.digest for c in self.plan().send]


class Selection(GateCase):
    def test_a_plain_source_file_is_sent(self):
        digest = self.content()
        self.assertEqual(self.sent(), [digest])

    def test_only_text_kinds_are_sent(self):
        for kind in ("image", "executable", "music", "damaged", "archive"):
            self.content(kind=kind)
        self.assertEqual(self.sent(), [])
        keep = [self.content(kind=kind) for kind in ("source", "text", "document", "config")]
        self.assertEqual(self.sent(), keep)

    def test_decided_contents_are_not_asked(self):
        digest = self.content()
        decide(self.conn, [digest], "own")
        self.assertEqual(self.sent(), [])

    def test_annotated_contents_are_not_asked(self):
        digest = self.content()
        add_annotation(self.conn, digest, NOTICE, 0, 5, "origin")
        self.assertEqual(self.sent(), [])

    def test_a_clear_proposal_settles_the_question(self):
        for proposal in ("own", "group", "third_party"):
            self.content(proposal=proposal)
        self.assertEqual(self.sent(), [])

    def test_probably_own_and_no_proposal_are_asked(self):
        first, second = self.content(proposal="likely_own"), self.content(proposal=None)
        self.assertEqual(self.sent(), [first, second])


class Gate(GateCase):
    def test_sensitive_path_is_withheld_and_never_read(self):
        digest = self.content(paths=["A/PRIVATE/LETTER.TXT"], kind="text")
        reads = []
        result = plan_run(self.conn, self.config, lambda d: reads.append(d) or self.texts[d])
        self.assertEqual(result.send, [])
        self.assertEqual(result.withheld[REASON_SENSITIVE], 1)
        self.assertNotIn(digest, reads)

    def test_one_sensitive_location_is_enough(self):
        self.content(paths=["A/X.PAS", "B/PRIVATE/X.PAS"])
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.plan().withheld[REASON_SENSITIVE], 1)

    def test_personal_data_is_withheld(self):
        for text in ("mail me: jane.doe@example.org\nUNIT X;\n", "Tel. +49 30 1234567\n", "Fon 0221/123456\n"):
            self.content(text=text)
        result = self.plan()
        self.assertEqual(result.send, [])
        self.assertEqual(result.withheld[REASON_PERSONAL], 3)

    def test_postal_addresses_are_withheld(self):
        for text in (
            "Jane Doe\nGerhart-Beispielstr. 99\nD-12345 Musterstadt\n",
            "Adresse: Beispielweg 3\n 12345 Musterstadt\n",
            "Mustermann Strasse 12, Berlin\n",
            "12 Elm Street, Springfield\n",
            "[MUSTERSTRASSE 99] % [9999 BEISPIELDORF]\n",
        ):
            self.assertTrue(looks_personal(text), text)

    def test_labelled_phone_numbers_are_withheld(self):
        for text in ("Fax./Tel. +49-(o)000/000000\n", "Toll free/Phone/Fax: 800-555-0100 / 916-555-0199\n", "Voice: 555 123456\n"):
            self.assertTrue(looks_personal(text), text)

    def test_ordinary_numbers_are_not_personal_data(self):
        for text in (
            NOTICE, "CONST X=1234567;\nCONST Y=65535;\n", "{ v1.2 1994-05-01 }\n",
            "If FreeBytes<50000 Then Halt;\n", "WriteXY(1,2,15,'Item count     (1-99):');\n",
            "tables (3.1) and 9x16 glyph sheets\n", "Version 1.00, XY 10000\nInhaltsverzeichnis\n",
        ):
            self.assertFalse(looks_personal(text), text)

    def test_content_that_is_not_text_is_counted_not_sent(self):
        digest = self.content()
        del self.texts[digest]
        result = self.plan()
        self.assertEqual((result.send, result.withheld[REASON_NOT_TEXT]), ([], 1))

    def test_only_the_start_of_the_text_is_sent(self):
        digest = self.content(text=NOTICE + "X" * (HEAD_CHARS * 3))
        (candidate,) = self.plan().send
        self.assertEqual(candidate.digest, digest)
        self.assertEqual(len(candidate.head), HEAD_CHARS)
        self.assertTrue(candidate.head.startswith("{ (c) 1995"))

    def test_personal_data_after_the_start_is_not_sent_and_so_not_checked(self):
        self.content(text=NOTICE + "X" * HEAD_CHARS + "\nmail a@b.example\n")
        self.assertEqual(len(self.plan().send), 1)

    def test_no_file_name_or_path_is_part_of_what_is_sent(self):
        self.content(paths=["SECRETNAME/PROJECT.PAS"])
        (candidate,) = self.plan().send
        self.assertEqual(set(vars(candidate)), {"digest", "head"})
        self.assertNotIn("SECRETNAME", candidate.head)


class OneContent(GateCase):
    def gate(self, digest):
        return gate_content(self.conn, self.config, digest, self.texts.get)

    def test_a_clean_content_passes_with_its_head_whatever_its_decision(self):
        digest = self.content(text=NOTICE + "X" * HEAD_CHARS)
        decide(self.conn, [digest], "own")
        candidate, reason = self.gate(digest)
        self.assertEqual((candidate.digest, len(candidate.head), reason), (digest, HEAD_CHARS, None))

    def test_each_reason_to_hold_back_is_named(self):
        sensitive = self.content(paths=["A/PRIVATE/X.TXT"])
        personal = self.content(text="mail jane@example.org\n")
        gone = self.content()
        del self.texts[gone]
        self.assertEqual(self.gate(sensitive), (None, REASON_SENSITIVE))
        self.assertEqual(self.gate(personal), (None, REASON_PERSONAL))
        self.assertEqual(self.gate(gone), (None, REASON_NOT_TEXT))


if __name__ == "__main__":
    unittest.main()
