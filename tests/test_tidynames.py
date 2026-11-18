import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.annotations import add_annotation
from kurator.config import Config
from kurator.db import connect
from kurator.publishers import (
    add_publisher, candidates, clean_text, effective_publishers, publisher_sources, remove_publisher,
)
from kurator.tidylibraries import confirm_library, find_libraries
from kurator.tidynames import clear_name, names_of, set_name, valid_name
from kurator.tidypackages import confirm_package, find_packages

CONFIG = Config(names=["Jane Doe"], groups=["Example Crew"], publishers={"Borland": ["Borland International"]})


class Names(unittest.TestCase):
    def test_a_name_is_one_folder_name(self):
        self.assertEqual(valid_name("  My Game  "), "My Game")
        for bad in ("", "   ", "a/b", "a\\b", "x" * 81, "tab\there", "line\nbreak", ".", ".."):
            with self.assertRaises(ValueError, msg=repr(bad)):
                valid_name(bad)
        self.assertEqual(len(valid_name("x" * 80)), 80)


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)

    def put(self, path, kind="source", authorship=None, data=None, note=None, meaning="owner"):
        digest = hashlib.sha256((data or path).encode()).hexdigest()
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, 10, 0, kind, authorship)
        )
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", path, path.rsplit("!/", 1)[-1].rsplit("/", 1)[-1], None, 0, 0),
        )
        if note:
            add_annotation(self.conn, digest, note, 0, len(note), meaning)
        return digest

    def packages(self, config=CONFIG):
        return {p.label: p for p in find_packages(self.conn, config)}


class Stored(CatalogCase):
    def test_a_name_can_be_set_read_and_cleared_per_kind(self):
        set_name(self.conn, "package", "s:T/P.RAR", "My Game")
        set_name(self.conn, "library", "GRIDIO", "Graphics")
        self.assertEqual(names_of(self.conn, "package"), {"s:T/P.RAR": "My Game"})
        self.assertEqual(names_of(self.conn, "library"), {"GRIDIO": "Graphics"})
        set_name(self.conn, "package", "s:T/P.RAR", "Other")
        self.assertEqual(names_of(self.conn, "package"), {"s:T/P.RAR": "Other"})
        clear_name(self.conn, "package", "s:T/P.RAR")
        self.assertEqual(names_of(self.conn, "package"), {})

    def test_an_unknown_kind_or_a_bad_name_is_an_error(self):
        with self.assertRaises(ValueError):
            set_name(self.conn, "folder", "x", "y")
        with self.assertRaises(ValueError):
            set_name(self.conn, "package", "x", "a/b")

    def test_names_are_the_owners_input_not_derived_data(self):
        from kurator.db import DERIVED_TABLES

        self.assertFalse({"tidy_name", "tidy_publisher"} & set(DERIVED_TABLES))


class Renaming(CatalogCase):
    def test_a_chosen_name_replaces_the_name_from_the_path(self):
        self.put("T/P.RAR!/A.PAS", authorship="own")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Own/Projects/P")
        set_name(self.conn, "package", "s:T/P.RAR", "My Game")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Own/Projects/My Game")
        clear_name(self.conn, "package", "s:T/P.RAR")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Own/Projects/P")

    def test_confirming_uses_the_new_name_and_what_is_placed_stays_where_it_is(self):
        first = self.put("T/P.RAR!/A.PAS", authorship="own")
        second = self.put("T/P.RAR!/B.PAS", authorship="own")
        confirm_package(self.conn, CONFIG, "s", "T/P.RAR", [first])
        set_name(self.conn, "package", "s:T/P.RAR", "Renamed")
        confirm_package(self.conn, CONFIG, "s", "T/P.RAR", [second])
        folders = dict(self.conn.execute("SELECT hash, folder FROM placement").fetchall())
        self.assertEqual(folders, {first: "Own/Projects/P", second: "Own/Projects/Renamed"})

    def test_a_chosen_name_is_never_changed_to_tell_names_apart(self):
        for label in ("T/EN/DOC.ZIP", "T/DE/DOC.ZIP"):
            self.put(f"{label}!/A.TXT", "document", data=label)
        set_name(self.conn, "package", "s:T/EN/DOC.ZIP", "DOC")
        found = self.packages()
        self.assertEqual(found["T/EN/DOC.ZIP"].category, "Documents/DOC")
        self.assertEqual(found["T/DE/DOC.ZIP"].category, "Documents/DE_DOC")

    def test_two_packages_that_the_owner_gave_one_name_lie_in_one_folder(self):
        for label in ("T/A.RAR", "T/B.RAR"):
            self.put(f"{label}!/X.PAS", authorship="own", data=label)
            set_name(self.conn, "package", f"s:{label}", "Together")
        self.assertEqual({p.category for p in self.packages().values()}, {"Own/Projects/Together"})

    def test_a_library_can_be_renamed_and_its_versions_keep_their_numbers(self):
        import json

        for number in (1, 2):
            digest = self.put(f"P/APP{number}.PAS", authorship="own")
            self.conn.execute("INSERT INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)", (digest, "program", "A", json.dumps(["GRIDIO"])))
        unit = self.put("U/GRIDIO.PAS", authorship="own")
        self.assertEqual(find_libraries(self.conn, CONFIG)[0].category, "Own/Libraries/GRIDIO")
        set_name(self.conn, "library", "GRIDIO", "Graphics core")
        (library,) = find_libraries(self.conn, CONFIG)
        self.assertEqual((library.name, library.category, library.versions[0].rel), ("GRIDIO", "Own/Libraries/Graphics core", "01/GRIDIO.PAS"))
        confirm_library(self.conn, CONFIG, "GRIDIO", [unit])
        self.assertEqual(self.conn.execute("SELECT folder FROM placement").fetchone()[0], "Own/Libraries/Graphics core")


class PublisherOfAPackage(CatalogCase):
    def test_the_owner_can_name_the_publisher_of_one_package(self):
        self.put("T/P.RAR!/A.PAS", authorship="third_party")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Third-party/_unknown/P")
        set_name(self.conn, "publisher", "s:T/P.RAR", "Acme")
        package = self.packages()["T/P.RAR"]
        self.assertEqual((package.publisher, package.category), ("Acme", "Third-party/Acme/P"))

    def test_the_chosen_publisher_beats_what_the_markings_say(self):
        self.put("T/P.RAR!/A.PAS", authorship="third_party", note="by Borland International", meaning="origin")
        set_name(self.conn, "publisher", "s:T/P.RAR", "Acme")
        self.assertEqual(self.packages()["T/P.RAR"].publisher, "Acme")

    def test_it_changes_nothing_for_a_package_that_is_not_third_party(self):
        self.put("T/P.RAR!/A.PAS", authorship="own")
        set_name(self.conn, "publisher", "s:T/P.RAR", "Acme")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Own/Projects/P")


class PublisherList(CatalogCase):
    def test_entries_from_the_catalog_and_from_the_configuration_are_one_list(self):
        add_publisher(self.conn, "Acme", "Acme Corp")
        add_publisher(self.conn, "Borland", "Borland Intl")
        merged = effective_publishers(self.conn, CONFIG)
        self.assertEqual(sorted(merged["Borland"]), ["Borland International", "Borland Intl"])
        self.assertEqual(merged["Acme"], ["Acme Corp"])

    def test_the_sources_are_told_apart(self):
        add_publisher(self.conn, "Acme", "Acme Corp")
        sources = publisher_sources(self.conn, CONFIG)
        self.assertEqual(sources["Borland"], {"Borland International": "configuration"})
        self.assertEqual(sources["Acme"], {"Acme Corp": "catalog"})

    def test_a_spelling_can_be_added_to_a_publisher_and_removed_again(self):
        add_publisher(self.conn, "Acme", "Acme Corp")
        add_publisher(self.conn, "Acme", "ACME")
        remove_publisher(self.conn, "Acme", "ACME")
        self.assertEqual(effective_publishers(self.conn, CONFIG)["Acme"], ["Acme Corp"])
        remove_publisher(self.conn, "Acme")
        self.assertNotIn("Acme", effective_publishers(self.conn, CONFIG))

    def test_a_name_and_a_spelling_are_checked(self):
        for name, spelling in (("", "Acme"), ("a/b", "Acme"), ("Acme", "x"), ("Acme", "  ")):
            with self.assertRaises(ValueError, msg=(name, spelling)):
                add_publisher(self.conn, name, spelling)

    def test_the_configuration_entries_cannot_be_removed_here(self):
        remove_publisher(self.conn, "Borland")
        self.assertIn("Borland", effective_publishers(self.conn, CONFIG))

    def test_a_publisher_from_the_catalog_names_a_package(self):
        add_publisher(self.conn, "Acme", "Acme Corp")
        self.put("T/P.RAR!/A.PAS", authorship="third_party", note="(c) Acme Corp 1995", meaning="origin")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Third-party/Acme/P")


class Cleaning(unittest.TestCase):
    def test_years_signs_and_lead_words_are_removed(self):
        for raw, clean in (
            ("(c) 1991 Borland International", "Borland International"),
            ("Copyright (C) 1994-1996 by Example Corp.", "Example Corp"),
            ("written by Kim van Muster, 1995", "Kim van Muster"),
            ("© 1995  Acme   Corp", "Acme Corp"),
            ("by sOMEcREW.", "sOMEcREW"),
            ("  --  Some Name  --  ", "Some Name"),
        ):
            self.assertEqual(clean_text(raw), clean, raw)

    def test_what_is_left_too_short_or_only_digits_is_nothing(self):
        for raw in ("(c) 1995", "by x", "1995", "  ", "(c)"):
            self.assertEqual(clean_text(raw), "", raw)


class Candidates(CatalogCase):
    def found(self, config=CONFIG):
        return {c.text: c for c in candidates(self.conn, config)}

    def test_the_most_common_texts_come_first_with_the_number_of_contents(self):
        self.put("T/a/ONE.PAS", note="(c) 1991 Acme Corp", meaning="origin")
        self.put("T/a/TWO.PAS", note="Acme Corp", meaning="owner")
        self.put("T/a/THREE.PAS", note="by Somebody Else", meaning="author")
        found = candidates(self.conn, CONFIG)
        self.assertEqual([(c.text, c.contents) for c in found], [("Acme Corp", 2), ("Somebody Else", 1)])

    def test_a_content_marked_twice_with_one_text_counts_once(self):
        digest = self.put("T/a/ONE.PAS", note="Acme Corp")
        add_annotation(self.conn, digest, "Acme Corp", 0, 9, "origin")
        self.assertEqual(self.found()["Acme Corp"].contents, 1)

    def test_texts_that_name_the_owner_or_a_group_are_left_out(self):
        self.put("T/a/ONE.PAS", note="by Jane Doe")
        self.put("T/a/TWO.PAS", note="Example Crew production")
        self.assertEqual(self.found(), {})

    def test_texts_that_a_publisher_of_the_list_already_covers_are_left_out(self):
        self.put("T/a/ONE.PAS", note="(c) Borland International")
        self.assertEqual(self.found(), {})
        self.put("T/a/TWO.PAS", note="Acme Corp")
        add_publisher(self.conn, "Acme", "Acme Corp")
        self.assertEqual(self.found(), {})

    def test_year_markings_and_licence_markings_are_not_candidates(self):
        self.put("T/a/ONE.PAS", note="1995", meaning="year")
        self.put("T/a/TWO.PAS", note="GNU GPL", meaning="licence")
        self.assertEqual(self.found(), {})

    def test_spellings_that_differ_only_in_case_are_one_candidate(self):
        self.put("T/a/ONE.PAS", note="ACME CORP")
        self.put("T/a/TWO.PAS", note="Acme Corp")
        found = candidates(self.conn, CONFIG)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].contents, 2)

    def test_an_example_of_the_original_text_is_kept(self):
        self.put("T/a/ONE.PAS", note="(c) 1991 Acme Corp", meaning="origin")
        self.assertEqual(self.found()["Acme Corp"].example, "(c) 1991 Acme Corp")


if __name__ == "__main__":
    unittest.main()
