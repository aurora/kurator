"""The project export as one repository (ADR-0029)."""

import contextlib
import io
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kurator.cli import main
from kurator.config import Config
from kurator.monorepo import write_monorepo
from kurator.projecthistory import build_project
from test_projecthistory import IDENTITY, ProjectCase, git


class MonoCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.config = Config(sensitive_patterns=["/PRIVATE/"], export_author=IDENTITY)
        self.out = Path(self._tmp.name) / "out"

    def library_and_game(self):
        """LIB has two versions, of January and February 1995. GAME of March was built with the first."""
        lib1 = self.unit("T/A.RAR!/G/LIB.PAS", "unit lib; { 1 }\r\n")
        lib2 = self.unit("T/A.RAR!/G/LIB2/LIB.PAS", "unit lib; { 2 }\r\n")
        self.lineage("LIB", [lib1, lib2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        game = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses lib, own;\r\n", uses=["LIB", "OWN"])
        self.unit("T/A.RAR!/G/OWN.PAS", "unit own;\r\n")
        self.program("T/B.RAR!/H/OTHER.PAS", "program other; uses lib;\r\n", uses=["LIB"])
        self.lineage("GAME", [game], ["1995-03-01T00:00:00"])
        return lib1, lib2

    def write(self, *names, out=None):
        histories = [build_project(self.conn, self.config, self.ws, n) for n in names or ("GAME",)]
        return write_monorepo(self.conn, self.config, self.ws, histories, out or self.out)

    def subjects(self, repo):
        return git(repo, "log", "--reverse", "--format=%s", "main").splitlines()

    def touched(self, repo):
        """The folders each commit changes, oldest first."""
        found = []
        for sha in git(repo, "rev-list", "--reverse", "main").split():
            names = git(repo, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", sha).splitlines()
            found.append(sorted({name.rsplit("/", 1)[0] for name in names}))
        return found


class Layout(MonoCase):
    def test_one_repository_with_a_folder_per_history(self):
        self.library_and_game()
        repo = self.write()["repository"]
        self.assertEqual(repo, self.out / "monorepo")
        self.assertEqual(git(repo, "branch", "--format=%(refname:short)").split(), ["main"])
        self.assertEqual(git(repo, "ls-tree", "-r", "--name-only", "main").split(), [
            "libraries/LIB/main/LIB.PAS", "projects/GAME/main/DEPENDENCIES.TXT", "projects/GAME/main/GAME.PAS",
            "projects/GAME/main/OWN.PAS",
        ])
        self.assertEqual(git(repo, "show", "main:libraries/LIB/main/LIB.PAS"), "unit lib; { 2 }\n")

    def test_each_commit_changes_one_folder_and_its_subject_begins_with_it(self):
        self.library_and_game()
        repo = self.write()["repository"]
        folders = self.touched(repo)
        self.assertEqual(folders, [["libraries/LIB/main"], ["libraries/LIB/main"], ["projects/GAME/main"]])
        for (folder,), subject in zip(folders, self.subjects(repo)):
            self.assertTrue(subject.startswith(folder + ": "), subject)

    def test_variants_lie_beside_main_and_not_in_branches(self):
        a = self.program("T/A.RAR!/G/GAME.PAS", "program game; { a }\r\n")
        b = [self.program("T/B.RAR!/G/GAME.PAS", f"program game; {{ b{i} }}\r\n") for i in range(2)]
        self.lineage("GAME", [a], ["1995-01-15T00:00:00"])
        self.lineage("GAME", b, ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        repo = self.write()["repository"]
        self.assertEqual(self.touched(repo), [["projects/GAME/main"], ["projects/GAME/variant-1"], ["projects/GAME/main"]])
        self.assertEqual(git(repo, "show", "main:projects/GAME/variant-1/GAME.PAS"), "program game; { a }\n")

    def test_a_file_that_drops_out_leaves_only_its_own_folder(self):
        p1 = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses own;\r\n", uses=["OWN"])
        self.unit("T/A.RAR!/G/OWN.PAS", "unit own;\r\n")
        p2 = self.program("T/B.RAR!/G/GAME.PAS", "program game;\r\n")
        tool = self.program("T/C.RAR!/T/TOOL.PAS", "program tool;\r\n")
        self.lineage("GAME", [p1, p2], ["1995-01-01T00:00:00", "1995-03-01T00:00:00"])
        self.lineage("TOOL", [tool], ["1995-02-01T00:00:00"])
        repo = self.write("GAME", "TOOL")["repository"]
        self.assertEqual(git(repo, "ls-tree", "-r", "--name-only", "main").split(), [
            "projects/GAME/main/DEPENDENCIES.TXT", "projects/GAME/main/GAME.PAS",
            "projects/TOOL/main/DEPENDENCIES.TXT", "projects/TOOL/main/TOOL.PAS",
        ])


class Order(MonoCase):
    def test_histories_are_merged_by_date(self):
        self.library_and_game()
        dates = git(self.write()["repository"], "log", "--reverse", "--format=%ad", "--date=format:%Y-%m", "main").split()
        self.assertEqual(dates, ["1995-01", "1995-02", "1995-03"])

    def test_a_history_keeps_its_own_order_whatever_its_dates_say(self):
        versions = [self.program("T/A.RAR!/G/GAME.PAS", f"program game; {{ {i} }}\r\n") for i in (1, 2)]
        self.lineage("GAME", versions, ["1995-05-01T00:00:00", "1995-01-01T00:00:00"])
        tool = self.program("T/C.RAR!/T/TOOL.PAS", "program tool;\r\n")
        self.lineage("TOOL", [tool], ["1995-03-01T00:00:00"])
        subjects = self.subjects(self.write("GAME", "TOOL")["repository"])
        self.assertEqual([s.split("/")[1] + s[-6:] for s in subjects], ["TOOL1 of 1", "GAME1 of 2", "GAME2 of 2"])

    def test_at_the_same_date_libraries_come_first_then_folders_by_name(self):
        lib = self.unit("T/A.RAR!/G/ZLIB.PAS", "unit zlib;\r\n")
        self.lineage("ZLIB", [lib], ["1995-01-01T00:00:00"])
        for name in ("BETA", "ALPHA"):
            p = self.program(f"T/A.RAR!/G/{name}.PAS", f"program {name.lower()}; uses zlib;\r\n", uses=["ZLIB"])
            self.lineage(name, [p], ["1995-01-01T00:00:00"])
        subjects = self.subjects(self.write("BETA", "ALPHA")["repository"])
        self.assertEqual([s.split(":")[0] for s in subjects],
                         ["libraries/ZLIB/main", "projects/ALPHA/main", "projects/BETA/main"])


class Dependencies(MonoCase):
    def test_a_library_is_named_by_folder_version_and_original_without_a_commit(self):
        lib1, _ = self.library_and_game()
        text = git(self.write()["repository"], "show", "main:projects/GAME/main/DEPENDENCIES.TXT")
        self.assertIn(f"  libraries/LIB/main  {lib1}  version 1 of 2\n", text)
        self.assertIsNone(re.search(r"commit [0-9a-f]{40}", text))


class Safety(MonoCase):
    def test_the_same_catalog_gives_the_same_hashes(self):
        self.library_and_game()
        first = self.write(out=Path(self._tmp.name) / "one")["repository"]
        second = self.write(out=Path(self._tmp.name) / "two")["repository"]
        self.assertEqual(git(first, "rev-parse", "main"), git(second, "rev-parse", "main"))

    def test_an_existing_directory_is_never_changed(self):
        self.library_and_game()
        (self.out / "monorepo").mkdir(parents=True)
        (self.out / "monorepo" / "keep").write_text("x")
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual([p.name for p in (self.out / "monorepo").iterdir()], ["keep"])

    def test_without_an_identity_nothing_is_written(self):
        self.library_and_game()
        self.config = Config()
        with self.assertRaises(ValueError):
            self.write()
        self.assertFalse(self.out.exists())

    def test_two_names_that_would_share_a_folder_are_refused(self):
        for index, name in enumerate(("A B", "A_B")):
            p = self.program(f"T/{index}.RAR!/G/P{index}.PAS", f"program p{index};\r\n")
            self.lineage(name, [p], ["1995-01-01T00:00:00"])
        with self.assertRaises(ValueError):
            self.write("A B", "A_B")
        self.assertFalse((self.out / "monorepo").exists())


class Command(MonoCase):
    def run_command(self, *args):
        config = Path(self._tmp.name) / "kurator.toml"
        config.write_text(f'[export]\nauthor = "{IDENTITY}"\n', encoding="utf-8")
        self.conn.commit()
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            status = main(["--workspace", str(self.ws), "--config", str(config), "export-git", *args, "--out", str(self.out)])
        return status, shown.getvalue()

    def test_the_layout_is_chosen_per_export(self):
        self.library_and_game()
        status, shown = self.run_command("GAME", "--project", "--layout", "mono")
        self.assertEqual(status, 0, shown)
        self.assertIn("3 commits", shown)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["monorepo"])

    def test_a_layout_needs_a_project_export(self):
        self.library_and_game()
        status, shown = self.run_command("GAME", "--layout", "mono")
        self.assertEqual(status, 1)
        self.assertIn("--project", shown)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
