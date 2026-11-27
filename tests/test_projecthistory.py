import hashlib
import re
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.cli import main
from kurator.config import Config
from kurator.db import connect
from kurator.projecthistory import build_project, dependencies_text, format_project
from kurator.projectwrite import _safe_path, write_projects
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


class Dependencies(ProjectCase):
    def two_programs(self):
        """Two programs use LIB, only the first uses ONLY. LIB has two versions in one lineage."""
        lib1 = self.unit("T/A.RAR!/G/LIB.PAS", "unit lib; { 1 }\r\n")
        lib2 = self.unit("T/A.RAR!/G/LIB2/LIB.PAS", "unit lib; { 2 }\r\n")
        self.lineage("LIB", [lib1, lib2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        only = self.unit("T/A.RAR!/G/ONLY.PAS", "unit only;\r\n")
        game = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses lib, only, crt;\r\n", uses=["LIB", "ONLY", "CRT"])
        other = self.program("T/B.RAR!/H/OTHER.PAS", "program other; uses lib;\r\n", uses=["LIB"])
        self.unit("T/B.RAR!/H/LIB.PAS", "unit lib; { 1 }\r\n")
        self.lineage("GAME", [game], ["1995-03-01T00:00:00"])
        self.lineage("OTHER", [other], ["1995-03-01T00:00:00"])
        return lib1, lib2, only

    def test_a_library_is_referred_to_and_not_copied(self):
        lib1, lib2, only = self.two_programs()
        history = self.build("GAME")
        commit = history.branches["main"][0]
        self.assertEqual(sorted(commit.tree), ["GAME.PAS", "ONLY.PAS"])  # LIB is not in the tree, ONLY is
        (library,) = [d for d in commit.dependencies if d.kind == "library"]
        self.assertEqual((library.name, library.hash), ("LIB", lib1))
        self.assertEqual(library.detail, "main, version 1 of 2")
        self.assertEqual(list(history.libraries), ["LIB"])
        self.assertEqual([c.digest for c in history.libraries["LIB"].branches["main"]], [lib1, lib2])

    def test_a_library_holds_the_lineages_of_the_unit_and_no_program_of_the_same_name(self):
        lib1, lib2, _ = self.two_programs()
        programs = [self.program(f"T/C{i}.RAR!/P/LIB.PAS", f"program lib; {{ {i} }}\r\n") for i in range(3)]
        self.lineage("LIB", programs, ["1995-01-01T00:00:00"] * 3)  # longer than the unit: it would be `main`
        library = self.build("GAME").libraries["LIB"]
        self.assertEqual(list(library.branches), ["main"])
        self.assertEqual([c.digest for c in library.branches["main"]], [lib1, lib2])

    def test_standard_units_third_party_and_what_is_not_found_are_listed(self):
        self.program("T/A.RAR!/G/GAME.PAS", "program game; uses crt, ext, gone;\r\n", uses=["CRT", "EXT", "GONE"])
        ext = self.unit("T/A.RAR!/G/EXT.PAS", "unit ext;\r\n", authorship="third_party")
        self.lineage("GAME", [self.conn.execute("SELECT hash FROM blob WHERE hash<>?", (ext,)).fetchone()[0]], ["1995-01-01T00:00:00"])
        commit = self.main()[0]
        kinds = {d.kind: d for d in commit.dependencies}
        self.assertEqual(kinds["standard"].name, "CRT")
        self.assertEqual((kinds["third-party"].name, kinds["third-party"].hash), ("EXT.PAS", ext))
        self.assertEqual(kinds["not found"].detail, "missing unit: GONE")

    def test_the_text_names_everything_that_is_not_in_the_tree(self):
        self.two_programs()
        commit = self.build("GAME").branches["main"][0]
        text = dependencies_text(commit)
        self.assertIn("Own libraries", text)
        self.assertIn("LIB  ", text)
        self.assertIn("main, version 1 of 2", text)
        self.assertIn("Standard units", text)
        self.assertNotIn("ONLY", text)

    def test_a_program_with_nothing_besides_its_tree_says_so(self):
        p = self.program("T/A.RAR!/G/GAME.PAS", "program game;\r\n")
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        self.assertIn("Nothing besides the files in this tree.", dependencies_text(self.main()[0]))

    def test_a_unit_that_is_a_library_but_not_exportable_is_not_referred_to(self):
        lib = self.unit("T/A.RAR!/G/LIB.PAS", "unit lib;\r\n", authorship="third_party")
        self.lineage("LIB", [lib], ["1995-01-01T00:00:00"])
        game = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses lib;\r\n", uses=["LIB"])
        other = self.program("T/B.RAR!/H/OTHER.PAS", "program other; uses lib;\r\n", uses=["LIB"])
        self.lineage("GAME", [game], ["1995-03-01T00:00:00"])
        history = self.build("GAME")
        self.assertEqual(history.libraries, {})
        self.assertEqual([d.kind for d in history.branches["main"][0].dependencies], ["third-party"])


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


class Headerless(ProjectCase):
    MARK = "Header: none (taken as a program because it has a uses clause)"

    def two_versions(self):
        """The first version has no `program` line, the second has one."""
        p1 = self.headerless("T/A.RAR!/G/GAME.PAS", "uses crt; begin end.\r\n", uses=["CRT"])
        p2 = self.program("T/B.RAR!/G/GAME.PAS", "program game; uses crt; begin end.\r\n", uses=["CRT"])
        self.lineage("GAME", [p1, p2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])

    def headerless(self, path, text, **kwargs):
        digest = self.content(path, text, decl="program", **kwargs)
        self.conn.execute("UPDATE pascal_module SET decl_kind=NULL WHERE hash=?", (digest,))
        return digest

    def test_a_version_without_a_header_is_marked_in_the_dry_run(self):
        self.two_versions()
        first, second = self.main()
        self.assertEqual((first.headerless, second.headerless), (True, False))
        lines = [line for line in format_project(self.build()).splitlines() if line.startswith("  version ")]
        self.assertIn("no header", lines[0])
        self.assertNotIn("no header", lines[1])

    def test_the_commit_message_says_so_in_a_line_of_its_own(self):
        self.two_versions()
        out = Path(self._tmp.name) / "out"
        config = Config(export_author=IDENTITY)
        repo = write_projects(self.conn, config, self.ws, [self.build()], out)["projects"]["GAME"]
        self.assertIn(self.MARK, git(repo, "log", "-1", "--format=%B", "main~1").splitlines())
        self.assertNotIn("Header:", git(repo, "log", "-1", "--format=%B", "main"))

    def test_a_lineage_is_a_project_only_if_its_newest_file_is_a_program(self):
        old = self.headerless("T/A.RAR!/G/LIB.PAS", "uses crt; { once }\r\n", uses=["CRT"])
        new = self.unit("T/B.RAR!/G/LIB.PAS", "unit lib;\r\n")
        self.lineage("LIB", [old, new], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        with self.assertRaises(ValueError):
            self.build("LIB")


class ChangedFiles(ProjectCase):
    APART = Config(library_min_programs=0, export_author="Jane Doe <jane@example.org>")  # LIB stays in the tree

    def two_versions(self):
        """GAME has two versions. Its unit LIB has three, the program saw the first and the third. LOOSE is in no lineage."""
        libs = [self.unit(f"T/{c}.RAR!/G/LIB.PAS", f"unit lib; {{ {c} }}\r\n") for c in "AXB"]  # the programs lie in A and B
        self.lineage("LIB", libs, ["1995-01-01T00:00:00", "1995-01-15T00:00:00", "1995-02-01T00:00:00"])
        self.unit("T/B.RAR!/G/LOOSE.PAS", "unit loose;\r\n")
        p1 = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses lib;\r\n", uses=["LIB"])
        p2 = self.program("T/B.RAR!/G/GAME.PAS", "program game; uses lib, loose;\r\n", uses=["LIB", "LOOSE"])
        self.lineage("GAME", [p1, p2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])

    def changed(self, text):
        return [" ".join(line.split()) for line in text.splitlines() if line.split()[:1] in (["added"], ["changed"], ["removed"])]

    def test_the_dry_run_names_the_version_of_each_changed_file(self):
        self.two_versions()
        history = build_project(self.conn, self.APART, self.ws, "GAME")
        self.assertEqual(self.changed(format_project(history)), [
            "added GAME.PAS (version 1 of 2)", "added LIB.PAS (version 1 of 3)",
            "changed GAME.PAS (version 2 of 2)", "changed LIB.PAS (version 3 of 3)", "added LOOSE.PAS",
        ])

    def test_the_commit_message_names_them_too(self):
        self.two_versions()
        history = build_project(self.conn, self.APART, self.ws, "GAME")
        repo = write_projects(self.conn, self.APART, self.ws, [history], Path(self._tmp.name) / "out")["projects"]["GAME"]
        self.assertEqual(self.changed(git(repo, "log", "-1", "--format=%B", "main")), [
            "changed GAME.PAS (version 2 of 2)", "changed LIB.PAS (version 3 of 3)", "added LOOSE.PAS",
        ])


class Branches(ProjectCase):
    def test_the_longest_lineage_is_main_and_the_others_are_variants(self):
        a = self.program("T/A.RAR!/G/GAME.PAS", "program game; { a }\r\n")
        b = [self.program(f"T/B.RAR!/G/GAME.PAS", f"program game; {{ b{i} }}\r\n") for i in range(2)]
        self.lineage("GAME", [a], ["1995-01-01T00:00:00"])
        self.lineage("GAME", b, ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        history = self.build()
        self.assertEqual({k: len(v) for k, v in history.branches.items()}, {"main": 2, "variant-1": 1})


IDENTITY = "Jane Doe <jane@example.org>"


def git(folder, *args):
    import subprocess
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)
    return done.stdout


class Writing(ProjectCase):
    def setUp(self):
        super().setUp()
        self.config = Config(sensitive_patterns=["/PRIVATE/"], export_author=IDENTITY)
        self.out = Path(self._tmp.name) / "out"

    def library_and_game(self):
        lib1 = self.unit("T/A.RAR!/G/LIB.PAS", "unit lib; { 1 }\r\n")
        lib2 = self.unit("T/A.RAR!/G/LIB2/LIB.PAS", "unit lib; { 2 }\r\n")
        self.lineage("LIB", [lib1, lib2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        game = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses lib, own;\r\n", uses=["LIB", "OWN"])
        self.unit("T/A.RAR!/G/OWN.PAS", "unit own;\r\n")
        other = self.program("T/B.RAR!/H/OTHER.PAS", "program other; uses lib;\r\n", uses=["LIB"])
        self.unit("T/B.RAR!/H/LIB.PAS", "unit lib; { 1 }\r\n")
        self.lineage("GAME", [game], ["1995-03-01T00:00:00"])
        self.lineage("OTHER", [other], ["1995-03-01T00:00:00"])
        return lib1, lib2

    def write(self, name="GAME", out=None):
        names = [name] if isinstance(name, str) else name
        histories = [build_project(self.conn, self.config, self.ws, n) for n in names]
        return write_projects(self.conn, self.config, self.ws, histories, out or self.out)

    def test_the_project_is_a_repository_with_the_tree_and_the_dependencies_file(self):
        self.library_and_game()
        done = self.write()
        repo = done["projects"]["GAME"]
        self.assertEqual(git(repo, "rev-list", "--count", "main").strip(), "1")
        self.assertEqual(sorted(git(repo, "ls-tree", "-r", "--name-only", "main").split()), ["DEPENDENCIES.TXT", "GAME.PAS", "OWN.PAS"])
        self.assertEqual(git(repo, "show", "main:GAME.PAS"), "program game; uses lib, own;\n")
        self.assertIn("Original-SHA256: ", git(repo, "log", "-1", "--format=%B"))

    def test_the_dependencies_name_the_commit_that_holds_the_library_version(self):
        lib1, _ = self.library_and_game()
        done = self.write()
        library = done["libraries"]["LIB"]
        deps = git(done["projects"]["GAME"], "show", "main:DEPENDENCIES.TXT")
        # the commit is found independently: by the original hash in the message of the library repository
        found = [
            h for h in git(library, "rev-list", "--all").split()
            if f"Original-SHA256: {lib1}" in git(library, "log", "-1", "--format=%B", h)
        ]
        self.assertEqual(len(found), 1)
        self.assertIn(f"commit {found[0]}", deps)
        self.assertEqual(git(library, "show", f"{found[0]}:LIB.PAS"), "unit lib; { 1 }\n")

    def test_the_same_catalog_gives_the_same_hashes(self):
        self.library_and_game()
        first = self.write(out=Path(self._tmp.name) / "one")
        second = self.write(out=Path(self._tmp.name) / "two")
        self.assertEqual(git(first["projects"]["GAME"], "rev-parse", "main"), git(second["projects"]["GAME"], "rev-parse", "main"))
        self.assertEqual(git(first["libraries"]["LIB"], "rev-parse", "main"), git(second["libraries"]["LIB"], "rev-parse", "main"))

    def test_a_later_commit_removes_a_file_that_dropped_out(self):
        p1 = self.program("T/A.RAR!/G/GAME.PAS", "program game; uses own;\r\n", uses=["OWN"])
        self.unit("T/A.RAR!/G/OWN.PAS", "unit own;\r\n")
        p2 = self.program("T/B.RAR!/G/GAME.PAS", "program game;\r\n")
        self.lineage("GAME", [p1, p2], ["1995-01-01T00:00:00", "1995-02-01T00:00:00"])
        repo = self.write()["projects"]["GAME"]
        self.assertEqual(git(repo, "ls-tree", "--name-only", "main~1").split(), ["DEPENDENCIES.TXT", "GAME.PAS", "OWN.PAS"])
        self.assertEqual(git(repo, "ls-tree", "--name-only", "main").split(), ["DEPENDENCIES.TXT", "GAME.PAS"])

    def test_a_library_that_several_projects_use_is_written_once(self):
        self.library_and_game()
        done = self.write(["GAME", "OTHER"])
        self.assertEqual(list(done["libraries"]), ["LIB"])
        a = git(done["projects"]["GAME"], "show", "main:DEPENDENCIES.TXT")
        b = git(done["projects"]["OTHER"], "show", "main:DEPENDENCIES.TXT")
        commit = lambda text: re.search(r"commit ([0-9a-f]{40})", text).group(1)
        self.assertEqual(commit(a), commit(b))  # both were built with version 1 of the library

    def test_an_existing_directory_is_never_changed_and_nothing_is_left_behind(self):
        self.library_and_game()
        (self.out / "projects" / "GAME").mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(list((self.out / "projects" / "GAME").iterdir()), [])
        self.assertFalse((self.out / "libraries").exists())

    def test_without_an_identity_nothing_is_written(self):
        self.library_and_game()
        self.config = Config()
        with self.assertRaises(ValueError):
            self.write()
        self.assertFalse(self.out.exists())

    def test_names_from_an_archive_are_made_safe(self):
        for path in ("../x", "a/../../b", "/abs", "A B/C:D"):
            safe = _safe_path(path, set())
            self.assertNotIn("..", safe.split("/"))
            self.assertFalse(safe.startswith("/"))
        self.assertEqual(_safe_path("A/B", {"A/B"}), "A/B.2")
        self.assertEqual(_safe_path("dependencies.txt", set()), "dependencies.txt.2")


class Command(ProjectCase):
    def test_the_dry_run_writes_nothing_and_without_it_the_repositories_are_written(self):
        p = self.program("T/A.RAR!/GAME/GAME.PAS", "program game;\r\n")
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        self.conn.commit()
        out = Path(self._tmp.name) / "out"
        config = Path(self._tmp.name) / "kurator.toml"
        config.write_text(f'[export]\nauthor = "{IDENTITY}"\n', encoding="utf-8")
        base = ["--workspace", str(self.ws), "--config", str(config)]
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(main([*base, "export-git", "GAME", "--project", "--dry-run", "--out", str(out)]), 0)
        self.assertIn("GAME: branch main, 1 commits", shown.getvalue())
        self.assertFalse(out.exists())
        with contextlib.redirect_stdout(io.StringIO()) as written:
            self.assertEqual(main([*base, "export-git", "GAME", "--project", "--out", str(out)]), 0)
        self.assertIn("GAME: wrote", written.getvalue())
        self.assertEqual(git(out / "projects" / "GAME", "rev-list", "--count", "main").strip(), "1")

    def test_a_project_with_nothing_to_export_does_not_stop_the_others(self):
        p = self.program("T/A.RAR!/GAME/GAME.PAS", "program game;\r\n")
        self.lineage("GAME", [p], ["1995-01-01T00:00:00"])
        f = self.program("T/B.RAR!/F/FOREIGN.PAS", "program foreign;\r\n", authorship="third_party")
        self.lineage("FOREIGN", [f], ["1995-01-01T00:00:00"])
        self.conn.commit()
        out = Path(self._tmp.name) / "out"
        config = Path(self._tmp.name) / "kurator.toml"
        config.write_text(f'[export]\nauthor = "{IDENTITY}"\n', encoding="utf-8")
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            status = main(["--workspace", str(self.ws), "--config", str(config),
                           "export-git", "FOREIGN", "GAME", "--project", "--out", str(out)])
        self.assertEqual(status, 0)
        self.assertIn("FOREIGN: nothing to export", shown.getvalue())
        self.assertEqual(sorted(p.name for p in (out / "projects").iterdir()), ["GAME"])


    def test_the_places_of_the_catalog_are_read_once_for_all_projects(self):
        for name in ("GAME", "TOOL"):
            p = self.program(f"T/A.RAR!/{name}/{name}.PAS", f"program {name.lower()};\r\n")
            self.lineage(name, [p], ["1995-01-01T00:00:00"])
        self.conn.commit()
        import contextlib, io
        from unittest import mock
        from kurator.restore import CatalogIndex
        base = ["--workspace", str(self.ws), "--config", str(Path(self._tmp.name) / "none.toml")]
        with mock.patch.object(CatalogIndex, "__init__", autospec=True, side_effect=CatalogIndex.__init__) as built:
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(main([*base, "export-git", "GAME", "TOOL", "--project", "--dry-run"]), 0)
        self.assertEqual(built.call_count, 1)
        self.assertIn("TOOL: branch main, 1 commits", shown.getvalue())


if __name__ == "__main__":
    unittest.main()
