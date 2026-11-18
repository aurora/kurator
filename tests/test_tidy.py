import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.config import Config, load_config
from kurator.db import connect
from kurator.tidy import (
    anchor_of, clear_exceptions, compile_rules, confirm_hits, exception_count, find_hits, glob_regex, placed_count, reject_hits,
    remove_placement, undo_rule,
)


def rules_of(*pairs):
    return compile_rules([{"pattern": p, "category": c} for p, c in pairs])


class Glob(unittest.TestCase):
    def matches(self, pattern, path):
        return bool(glob_regex(pattern).fullmatch(path))

    def test_two_stars_cross_folders_and_archives_one_star_does_not(self):
        self.assertTrue(self.matches("FDOS/**", "FDOS/BIN/FORMAT.EXE"))
        self.assertTrue(self.matches("FDOS/**", "FDOS/HELP.ZIP!/DE/X.TXT"))
        self.assertTrue(self.matches("FDOS/*.TXT", "FDOS/A.TXT"))
        self.assertFalse(self.matches("FDOS/*.TXT", "FDOS/SUB/A.TXT"))
        self.assertFalse(self.matches("FDOS/*", "FDOS/PACK.ZIP!/A.TXT"))
        self.assertTrue(self.matches("**/README.TXT", "A/B/README.TXT"))

    def test_a_star_may_match_a_bang_in_a_name_but_not_the_start_of_an_archive(self):
        self.assertTrue(self.matches("FDOS/*.RAR", "FDOS/!FONTS.RAR"))
        self.assertTrue(self.matches("FDOS/?FONTS.RAR", "FDOS/!FONTS.RAR"))
        self.assertFalse(self.matches("FDOS/*", "FDOS/!PACK.RAR!/A.TXT"))
        self.assertFalse(self.matches("FDOS/*/A.TXT", "FDOS/!PACK.RAR!/A.TXT"))
        self.assertTrue(self.matches("FDOS/**/A.TXT", "FDOS/!PACK.RAR!/A.TXT"))

    def test_case_does_not_matter_and_other_signs_are_literal(self):
        self.assertTrue(self.matches("fdos/**", "FDOS/Bin/x.exe"))
        self.assertTrue(self.matches("A+B/x.c?", "a+b/X.CC"))
        self.assertFalse(self.matches("a.b/**", "aXb/x"))

    def test_the_whole_path_must_match(self):
        self.assertFalse(self.matches("FDOS", "FDOS/BIN"))
        self.assertFalse(self.matches("BIN/**", "FDOS/BIN/X"))

    def test_the_anchor_is_the_fixed_part_before_the_first_wildcard(self):
        self.assertEqual(anchor_of("FDOS/**"), "FDOS/")
        self.assertEqual(anchor_of("T/**/x"), "T/")
        self.assertEqual(anchor_of("a/b*"), "a/")
        self.assertEqual(anchor_of("*.TXT"), "")
        self.assertEqual(anchor_of("A/B/C.TXT"), "A/B/")


class RuleSettings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    def test_rules_are_read_in_order(self):
        config = self.load('[[tidy.rules]]\npattern = "FDOS/**"\ncategory = "System/FreeDOS"\n'
                           '[[tidy.rules]]\npattern = "X/**"\ncategory = "Other"\n')
        self.assertEqual([r["pattern"] for r in config.tidy_rules], ["FDOS/**", "X/**"])
        self.assertEqual(Config().tidy_rules, [])

    def test_mistakes_are_errors_when_loading(self):
        for body in (
            'pattern = "x"\n', 'category = "x"\n', 'pattern = ""\ncategory = "x"\n', 'pattern = "x"\ncategory = ""\n',
            'pattern = "x"\ncategory = "../out"\n', 'pattern = "x"\ncategory = "/abs"\n',
            'pattern = "x"\ncategory = "a/../b"\n', 'pattern = 3\ncategory = "x"\n',
        ):
            with self.assertRaises(ValueError, msg=body):
                self.load("[[tidy.rules]]\n" + body)

    def test_a_rule_that_is_not_a_table_is_an_error(self):
        with self.assertRaises(ValueError):
            self.load('[tidy]\nrules = ["FDOS/**"]\n')


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)

    def put(self, path, kind="executable", data=None, paths=()):
        digest = hashlib.sha256((data or path).encode()).hexdigest()
        self.conn.execute("INSERT OR IGNORE INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, 10, 0, kind))
        for place in (path, *paths):
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", place, place.rsplit("!", 1)[-1].rsplit("/", 1)[-1], None, 0, 0),
            )
        return digest

    def hits(self, *pairs):
        return find_hits(self.conn, rules_of(*pairs))

    def placement(self, digest):
        return self.conn.execute("SELECT folder, rel, basis FROM placement WHERE hash=?", (digest,)).fetchone()


class Hits(CatalogCase):
    def test_a_rule_finds_the_contents_whose_path_matches(self):
        inside = self.put("FDOS/BIN/FORMAT.EXE")
        self.put("OTHER/X.EXE")
        (hit,) = self.hits(("FDOS/**", "System/FreeDOS"))[0]
        self.assertEqual((hit.hash, hit.rel), (inside, "BIN/FORMAT.EXE"))

    def test_an_archive_stays_a_folder_named_with_its_bang(self):
        self.put("FDOS/HELP.ZIP!/DE/X.TXT", "document")
        (hit,) = self.hits(("FDOS/**", "System/FreeDOS"))[0]
        self.assertEqual(hit.rel, "HELP.ZIP!/DE/X.TXT")

    def test_the_archive_file_and_the_folder_of_its_members_do_not_clash(self):
        self.put("FDOS/!PACK.RAR", "archive", data="the archive")
        self.put("FDOS/!PACK.RAR!/A.TXT", "document", data="member")
        rels = sorted(h.rel for h in self.hits(("FDOS/**", "System"))[0])
        self.assertEqual(rels, ["!PACK.RAR", "!PACK.RAR!/A.TXT"])

    def test_a_content_is_one_hit_and_its_first_matching_place_decides(self):
        digest = self.put("B/X.EXE", paths=("A/X.EXE", "A/SUB/X.EXE"))
        hits = self.hits(("A/**", "Cat"))[0]
        self.assertEqual([(h.hash, h.rel) for h in hits], [(digest, "SUB/X.EXE")])

    def test_the_first_rule_wins_when_two_match(self):
        digest = self.put("A/B/X.EXE")
        first, second = self.hits(("A/**", "First"), ("A/B/**", "Second"))
        self.assertEqual([h.hash for h in first], [digest])
        self.assertEqual(second, [])

    def test_damaged_contents_and_placed_and_rejected_ones_are_not_hits(self):
        bad = self.put("A/BAD.EXE", "damaged")
        placed = self.put("A/PLACED.EXE")
        rejected = self.put("A/REJECTED.EXE")
        open_one = self.put("A/OPEN.EXE")
        self.conn.execute("INSERT INTO placement VALUES (?,?,?,?,?)", (placed, "Else", "P.EXE", "owner", "x"))
        self.conn.execute("INSERT INTO tidy_exception VALUES (?,?)", ("A/**", rejected))
        found = [h.hash for h in self.hits(("A/**", "Cat"))[0]]
        self.assertEqual(found, [open_one])
        self.assertNotIn(bad, found)

    def test_hits_come_in_a_fixed_order_with_their_kind(self):
        self.put("A/Z.MOD", "music")
        self.put("A/B.MOD", "music")
        hits = self.hits(("A/**", "Cat"))[0]
        self.assertEqual([h.rel for h in hits], ["B.MOD", "Z.MOD"])
        self.assertEqual(hits[0].kind, "music")


class Confirm(CatalogCase):
    def setUp(self):
        super().setUp()
        self.rules = rules_of(("FDOS/**", "System/FreeDOS"))
        self.a = self.put("FDOS/BIN/A.EXE")
        self.b = self.put("FDOS/B.TXT", "document")

    def test_confirming_places_the_chosen_contents_in_the_category(self):
        self.assertEqual(confirm_hits(self.conn, self.rules[0], [self.a]), (1, 0))
        row = self.placement(self.a)
        self.assertEqual((row["folder"], row["rel"]), ("System/FreeDOS", "BIN/A.EXE"))
        self.assertIn("FDOS/**", row["basis"])
        self.assertIsNone(self.placement(self.b))

    def test_a_placed_content_leaves_the_list(self):
        confirm_hits(self.conn, self.rules[0], [self.a, self.b])
        self.assertEqual(find_hits(self.conn, self.rules)[0], [])

    def test_contents_that_are_not_hits_are_skipped_never_placed(self):
        other = self.put("ELSEWHERE/X.EXE")
        self.assertEqual(confirm_hits(self.conn, self.rules[0], [self.a, other]), (1, 1))
        self.assertIsNone(self.placement(other))

    def test_rejecting_keeps_a_content_out_and_clearing_brings_it_back(self):
        reject_hits(self.conn, self.rules[0], [self.a])
        self.assertEqual([h.hash for h in find_hits(self.conn, self.rules)[0]], [self.b])
        clear_exceptions(self.conn, self.rules[0])
        self.assertEqual(len(find_hits(self.conn, self.rules)[0]), 2)

    def test_a_placement_can_be_taken_back(self):
        confirm_hits(self.conn, self.rules[0], [self.a])
        remove_placement(self.conn, self.a)
        self.assertIsNone(self.placement(self.a))
        self.assertEqual(len(find_hits(self.conn, self.rules)[0]), 2)

    def test_odd_paths_cannot_leave_the_category(self):
        evil = self.put("FDOS/../../evil/X.EXE")
        confirm_hits(self.conn, self.rules[0], [evil])
        rel = self.placement(evil)["rel"]
        self.assertNotIn("..", rel.split("/"))

    def test_undo_takes_back_only_the_placements_of_that_rule(self):
        other = rules_of(("OTHER/**", "Elsewhere"))[0]
        c = self.put("OTHER/C.EXE")
        confirm_hits(self.conn, self.rules[0], [self.a])
        confirm_hits(self.conn, other, [c])
        self.assertEqual((placed_count(self.conn, self.rules[0]), placed_count(self.conn, other)), (1, 1))
        self.assertEqual(undo_rule(self.conn, self.rules[0]), 1)
        self.assertEqual((placed_count(self.conn, self.rules[0]), placed_count(self.conn, other)), (0, 1))

    def test_rejected_contents_are_counted_per_rule(self):
        reject_hits(self.conn, self.rules[0], [self.a, self.b])
        self.assertEqual(exception_count(self.conn, self.rules[0]), 2)
        self.assertEqual(exception_count(self.conn, rules_of(("X/**", "X"))[0]), 0)

    def test_placements_and_exceptions_are_not_derived_data(self):
        from kurator.db import DERIVED_TABLES

        self.assertFalse({"placement", "tidy_exception"} & set(DERIVED_TABLES))


class CommandLine(CatalogCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.config = self.root / "kurator.toml"
        self.config.write_text('[[tidy.rules]]\npattern = "FDOS/**"\ncategory = "System/FreeDOS"\n', encoding="utf-8")
        self.a = self.put("FDOS/BIN/A.EXE", "executable", data="a")
        self.put("OTHER/B.EXE", "executable", data="b")
        self.conn.commit()

    def run_cli(self, *args):
        import contextlib
        import io

        from kurator.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--workspace", str(self.conn_dir()), "--config", str(self.config), "tidy", *args])
        return code, out.getvalue()

    def conn_dir(self):
        return Path(self._tmp.name)

    def test_rules_show_the_hits_and_where_they_would_go(self):
        code, text = self.run_cli("rules")
        self.assertEqual(code, 0)
        self.assertIn("1  FDOS/**  ->  System/FreeDOS: 1 open", text)
        self.assertIn("FDOS/BIN/A.EXE  ->  System/FreeDOS/BIN/A.EXE", text)
        self.assertIn("0 contents are placed", text)

    def test_confirm_places_the_hits_and_undo_takes_them_back(self):
        self.assertEqual(self.run_cli("confirm", "1")[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM placement").fetchone()[0], 1)
        self.assertIn("0 open", self.run_cli("rules")[1])
        self.assertIn("took back 1", self.run_cli("undo", "1")[1])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM placement").fetchone()[0], 0)

    def test_a_wrong_number_or_no_rules_is_said_plainly(self):
        self.assertEqual(self.run_cli("confirm", "7")[0], 1)
        self.assertEqual(self.run_cli("confirm")[0], 1)
        self.config.write_text("", encoding="utf-8")
        self.assertIn("No rules yet", self.run_cli("rules")[1])


if __name__ == "__main__":
    unittest.main()
