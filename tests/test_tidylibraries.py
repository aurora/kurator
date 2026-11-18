import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.config import Config, load_config
from kurator.db import connect
from kurator.tidylibraries import (
    clear_library_exceptions, confirm_library, find_libraries, get_library, library_counts, library_members,
    reject_library, undo_library,
)
from kurator.tidypackages import find_packages

CONFIG = Config(sensitive_patterns=["/PRIVATE/"])


class Settings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    def test_the_threshold_and_the_folder_template_are_read_and_checked(self):
        self.assertEqual(Config().library_min_programs, 2)
        self.assertEqual(self.load("[tidy]\nlibrary_min_programs = 5\n").library_min_programs, 5)
        self.assertEqual(self.load("[tidy]\nlibrary_min_programs = 0\n").library_min_programs, 0)
        for bad in ("[tidy]\nlibrary_min_programs = -1\n", '[tidy]\nlibrary_min_programs = "two"\n', "[tidy]\nlibrary_min_programs = true\n"):
            with self.assertRaises(ValueError, msg=bad):
                self.load(bad)
        config = self.load('[tidy.categories]\nown_libraries = "Libs/{library}"\n')
        self.assertEqual(config.tidy_categories["own_libraries"], "Libs/{library}")
        self.assertEqual(Config().tidy_categories["own_libraries"], "Own/Libraries/{library}")


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)
        self.families = 0

    def blob(self, path, data, kind="source", authorship=None, mtime=None):
        digest = hashlib.sha256(data.encode()).hexdigest()
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, len(data), 0, kind, authorship)
        )
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", path, path.rsplit("!/", 1)[-1].rsplit("/", 1)[-1], mtime, int(bool(mtime)), 0),
        )
        return digest

    def program(self, path, uses):
        digest = self.blob(path, f"program {path};", "source", "own")
        self.conn.execute("INSERT INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)", (digest, "program", path, json.dumps(uses)))
        return digest

    def unit(self, path, text=None, authorship="own", family=None, seq=None, **kwargs):
        digest = self.blob(path, text or f"unit {path};", authorship=authorship, **kwargs)
        if family:
            self.conn.execute("INSERT OR IGNORE INTO family(id, name, lineage, language) VALUES (?,?,?,?)", (family, "X", family, "pascal"))
            self.conn.execute(
                "INSERT INTO family_member(family_id, hash, seq, best_date, date_ok, date_source) VALUES (?,?,?,?,?,?)",
                (family, digest, seq, "1995-01-01T00:00:00", 1, "file"),
            )
        return digest

    def used_twice(self, *names):
        for index in (1, 2):
            self.program(f"P/APP{index}.PAS", list(names))

    def libraries(self, config=CONFIG):
        return {lib.name: lib for lib in find_libraries(self.conn, config)}


class Qualifying(CatalogCase):
    def test_a_unit_that_two_programs_use_is_a_library_and_one_that_one_uses_is_not(self):
        self.program("P/APP1.PAS", ["GRIDIO", "ONCE"])
        self.program("P/APP2.PAS", ["GRIDIO"])
        self.unit("U/GRIDIO.PAS")
        self.unit("U/ONCE.PAS")
        found = self.libraries()
        self.assertEqual(list(found), ["GRIDIO"])
        self.assertEqual(found["GRIDIO"].users, 2)

    def test_the_same_program_in_two_places_counts_once(self):
        digest = self.program("P/APP1.PAS", ["GRIDIO"])
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", "Q/APP1.PAS", "APP1.PAS", None, 0, 0),
        )
        self.unit("U/GRIDIO.PAS")
        self.assertEqual(self.libraries(), {})

    def test_the_threshold_is_configurable_and_zero_turns_libraries_off(self):
        self.used_twice("GRIDIO")
        self.unit("U/GRIDIO.PAS")
        self.assertEqual(self.libraries(Config(library_min_programs=3)), {})
        self.assertEqual(list(self.libraries(Config(library_min_programs=1))), ["GRIDIO"])
        self.assertEqual(self.libraries(Config(library_min_programs=0)), {})
        self.assertEqual(library_members(self.conn, Config(library_min_programs=0)), set())

    def test_names_do_not_depend_on_case(self):
        self.used_twice("gridio")
        self.unit("U/Gridio.pas")
        self.assertEqual(list(self.libraries()), ["GRIDIO"])


class Members(CatalogCase):
    def setUp(self):
        super().setUp()
        self.used_twice("GRIDIO")

    def versions(self):
        found = self.libraries().get("GRIDIO")
        return [v.hash for v in found.versions] if found else []

    def test_only_own_source_files_with_that_name_are_members(self):
        own = self.unit("A/GRIDIO.PAS", "own one", "own")
        likely = self.unit("B/GRIDIO.PAS", "likely one", "likely_own")
        group = self.unit("C/GRIDIO.PAS", "group one", "group")
        self.unit("D/GRIDIO.PAS", "foreign", "third_party")
        self.unit("E/GRIDIO.PAS", "unknown", None)
        self.assertEqual(sorted(self.versions()), sorted([own, likely, group]))

    def test_other_kinds_empty_damaged_placed_and_sensitive_files_are_left_out(self):
        good = self.unit("A/GRIDIO.PAS", "good", "own")
        self.blob("B/GRIDIO.PAS", "compiled", "compiled", "own")
        self.blob("C/GRIDIO.PAS", "", "source", "own")
        self.blob("D/GRIDIO.PAS", "damaged one", "damaged", "own")
        placed = self.unit("E/GRIDIO.PAS", "placed", "own")
        self.conn.execute("INSERT INTO placement VALUES (?,?,?,?,?)", (placed, "X", "G.PAS", "owner", "x"))
        self.unit("T/PRIVATE/GRIDIO.PAS", "secret", "own")
        self.assertEqual(self.versions(), [good])

    def test_a_library_without_members_is_not_listed(self):
        self.unit("A/GRIDIO.PAS", "foreign", "third_party")
        self.assertEqual(self.libraries(), {})


class Versions(CatalogCase):
    def setUp(self):
        super().setUp()
        self.used_twice("GRIDIO")

    def labels(self):
        return {v.hash: v.label for v in self.libraries()["GRIDIO"].versions}

    def test_versions_are_numbered_by_their_place_in_the_lineage(self):
        a = self.unit("A/GRIDIO.PAS", "one", family=1, seq=0)
        c = self.unit("C/GRIDIO.PAS", "three", family=1, seq=2)
        b = self.unit("B/GRIDIO.PAS", "two", family=1, seq=1)
        self.assertEqual(self.labels(), {a: "01", b: "02", c: "03"})

    def test_a_version_without_a_neighbour_in_the_lineage_does_not_leave_a_gap(self):
        a = self.unit("A/GRIDIO.PAS", "one", family=1, seq=0)
        self.unit("X/OTHER.PAS", "not a candidate", family=1, seq=1)
        c = self.unit("C/GRIDIO.PAS", "three", family=1, seq=2)
        self.assertEqual(self.labels(), {a: "01", c: "02"})

    def test_the_longest_lineage_is_main_and_the_others_are_variants(self):
        main = [self.unit(f"A/GRIDIO{i}.PAS".replace(f"GRIDIO{i}", "GRIDIO"), f"m{i}", family=1, seq=i) for i in range(3)]
        other = self.unit("B/GRIDIO.PAS", "variant", family=2, seq=0)
        labels = self.labels()
        self.assertEqual([labels[h] for h in main], ["01", "02", "03"])
        self.assertEqual(labels[other], "variant-1/01")

    def test_contents_that_belong_to_no_lineage_are_numbered_in_the_order_of_their_places(self):
        b = self.unit("B/GRIDIO.PAS", "b")
        a = self.unit("A/GRIDIO.PAS", "a")
        self.assertEqual(self.labels(), {a: "01", b: "02"})

    def test_the_path_inside_the_folder_is_the_number_and_the_file_name(self):
        self.unit("A/Gridio.Pas", "one", family=1, seq=0)
        (version,) = self.libraries()["GRIDIO"].versions
        self.assertEqual(version.rel, "01/Gridio.Pas")

    def test_the_number_has_at_least_two_digits_and_more_when_needed(self):
        for i in range(101):
            self.unit(f"A/GRIDIO.PAS", f"v{i}", family=1, seq=i)
        labels = [v.label for v in self.libraries()["GRIDIO"].versions]
        self.assertEqual((labels[0], labels[9], labels[-1]), ("001", "010", "101"))


class Folder(CatalogCase):
    def test_the_folder_comes_from_the_template_with_the_library_name(self):
        self.used_twice("GRIDIO")
        self.unit("A/GRIDIO.PAS")
        self.assertEqual(self.libraries()["GRIDIO"].category, "Own/Libraries/GRIDIO")
        config = Config(tidy_categories={**Config().tidy_categories, "own_libraries": "Libs/{library}"})
        self.assertEqual(self.libraries(config)["GRIDIO"].category, "Libs/GRIDIO")

    def test_the_name_is_made_safe(self):
        self.used_twice("<B>")
        self.unit("A/<B>.PAS")
        self.assertEqual(self.libraries()["<B>"].category, "Own/Libraries/_B_")


class Confirming(CatalogCase):
    def setUp(self):
        super().setUp()
        self.used_twice("GRIDIO")
        self.a = self.unit("A/GRIDIO.PAS", "one", family=1, seq=0)
        self.b = self.unit("B/GRIDIO.PAS", "two", family=1, seq=1)

    def placement(self, digest):
        return self.conn.execute("SELECT folder, rel, basis FROM placement WHERE hash=?", (digest,)).fetchone()

    def test_confirming_places_the_chosen_versions_in_numbered_folders(self):
        self.assertEqual(confirm_library(self.conn, CONFIG, "GRIDIO", [self.b]), (1, 0))
        row = self.placement(self.b)
        self.assertEqual((row["folder"], row["rel"]), ("Own/Libraries/GRIDIO", "02/GRIDIO.PAS"))
        self.assertIn("library", row["basis"])
        self.assertIsNone(self.placement(self.a))

    def test_contents_that_are_not_versions_are_skipped_never_placed(self):
        other = self.unit("C/ZZZ.PAS", "zzz")
        self.assertEqual(confirm_library(self.conn, CONFIG, "GRIDIO", [self.a, other]), (1, 1))
        self.assertIsNone(self.placement(other))

    def test_a_placed_version_leaves_the_list(self):
        confirm_library(self.conn, CONFIG, "GRIDIO", [self.a, self.b])
        self.assertIsNone(get_library(self.conn, CONFIG, "GRIDIO"))

    def test_rejecting_keeps_a_version_out_and_clearing_brings_it_back(self):
        reject_library(self.conn, "GRIDIO", [self.a])
        self.assertEqual([v.hash for v in get_library(self.conn, CONFIG, "GRIDIO").versions], [self.b])
        self.assertEqual(library_counts(self.conn, "GRIDIO"), (0, 1))
        clear_library_exceptions(self.conn, "GRIDIO")
        self.assertEqual(len(get_library(self.conn, CONFIG, "GRIDIO").versions), 2)

    def test_numbers_do_not_change_when_a_version_is_removed_from_the_list(self):
        reject_library(self.conn, "GRIDIO", [self.a])
        (version,) = get_library(self.conn, CONFIG, "GRIDIO").versions
        self.assertEqual(version.label, "02")

    def test_numbers_do_not_change_when_a_version_is_already_placed(self):
        confirm_library(self.conn, CONFIG, "GRIDIO", [self.a])
        (version,) = get_library(self.conn, CONFIG, "GRIDIO").versions
        self.assertEqual(version.label, "02")

    def test_undo_takes_back_only_the_placements_of_that_library(self):
        self.program("P/APP3.PAS", ["OTHER"])
        self.program("P/APP4.PAS", ["OTHER"])
        z = self.unit("Z/OTHER.PAS", "z")
        confirm_library(self.conn, CONFIG, "GRIDIO", [self.a, self.b])
        confirm_library(self.conn, CONFIG, "OTHER", [z])
        self.assertEqual(library_counts(self.conn, "GRIDIO"), (2, 0))
        self.assertEqual(undo_library(self.conn, "GRIDIO"), 2)
        self.assertIsNotNone(self.placement(z))

    def test_an_unknown_library_is_an_error(self):
        with self.assertRaises(ValueError):
            confirm_library(self.conn, CONFIG, "NOPE", [self.a])


class WithPackages(CatalogCase):
    def test_a_version_that_a_library_wants_is_not_offered_with_a_project(self):
        self.used_twice("GRIDIO")
        gridio = self.unit("T/PROJ.RAR!/GRIDIO.PAS", "lib")
        mine = self.unit("T/PROJ.RAR!/MAIN.PAS", "main")
        items = [i.hash for p in find_packages(self.conn, CONFIG) if p.label == "T/PROJ.RAR" for i in p.items]
        self.assertEqual(items, [mine])
        self.assertIn(gridio, library_members(self.conn, CONFIG))

    def test_with_libraries_off_the_unit_stays_in_its_project(self):
        self.used_twice("GRIDIO")
        gridio = self.unit("T/PROJ.RAR!/GRIDIO.PAS", "lib")
        mine = self.unit("T/PROJ.RAR!/MAIN.PAS", "main")
        off = Config(sensitive_patterns=["/PRIVATE/"], library_min_programs=0)
        items = sorted(i.hash for p in find_packages(self.conn, off) if p.label == "T/PROJ.RAR" for i in p.items)
        self.assertEqual(items, sorted([gridio, mine]))


if __name__ == "__main__":
    unittest.main()
