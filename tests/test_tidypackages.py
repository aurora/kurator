import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.annotations import add_annotation
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.tidypackages import (
    clear_package_exceptions, confirm_package, find_packages, get_package, package_counts, publisher_of, reject_package,
    undo_package,
)

PUBLISHERS = {"Borland": ["Borland International", "Borland Intl"], "Example Crew": ["ExCrew"]}
CONFIG = Config(sensitive_patterns=["/PRIVATE/"], publishers=PUBLISHERS)


class Settings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    def test_publishers_are_read_and_checked(self):
        config = self.load('[publishers]\nBorland = ["Borland International", "Borland Intl"]\n')
        self.assertEqual(config.publishers, {"Borland": ["Borland International", "Borland Intl"]})
        for bad in ('[publishers]\nBorland = "x"\n', '[publishers]\nBorland = ["a"]\n', '[publishers]\n"" = ["Borland"]\n'):
            with self.assertRaises(ValueError, msg=bad):
                self.load(bad)

    def test_category_templates_keep_their_defaults_unless_set(self):
        config = self.load('[tidy.categories]\nmusic = "Sounds/{package}"\n')
        self.assertEqual(config.tidy_categories["music"], "Sounds/{package}")
        self.assertEqual(config.tidy_categories["graphics"], "Graphics/{package}")
        for bad in (
            '[tidy.categories]\nmusic = "../x/{package}"\n', '[tidy.categories]\nmusic = "/abs"\n',
            '[tidy.categories]\nmusic = "{other}/x"\n', '[tidy.categories]\nnope = "x"\n', '[tidy.categories]\nmusic = 3\n',
        ):
            with self.assertRaises(ValueError, msg=bad):
                self.load(bad)


class Publishers(unittest.TestCase):
    def test_the_publisher_with_the_most_mentions_wins_and_case_does_not_matter(self):
        texts = ["by borland international", "Borland Intl 1991", "ExCrew production"]
        self.assertEqual(publisher_of(texts, PUBLISHERS), "Borland")

    def test_the_canonical_name_is_a_spelling_too_and_no_match_is_none(self):
        self.assertEqual(publisher_of(["an Example Crew release"], PUBLISHERS), "Example Crew")
        self.assertIsNone(publisher_of(["nobody"], PUBLISHERS))
        self.assertIsNone(publisher_of([], PUBLISHERS))

    def test_a_tie_goes_to_the_name_that_comes_first(self):
        self.assertEqual(publisher_of(["Borland", "ExCrew"], PUBLISHERS), "Borland")


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)

    def put(self, path, kind="source", authorship=None, data=None, paths=(), note=None, meaning="owner"):
        digest = hashlib.sha256((data or path).encode()).hexdigest()
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, 10, 0, kind, authorship)
        )
        for place in (path, *paths):
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", place, place.rsplit("!/", 1)[-1].rsplit("/", 1)[-1], None, 0, 0),
            )
        if note:
            add_annotation(self.conn, digest, note, 0, len(note), meaning)
        return digest

    def packages(self, config=CONFIG):
        return {p.label: p for p in find_packages(self.conn, config)}


class Grouping(CatalogCase):
    def test_an_archive_and_a_loose_folder_are_packages_with_a_name_and_the_path_inside(self):
        self.put("T/GAME.RAR!/src/A.PAS", authorship="own")
        self.put("T/dir/B.PAS", authorship="own")
        found = self.packages()
        archive, folder = found["T/GAME.RAR"], found["T/dir/"]
        self.assertEqual((archive.name, [i.rel for i in archive.items]), ("GAME", ["src/A.PAS"]))
        self.assertEqual((folder.name, [i.rel for i in folder.items]), ("dir", ["B.PAS"]))

    def test_a_nested_archive_is_a_package_of_its_own(self):
        self.put("T/OUTER.RAR!/INNER.ZIP!/x.PAS", authorship="own")
        self.put("T/OUTER.RAR!/y.PAS", authorship="own")
        self.assertEqual(set(self.packages()), {"T/OUTER.RAR", "T/OUTER.RAR!/INNER.ZIP"})

    def test_a_content_that_lies_in_two_packages_belongs_to_the_first(self):
        digest = self.put("T/B.RAR!/X.PAS", authorship="own", paths=("T/A.RAR!/X.PAS",))
        found = self.packages()
        self.assertEqual(set(found), {"T/A.RAR"})
        self.assertEqual(found["T/A.RAR"].items[0].hash, digest)

    def test_placed_sensitive_and_damaged_contents_are_left_out(self):
        placed = self.put("T/P.RAR!/A.PAS", authorship="own")
        self.conn.execute("INSERT INTO placement VALUES (?,?,?,?,?)", (placed, "X", "A.PAS", "owner", "x"))
        self.put("T/P.RAR!/B.PAS", "damaged", "own")
        self.put("T/PRIVATE/C.PAS", authorship="own")
        self.put("T/P.RAR!/D.PAS", authorship="own")
        found = self.packages()
        self.assertEqual([i.rel for i in found["T/P.RAR"].items], ["D.PAS"])
        self.assertNotIn("T/PRIVATE/", found)

    def test_packages_come_biggest_first(self):
        for name in ("A", "B", "C"):
            self.put(f"T/BIG.RAR!/{name}.PAS", authorship="own")
        self.put("T/SMALL.RAR!/A.PAS", authorship="own")
        self.assertEqual([p.label for p in find_packages(self.conn, CONFIG)], ["T/BIG.RAR", "T/SMALL.RAR"])


class Category(CatalogCase):
    def category(self, *contents, config=CONFIG, label="T/P.RAR"):
        for index, (kind, authorship) in enumerate(contents):
            self.put(f"{label}!/F{index}.X", kind, authorship)
        return self.packages(config)[label].category

    def test_mostly_own_code_is_an_own_project(self):
        self.assertEqual(self.category(("source", "own"), ("source", "likely_own"), ("source", "group")), "Own/Projects/P")

    def test_mostly_third_party_code_goes_under_its_publisher_or_unknown(self):
        self.assertEqual(self.category(("source", "third_party"), ("executable", "third_party")), "Third-party/_unknown/P")

    def test_equal_or_unknown_authorship_gets_no_proposal(self):
        self.assertIsNone(self.category(("source", "own"), ("source", "third_party")))

    def test_code_without_any_known_authorship_waits_for_it(self):
        self.assertIsNone(self.category(("source", None), ("executable", None)))

    def test_media_decide_by_their_share(self):
        self.assertEqual(self.category(("music", None), ("music", None), ("document", None)), "Music/P")

    def test_images_and_documents(self):
        self.assertEqual(self.category(("image", None), ("image", None), ("font", None), ("document", None)), "Graphics/P")
        self.assertEqual(self.category(("document", None), ("text", None), ("music", None), label="T/Q.RAR"), "Documents/Q")

    def test_a_mixed_package_gets_no_proposal(self):
        self.assertIsNone(self.category(("music", None), ("image", None), ("document", None), ("unknown", None)))

    def test_the_bigger_share_decides_between_code_and_media(self):
        self.assertEqual(self.category(("source", "own"), ("music", None), ("music", None), ("music", None)), "Music/P")

    def test_a_few_code_files_do_not_turn_a_music_pack_into_a_project(self):
        self.assertEqual(self.category(("music", None), ("music", None), ("music", None), ("music", None), ("executable", "own")), "Music/P")

    def test_templates_come_from_the_configuration_and_names_are_made_safe(self):
        config = Config(tidy_categories={**Config().tidy_categories, "own_projects": "Mine/{package}"})
        self.put("T/<b>X<b>.RAR!/A.PAS", authorship="own")
        self.assertEqual(self.packages(config)["T/<b>X<b>.RAR"].category, "Mine/_b_X_b_")

    def test_the_reason_is_a_plain_sentence(self):
        self.category(("source", "own"), ("source", "own"), ("music", None))
        self.assertIn("2 of 3", self.packages()["T/P.RAR"].reason)


class SameNames(CatalogCase):
    def test_two_packages_with_one_name_get_their_parent_folder_in_the_name(self):
        for label in ("T/EN/DOC.ZIP", "T/DE/DOC.ZIP"):
            self.put(f"{label}!/A.TXT", "document", data=label)
        found = self.packages()
        self.assertEqual(found["T/EN/DOC.ZIP"].category, "Documents/EN_DOC")
        self.assertEqual(found["T/DE/DOC.ZIP"].category, "Documents/DE_DOC")

    def test_only_the_parts_of_the_path_that_differ_go_into_the_name(self):
        for label in ("FDOS/HELP/EN/X/DOC.ZIP", "FDOS/HELP/DE/X/DOC.ZIP"):
            self.put(f"{label}!/A.TXT", "document", data=label)
        found = self.packages()
        self.assertEqual(found["FDOS/HELP/EN/X/DOC.ZIP"].category, "Documents/EN_DOC")
        self.assertEqual(found["FDOS/HELP/DE/X/DOC.ZIP"].category, "Documents/DE_DOC")

    def test_paths_of_different_depth_are_compared_from_the_right(self):
        for label in ("A/DOC.ZIP", "B/C/DOC.ZIP"):
            self.put(f"{label}!/A.TXT", "document", data=label)
        found = self.packages()
        self.assertEqual({p.category for p in found.values()}, {"Documents/A_DOC", "Documents/B_C_DOC"})

    def test_a_clash_that_remains_is_numbered_in_the_order_of_the_labels(self):
        for source in ("s", "t"):
            self.conn.execute("INSERT OR IGNORE INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (source * 64, 1, 0, "document", None))
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (source * 64, source, "T/DOC.ZIP!/A.TXT", "A.TXT", None, 0, 0),
            )
        names = sorted(p.category for p in find_packages(self.conn, CONFIG))
        self.assertEqual(names, ["Documents/DOC", "Documents/DOC~2"])

    def test_a_name_that_is_alone_stays_plain(self):
        self.put("T/EN/DOC.ZIP!/A.TXT", "document")
        self.put("T/DE/OTHER.ZIP!/A.TXT", "document", data="o")
        found = self.packages()
        self.assertEqual({p.category for p in found.values()}, {"Documents/DOC", "Documents/OTHER"})

    def test_different_folders_for_different_kinds_do_not_count_as_a_clash(self):
        self.put("T/A/X.ZIP!/A.TXT", "document")
        self.put("T/B/X.ZIP!/A.MOD", "music", data="m")
        self.assertEqual({p.category for p in self.packages().values()}, {"Documents/X", "Music/X"})


class PublisherSources(CatalogCase):
    def test_a_marking_on_a_member_names_the_publisher(self):
        self.put("T/P.RAR!/A.PAS", authorship="third_party", note="(c) Borland International", meaning="origin")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Third-party/Borland/P")

    def test_a_marked_credit_document_in_the_package_does_too(self):
        self.put("T/P.RAR!/A.PAS", authorship="third_party")
        self.put("T/P.RAR!/FILE_ID.DIZ", "document", note="a release by ExCrew")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Third-party/Example Crew/P")

    def test_a_package_that_names_nobody_is_unknown(self):
        self.put("T/P.RAR!/A.PAS", authorship="third_party", note="by somebody", meaning="author")
        self.assertEqual(self.packages()["T/P.RAR"].category, "Third-party/_unknown/P")

    def test_the_publisher_is_shown_with_the_package(self):
        self.put("T/P.RAR!/A.PAS", authorship="third_party", note="Borland Intl", meaning="origin")
        self.assertEqual(self.packages()["T/P.RAR"].publisher, "Borland")


class Confirming(CatalogCase):
    def setUp(self):
        super().setUp()
        self.a = self.put("T/P.RAR!/src/A.PAS", authorship="own")
        self.b = self.put("T/P.RAR!/B.PAS", authorship="own")

    def placement(self, digest):
        return self.conn.execute("SELECT folder, rel, basis FROM placement WHERE hash=?", (digest,)).fetchone()

    def test_confirming_places_the_chosen_contents_with_their_path_inside_the_package(self):
        self.assertEqual(confirm_package(self.conn, CONFIG, "s", "T/P.RAR", [self.a]), (1, 0))
        row = self.placement(self.a)
        self.assertEqual((row["folder"], row["rel"]), ("Own/Projects/P", "src/A.PAS"))
        self.assertIn("package", row["basis"])
        self.assertIsNone(self.placement(self.b))

    def test_contents_that_are_not_in_the_list_are_skipped_never_placed(self):
        other = self.put("T/Q.RAR!/Z.PAS", authorship="own")
        self.assertEqual(confirm_package(self.conn, CONFIG, "s", "T/P.RAR", [self.a, other]), (1, 1))
        self.assertIsNone(self.placement(other))

    def test_a_placed_content_leaves_the_list(self):
        confirm_package(self.conn, CONFIG, "s", "T/P.RAR", [self.a, self.b])
        self.assertIsNone(get_package(self.conn, CONFIG, "s", "T/P.RAR"))

    def test_rejecting_keeps_a_content_out_and_clearing_brings_it_back(self):
        reject_package(self.conn, "s", "T/P.RAR", [self.a])
        self.assertEqual([i.hash for i in get_package(self.conn, CONFIG, "s", "T/P.RAR").items], [self.b])
        self.assertEqual(package_counts(self.conn, "s", "T/P.RAR"), (0, 1))
        clear_package_exceptions(self.conn, "s", "T/P.RAR")
        self.assertEqual(len(get_package(self.conn, CONFIG, "s", "T/P.RAR").items), 2)

    def test_undo_takes_back_the_placements_of_that_package_only(self):
        other = self.put("T/Q.RAR!/Z.PAS", authorship="own")
        confirm_package(self.conn, CONFIG, "s", "T/P.RAR", [self.a, self.b])
        confirm_package(self.conn, CONFIG, "s", "T/Q.RAR", [other])
        self.assertEqual(package_counts(self.conn, "s", "T/P.RAR"), (2, 0))
        self.assertEqual(undo_package(self.conn, "s", "T/P.RAR"), 2)
        self.assertIsNone(self.placement(self.a))
        self.assertIsNotNone(self.placement(other))

    def test_a_package_without_a_proposal_cannot_be_confirmed(self):
        self.put("T/M.RAR!/A.X", "unknown")
        self.put("T/M.RAR!/B.X", "music")
        self.put("T/M.RAR!/C.X", "image")
        mixed = get_package(self.conn, CONFIG, "s", "T/M.RAR")
        self.assertIsNone(mixed.category)
        with self.assertRaises(ValueError):
            confirm_package(self.conn, CONFIG, "s", "T/M.RAR", [i.hash for i in mixed.items])

    def test_an_unknown_package_is_an_error(self):
        with self.assertRaises(ValueError):
            confirm_package(self.conn, CONFIG, "s", "T/NOPE.RAR", [self.a])


if __name__ == "__main__":
    unittest.main()
