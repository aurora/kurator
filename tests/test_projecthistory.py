import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.cli import main
from kurator.config import Config
from kurator.db import connect
from kurator.projecthistory import build_project, format_project
from kurator.scan import blob_path

CONFIG = Config(sensitive_patterns=["/PRIVATE/"])


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)
        self.families = 0

    def content(self, path, text, authorship="own", kind="source", decl=None, uses=(), date=None):
        data = text.encode("cp437")
        digest = hashlib.sha256(data).hexdigest()
        target = blob_path(self.ws, digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, authorship, proposal) VALUES (?,?,?,?,?,?)",
            (digest, len(data), 0, kind, authorship, authorship),
        )
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", path, path.rsplit("/", 1)[-1], date, int(bool(date)), 0),
        )
        if decl:
            self.conn.execute(
                "INSERT OR IGNORE INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)",
                (digest, decl, path.rsplit("/", 1)[-1].rsplit(".", 1)[0].upper(), json.dumps(list(uses))),
            )
        return digest

    def lineage(self, name, hashes, dates):
        self.families += 1
        self.conn.execute("INSERT INTO family(id, name, lineage, language) VALUES (?,?,?,?)", (self.families, name, self.families, "pascal"))
        for seq, (digest, date) in enumerate(zip(hashes, dates), 1):
            self.conn.execute(
                "INSERT INTO family_member(family_id, hash, seq, best_date, date_ok, date_source) VALUES (?,?,?,?,?,?)",
                (self.families, digest, seq, date, 1, "file"),
            )

    def program(self, path, text, uses=(), **kwargs):
        return self.content(path, text, decl="program", uses=uses, **kwargs)

    def unit(self, path, text, **kwargs):
        return self.content(path, text, decl="unit", **kwargs)

    def build(self, name="GAME"):
        return build_project(self.conn, CONFIG, self.ws, name)

    def main(self, name="GAME"):
        return self.build(name).branches["main"]


class Snapshots(ProjectCase):
    def two_versions(self):
        p1 = self.program("T/A.RAR!/GAME/GAME.PAS", "program game; uses lib;\r\n", uses=["LIB"])
        u1 = self.unit("T/A.RAR!/GAME/LIB.PAS", "unit lib; { 1 }\r\n")
        p2 = self.program("T/A.RAR!/GAME/GAME2.BAK", "program game; uses lib; { 2 }\r\n", uses=["LIB"])
        u2 = self.unit("T/A.RAR!/GAME/LIB2/LIB.PAS", "unit lib; { 2 }\r\n")  # not beside the program
        self.lineage("GAME", [p1, p2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        return p1, p2, u1, u2

    def test_a_commit_holds_the_program_and_what_it_uses(self):
        p1, _, u1, _ = self.two_versions()
        first = self.main()[0]
        self.assertEqual(first.tree, {"GAME.PAS": p1, "LIB.PAS": u1})
        self.assertEqual([c.number for c in self.main()], [1, 2])

    def test_the_program_file_has_the_name_of_its_lineage_in_every_commit(self):
        self.two_versions()
        names = [sorted(c.tree) for c in self.main()]
        self.assertTrue(all("GAME.PAS" in n for n in names), names)

    def test_changes_are_the_difference_to_the_commit_before(self):
        p1, p2, u1, _ = self.two_versions()
        first, second = self.main()
        self.assertEqual(first.changes, [("added", "GAME.PAS"), ("added", "LIB.PAS")])
        self.assertEqual(second.tree["GAME.PAS"], p2)
        self.assertIn(("changed", "GAME.PAS"), second.changes)

    def test_other_files_in_the_folder_do_not_come_along(self):
        self.two_versions()
        self.content("T/A.RAR!/GAME/NOTES.TXT", "unrelated\r\n", kind="text")
        self.content("T/A.RAR!/GAME/OTHER.PAS", "program other;\r\n", decl="program")
        self.assertEqual(sorted(self.main()[0].tree), ["GAME.PAS", "LIB.PAS"])

    def test_paths_do_not_depend_on_the_archive_a_version_was_found_in(self):
        p1 = self.program("T/A.RAR!/GAME/GAME.PAS", "program game; uses lib;\r\n", uses=["LIB"])
        self.unit("T/A.RAR!/GAME/LIB.PAS", "unit lib;\r\n")
        p2 = self.program("T/B.RAR!/OTHER/FOLDER/GAME.PAS", "program game; uses lib; { 2 }\r\n", uses=["LIB"])
        self.unit("T/B.RAR!/OTHER/FOLDER/LIB.PAS", "unit lib;\r\n")
        self.lineage("GAME", [p1, p2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        first, second = self.main()
        self.assertEqual(sorted(first.tree), sorted(second.tree))
        self.assertEqual([how for how, _ in second.changes], ["changed"])

    def test_a_version_found_in_several_places_takes_the_one_with_the_fewest_gaps(self):
        text = "program game; uses lib;\r\n"
        p = self.program("T/A.RAR!/BARE/GAME.PAS", text, uses=["LIB"])
        self.content("T/B.RAR!/FULL/GAME.PAS", text, decl="program", uses=["LIB"])
        self.unit("T/B.RAR!/FULL/LIB.PAS", "unit lib;\r\n")
        self.unit("T/C.RAR!/ELSE/LIB.PAS", "unit lib; { another version }\r\n")  # from BARE, two versions: ambiguous
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        commit = self.main()[0]
        self.assertIn("FULL", commit.place)
        self.assertEqual(commit.gaps, [])
        self.assertIn("LIB.PAS", commit.tree)


class LeftOut(ProjectCase):
    def test_a_missing_unit_is_a_gap_and_the_commit_is_still_made(self):
        p = self.program("T/A.RAR!/GAME/GAME.PAS", "program game; uses gone;\r\n", uses=["GONE"])
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        commit = self.main()[0]
        self.assertEqual(commit.gaps, ["missing unit: GONE"])
        self.assertEqual(sorted(commit.tree), ["GAME.PAS"])

    def test_third_party_sensitive_and_non_source_files_are_counted_and_left_out(self):
        p = self.program("T/A.RAR!/GAME/GAME.PAS", "program game; uses a, b, c;\r\n", uses=["A", "B", "C"])
        self.unit("T/A.RAR!/GAME/A.PAS", "unit a;\r\n", authorship="third_party")
        self.unit("T/A.RAR!/GAME/B.PAS", "unit b;\r\n", authorship=None)
        self.unit("T/A.RAR!/GAME/C.PAS", "unit c;\r\n", kind="text")
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        history = self.build()
        self.assertEqual(sorted(history.branches["main"][0].tree), ["GAME.PAS"])
        self.assertEqual({k: len(v) for k, v in history.skipped.items()},
                         {"third-party code": 1, "no authorship": 1, "not source text": 1})

    def test_a_program_that_is_not_exportable_makes_no_commit(self):
        p = self.program("T/A.RAR!/GAME/GAME.PAS", "program game;\r\n", authorship="third_party")
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        history = self.build()
        self.assertEqual(history.branches, {})
        self.assertIn("nothing to export", format_project(history))

    def test_a_name_that_is_not_a_program_is_an_error(self):
        u = self.unit("T/A.RAR!/GAME/LIB.PAS", "unit lib;\r\n")
        self.lineage("LIB", [u], ["1995-01-01T00:00:00"])
        with self.assertRaises(ValueError):
            self.build("LIB")
        with self.assertRaises(ValueError):
            self.build("NOPE")


class Branches(ProjectCase):
    def test_the_longest_lineage_is_main_and_the_others_are_variants(self):
        a = self.program("T/A.RAR!/G/GAME.PAS", "program game; { a }\r\n")
        b = [self.program(f"T/B.RAR!/G/GAME.PAS", f"program game; {{ b{i} }}\r\n") for i in range(2)]
        self.lineage("GAME", [a], ["1995-01-01T00:00:00"])
        self.lineage("GAME", b, ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        history = self.build()
        self.assertEqual({k: len(v) for k, v in history.branches.items()}, {"main": 2, "variant-1": 1})


class Command(ProjectCase):
    def test_the_dry_run_prints_the_commits_and_writing_is_refused_for_now(self):
        p = self.program("T/A.RAR!/GAME/GAME.PAS", "program game;\r\n")
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        self.conn.commit()
        out = Path(self._tmp.name) / "out"
        base = ["--workspace", str(self.ws), "--config", str(Path(self._tmp.name) / "none.toml")]
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(main([*base, "export-git", "GAME", "--project", "--dry-run"]), 0)
        self.assertIn("GAME: branch main, 1 commits", shown.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as refused:
            self.assertEqual(main([*base, "export-git", "GAME", "--project", "--out", str(out)]), 1)
        self.assertIn("not implemented", refused.getvalue())
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
