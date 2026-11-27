import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.annotations import (
    MEANINGS, add_annotation, annotations_of, export_annotations, import_annotations, remove_annotation,
)
from kurator.classify import annotated_owners, authorship_from_owners
from kurator.config import Config
from kurator.db import connect

TEXT = "{ (c) 1991 Borland International }\nUNIT X;\nINTERFACE\nEND.\n"
DIGEST = "a" * 64


class AnnotationCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)

    def mark(self, phrase, meaning="owner", text=TEXT):
        start = text.index(phrase)
        return add_annotation(self.conn, DIGEST, text, start, start + len(phrase), meaning)


class AddAnnotation(AnnotationCase):
    def test_stores_the_marked_text_range_and_meaning(self):
        self.mark("Borland International")
        (row,) = annotations_of(self.conn, DIGEST)
        self.assertEqual(row["text"], "Borland International")
        self.assertEqual(row["meaning"], "owner")
        self.assertEqual(TEXT[row["start"]:row["end"]], "Borland International")

    def test_keeps_context_to_find_the_range_again(self):
        self.mark("1991", "year")
        (row,) = annotations_of(self.conn, DIGEST)
        self.assertEqual(row["before"], "{ (c) ")
        self.assertTrue(row["after"].startswith(" Borland"))

    def test_context_is_limited_and_stays_on_the_line(self):
        text = "x" * 100 + "\nNAME\n" + "y" * 100
        self.mark("NAME", text=text)
        (row,) = annotations_of(self.conn, DIGEST)
        self.assertEqual(row["before"], "")
        self.assertEqual(row["after"], "")

    def test_one_content_can_have_several_annotations(self):
        self.mark("Borland International")
        self.mark("1991", "year")
        self.assertEqual([r["meaning"] for r in annotations_of(self.conn, DIGEST)], ["year", "owner"])

    def test_the_same_marking_is_stored_once(self):
        self.mark("1991", "year")
        self.mark("1991", "year")
        self.assertEqual(len(annotations_of(self.conn, DIGEST)), 1)

    def test_rejects_unknown_meaning(self):
        with self.assertRaises(ValueError):
            self.mark("1991", "colour")

    def test_rejects_ranges_outside_the_text(self):
        for start, end in ((-1, 3), (5, 5), (8, 4), (0, len(TEXT) + 1)):
            with self.assertRaises(ValueError, msg=(start, end)):
                add_annotation(self.conn, DIGEST, TEXT, start, end, "owner")

    def test_rejects_blank_and_very_long_selections(self):
        with self.assertRaises(ValueError):
            add_annotation(self.conn, DIGEST, "a   b", 1, 4, "owner")
        with self.assertRaises(ValueError):
            add_annotation(self.conn, DIGEST, "z" * 5000, 0, 2000, "owner")

    def test_a_year_marking_must_contain_a_year(self):
        with self.assertRaises(ValueError):
            self.mark("Borland", "year")
        self.mark("1991", "year")

    def test_meanings_are_the_documented_ones(self):
        self.assertEqual(set(MEANINGS), {"owner", "author", "year", "licence", "origin"})


class AnnotatedOwners(AnnotationCase):
    def owners(self):
        from kurator.classify import _identity_regex

        config = Config(names=["Jane Doe"], groups=["Acme Crew"])
        return annotated_owners(self.conn, DIGEST, _identity_regex(config.names), _identity_regex(config.groups))

    def test_own_name_group_and_others(self):
        text = "by Jane Doe, Acme Crew and Borland"
        for phrase, owner in (("Jane Doe", "own"), ("Acme Crew", "group"), ("Borland", "other")):
            self.conn.execute("DELETE FROM annotation")
            self.mark(phrase, "author", text)
            self.assertEqual(self.owners(), {owner})

    def test_only_owner_and_author_markings_count(self):
        self.mark("Borland International", "origin")
        self.mark("1991", "year")
        self.assertEqual(self.owners(), set())

    def test_names_of_the_owner_beside_others_stay_open(self):
        self.assertEqual(authorship_from_owners({"other", "group", "own"}), "mixed")
        self.assertEqual(authorship_from_owners({"other", "group"}), "mixed")
        self.assertEqual(authorship_from_owners({"group", "own"}), "group")
        self.assertEqual(authorship_from_owners({"own"}), "own")
        self.assertEqual(authorship_from_owners({"other"}), "third_party")
        self.assertIsNone(authorship_from_owners(set()))


class RemoveAnnotation(AnnotationCase):
    def test_removes_one_annotation_only(self):
        self.mark("Borland International")
        self.mark("1991", "year")
        year = [r for r in annotations_of(self.conn, DIGEST) if r["meaning"] == "year"][0]
        remove_annotation(self.conn, DIGEST, year["id"])
        self.assertEqual([r["meaning"] for r in annotations_of(self.conn, DIGEST)], ["owner"])

    def test_cannot_remove_another_contents_annotation(self):
        self.mark("1991", "year")
        (row,) = annotations_of(self.conn, DIGEST)
        remove_annotation(self.conn, "b" * 64, row["id"])
        self.assertEqual(len(annotations_of(self.conn, DIGEST)), 1)


class ExportImport(AnnotationCase):
    def test_export_has_range_and_meaning_but_no_text(self):
        self.mark("Borland International")
        self.mark("1991", "year")
        rows = export_annotations(self.conn)
        self.assertEqual([r["meaning"] for r in rows], ["year", "owner"])
        for row in rows:
            self.assertEqual(set(row), {"hash", "start", "end", "meaning", "encoding", "created_at"})
            self.assertNotIn("Borland", str(row))

    def test_import_takes_the_text_from_the_content(self):
        self.mark("Borland International")
        rows = export_annotations(self.conn)
        self.conn.execute("DELETE FROM annotation")
        self.assertEqual(import_annotations(self.conn, rows, lambda digest, encoding: TEXT), (1, 0))
        (row,) = annotations_of(self.conn, DIGEST)
        self.assertEqual(row["text"], "Borland International")
        self.assertEqual(row["before"], "{ (c) 1991 ")

    def test_import_twice_changes_nothing(self):
        self.mark("1991", "year")
        rows = export_annotations(self.conn)
        import_annotations(self.conn, rows, lambda digest, encoding: TEXT)
        import_annotations(self.conn, rows, lambda digest, encoding: TEXT)
        self.assertEqual(len(annotations_of(self.conn, DIGEST)), 1)

    def test_import_skips_what_cannot_be_checked(self):
        rows = [
            {"hash": DIGEST, "start": 0, "end": 5, "meaning": "owner", "created_at": "x"},
            {"hash": "b" * 64, "start": 0, "end": 5, "meaning": "owner", "created_at": "x"},
            {"hash": DIGEST, "start": 0, "end": 9999, "meaning": "owner", "created_at": "x"},
            {"hash": DIGEST, "start": 0, "end": 5, "meaning": "year", "created_at": "x"},
            {"hash": DIGEST, "start": 0, "end": 5, "meaning": "colour", "created_at": "x"},
        ]
        loader = lambda digest, encoding: TEXT if digest == DIGEST else None
        self.assertEqual(import_annotations(self.conn, rows, loader), (1, 4))
        self.assertEqual(len(annotations_of(self.conn, DIGEST)), 1)


class Survival(AnnotationCase):
    def test_annotations_are_not_derived_data(self):
        from kurator.db import DERIVED_TABLES

        self.assertNotIn("annotation", DERIVED_TABLES)

    def test_annotations_survive_reconnect(self):
        self.mark("1991", "year")
        self.conn.commit()
        self.conn.close()
        self.conn = connect(Path(self._tmp.name))
        self.assertEqual(len(annotations_of(self.conn, DIGEST)), 1)


if __name__ == "__main__":
    unittest.main()
