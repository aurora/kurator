import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.config import Config
from kurator.coverage import analyse, format_report, group_of, status_of
from kurator.db import connect

CONFIG = Config(sensitive_patterns=["/PRIVATE/"])


class Groups(unittest.TestCase):
    def test_kinds_fall_into_a_few_groups(self):
        expected = {
            "source": "source", "compiled": "compiled", "executable": "executable", "document": "text and documents",
            "text": "text and documents", "image": "images", "music": "music", "font": "fonts", "config": "config",
            "archive": "archives", "backup": "backups", "unknown": "unknown", None: "unknown", "other": "unknown",
        }
        for kind, group in expected.items():
            self.assertEqual(group_of(kind), group, kind)

    def test_authorship_becomes_a_status(self):
        self.assertEqual(
            [status_of(a) for a in ("own", "group", "likely_own", "third_party", None, "odd")],
            ["own", "group", "likely own", "third-party", "unknown", "unknown"],
        )


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)

    def put(self, path, kind="music", authorship=None, data=None, paths=()):
        digest = hashlib.sha256((data or path).encode()).hexdigest()
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)",
            (digest, 10, 0, kind, authorship),
        )
        for place in (path, *paths):
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", place, place.rsplit("!", 1)[-1].rsplit("/", 1)[-1], None, 0, 0),
            )
        return digest

    def analysis(self):
        return analyse(self.conn, CONFIG)


class Grid(CatalogCase):
    def test_contents_are_counted_by_group_and_status(self):
        self.put("T/a/ONE.MOD", "music", "own")
        self.put("T/a/TWO.MOD", "music", None)
        self.put("T/a/THREE.MOD", "music", None)
        self.put("T/a/MAIN.PAS", "source", "third_party")
        self.put("T/a/GUESS.PAS", "source", "likely_own")
        grid = self.analysis().grid
        self.assertEqual(grid[("music", "own")], 1)
        self.assertEqual(grid[("music", "unknown")], 2)
        self.assertEqual(grid[("source", "third-party")], 1)
        self.assertEqual(grid[("source", "likely own")], 1)

    def test_damaged_contents_are_counted_apart(self):
        self.put("T/a/BAD.MOD", "damaged", None)
        analysis = self.analysis()
        self.assertEqual((analysis.damaged, sum(analysis.grid.values())), (1, 0))

    def test_sensitive_contents_are_counted_whatever_else_they_are(self):
        self.put("T/PRIVATE/LETTER.TXT", "text", None)
        self.put("T/a/ONE.MOD", "music", "own", paths=("T/PRIVATE/copy.mod",))
        self.put("T/a/TWO.MOD", "music", "own")
        self.assertEqual(self.analysis().sensitive, 2)

    def test_credit_documents_form_a_group_of_their_own(self):
        self.put("T/pack.rar!/FILE_ID.DIZ", "document", None)
        self.put("T/a/LETTER.TXT", "document", None)
        grid = self.analysis().grid
        self.assertEqual(grid[("credit documents", "unknown")], 1)
        self.assertEqual(grid[("text and documents", "unknown")], 1)

    def test_places_and_contents_with_more_than_one_place(self):
        self.put("T/a/ONE.MOD", "music", "own", paths=("T/b/ONE.MOD",))
        self.put("T/a/TWO.MOD", "music", "own")
        analysis = self.analysis()
        self.assertEqual((analysis.places, analysis.contents, analysis.repeated), (3, 2, 1))


class Reach(CatalogCase):
    def test_unknown_contents_in_the_scope_of_a_credit_document_could_be_settled(self):
        self.put("T/pack.rar!/FILE_ID.DIZ", "document", None)
        self.put("T/pack.rar!/SONG.MOD", "music", None)
        self.put("T/pack.rar!/SONG2.MOD", "music", None)
        self.put("T/loose/OTHER.MOD", "music", None)
        self.put("T/pack.rar!/OWN.MOD", "music", "own")
        analysis = self.analysis()
        self.assertEqual(dict(analysis.reachable), {"music": 2})
        self.assertEqual(dict(analysis.alone), {"music": 1})

    def test_the_documents_need_no_marking_for_this(self):
        self.put("T/pack.rar!/README", "document", None)
        self.put("T/pack.rar!/SONG.MOD", "music", None)
        self.assertEqual(dict(self.analysis().reachable), {"music": 1})

    def test_unsettled_contents_are_grouped_by_where_they_lie_biggest_first(self):
        for index in range(3):
            self.put(f"T/big.rar!/S{index}.MOD", "music", None)
        self.put("T/big.rar!/PIC.PCX", "image", None)
        self.put("T/small/ONE.MOD", "music", None)
        where = self.analysis().where
        self.assertEqual([(label, count) for label, count, _ in where], [("T/big.rar", 4), ("T/small/", 1)])
        self.assertEqual(where[0][2].most_common(1), [("music", 3)])

    def test_a_content_is_counted_once_where_it_first_lies(self):
        self.put("T/a.rar!/S.MOD", "music", None, paths=("T/b.rar!/S.MOD",))
        where = self.analysis().where
        self.assertEqual([(label, count) for label, count, _ in where], [("T/a.rar", 1)])


class Collisions(CatalogCase):
    def test_different_contents_with_the_same_name_are_counted_by_group(self):
        self.put("T/a/INTRO.MOD", "music", None, data="one")
        self.put("T/b/INTRO.MOD", "music", None, data="two")
        self.put("T/c/intro.mod", "music", None, data="three")
        self.put("T/a/OTHER.MOD", "music", None)
        names = self.analysis().collisions["music"]
        self.assertEqual(names, [("INTRO.MOD", 3)])

    def test_one_content_in_two_places_is_no_collision(self):
        self.put("T/a/SAME.MOD", "music", None, paths=("T/b/SAME.MOD",))
        self.assertEqual(self.analysis().collisions.get("music", []), [])


class Report(CatalogCase):
    def test_the_report_shows_the_grid_the_reach_and_the_places(self):
        self.put("T/pack.rar!/FILE_ID.DIZ", "document", None)
        self.put("T/pack.rar!/SONG.MOD", "music", None)
        self.put("T/loose/OTHER.MOD", "music", "own")
        self.put("T/lonely.rar!/X.MOD", "music", None)
        text = format_report(self.analysis(), top=5)
        for expected in ("music", "unknown", "own", "credit documents", "could be settled", "T/lonely.rar", "places"):
            self.assertIn(expected, text)

    def test_an_empty_catalog_does_not_fail(self):
        self.assertIn("0 contents", format_report(self.analysis(), top=5))


if __name__ == "__main__":
    unittest.main()
