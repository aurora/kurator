"""Names the owner gives projects, and lineages they exclude (ADR-0030)."""

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kurator.cli import main
from kurator.config import Config
from kurator.db import connect
from kurator.monorepo import write_monorepo
from kurator.ownerdata import export_all, import_all
from kurator.projecthistory import build_project, format_project
from kurator.projectnames import choice_of, clear_project_choice, exclude_project, set_project_name
from kurator.projectwrite import write_projects
from test_projecthistory import IDENTITY, ProjectCase, git


class NameCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.config = Config(export_author=IDENTITY)
        self.out = Path(self._tmp.name) / "out"

    def program_lineage(self, name, count=1, start="1995-01"):
        """A lineage of `count` versions of a program called `name`. Returns (family number, hashes)."""
        hashes = [
            self.program(f"T/{name}{i}.RAR!/G/{name}.PAS", f"program {name.lower()}; {{ {name} {i} }}\r\n")
            for i in range(count)
        ]
        self.lineage(name, hashes, [f"{start}-{i + 1:02d}T00:00:00" for i in range(count)])
        return self.families, hashes

    def build(self, name):
        return build_project(self.conn, self.config, self.ws, name)

    def branches(self, name):
        return {branch: [c.program for c in commits] for branch, commits in self.build(name).branches.items()}


class Choices(NameCase):
    def test_a_name_is_written_for_every_version_and_follows_the_lineage(self):
        family, hashes = self.program_lineage("AGENDA", 2)
        set_project_name(self.conn, hashes[0], "  Address Book  ")
        self.assertEqual(choice_of(self.conn, family).name, "Address Book")
        self.assertEqual({r["hash"] for r in self.conn.execute("SELECT hash FROM project_choice")}, set(hashes))
        newer = self.program("T/N.RAR!/G/AGENDA.PAS", "program agenda; { newer }\r\n")  # joins later, with no choice
        self.conn.execute(
            "INSERT INTO family_member(family_id, hash, seq, best_date, date_ok, date_source) VALUES (?,?,?,?,?,?)",
            (family, newer, 3, "1995-02-01T00:00:00", 1, "file"),
        )
        self.assertEqual(choice_of(self.conn, family).name, "Address Book")

    def test_both_parts_of_a_split_lineage_keep_it(self):
        family, hashes = self.program_lineage("AGENDA", 2)
        set_project_name(self.conn, hashes[0], "Book")
        self.conn.execute("INSERT INTO family(id, name, lineage, language) VALUES (99, 'AGENDA', 2, 'pascal')")
        self.conn.execute("UPDATE family_member SET family_id=99 WHERE hash=?", (hashes[1],))
        self.assertEqual([choice_of(self.conn, f).name for f in (family, 99)], ["Book", "Book"])

    def test_a_lineage_has_a_name_or_is_excluded_and_either_can_be_taken_back(self):
        family, hashes = self.program_lineage("AGENDA")
        set_project_name(self.conn, hashes[0], "Book")
        exclude_project(self.conn, hashes[0])
        choice = choice_of(self.conn, family)
        self.assertEqual((choice.name, choice.excluded), (None, True))
        clear_project_choice(self.conn, hashes[0])
        choice = choice_of(self.conn, family)
        self.assertEqual((choice.name, choice.excluded, choice.conflict), (None, False, ()))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM project_choice").fetchone()[0], 0)

    def test_only_a_program_lineage_can_be_chosen(self):
        unit = self.unit("T/A.RAR!/G/LIB.PAS", "unit lib;\r\n")
        self.lineage("LIB", [unit], ["1995-01-01T00:00:00"])
        for choose in (lambda: set_project_name(self.conn, unit, "X"), lambda: exclude_project(self.conn, unit)):
            with self.assertRaises(ValueError):
                choose()
        with self.assertRaises(ValueError):
            set_project_name(self.conn, "0" * 64, "X")

    def test_a_name_is_one_folder_name(self):
        _, hashes = self.program_lineage("AGENDA")
        for bad in ("", "   ", "a/b", "a\\b", "..", "x" * 81, "a\nb"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                set_project_name(self.conn, hashes[0], bad)


class Projects(NameCase):
    def test_lineages_with_one_name_are_one_project_with_their_own_files(self):
        _, one = self.program_lineage("FOGGY", 1)
        _, two = self.program_lineage("PONDS", 2)
        set_project_name(self.conn, one[0], "Effects")
        set_project_name(self.conn, two[0], "Effects")
        self.assertEqual(self.branches("effects"), {"main": two, "variant-1": one})
        history = self.build("Effects")
        self.assertEqual([history.branches[b][0].filename for b in ("main", "variant-1")], ["PONDS.PAS", "FOGGY.PAS"])

    def test_a_lineage_that_is_called_like_a_chosen_name_belongs_to_that_project(self):
        _, one = self.program_lineage("FOGGY", 2)
        _, two = self.program_lineage("PONDS", 1)
        set_project_name(self.conn, one[0], "Ponds")
        self.assertEqual(self.branches("PONDS"), {"main": one, "variant-1": two})
        self.assertEqual(self.build("ponds").folder, "Ponds")  # the spelling the owner chose

    def test_without_a_choice_the_folder_is_the_lineage_name_in_capitals(self):
        self.program_lineage("Foggy")
        self.assertEqual(self.build("foggy").folder, "FOGGY")

    def test_a_renamed_lineage_is_not_exported_under_its_old_name_and_the_report_says_where_it_went(self):
        _, hashes = self.program_lineage("AGENDA")
        set_project_name(self.conn, hashes[0], "Book")
        old = self.build("AGENDA")
        self.assertEqual(old.branches, {})
        self.assertIn("belongs to project Book", format_project(old))
        self.assertEqual(self.branches("Book"), {"main": hashes})

    def test_an_excluded_lineage_leaves_the_others_of_its_name(self):
        _, kept = self.program_lineage("TEST", 1)
        extra = [self.program(f"T/X{i}.RAR!/G/TEST.PAS", f"program test; {{ other {i} }}\r\n") for i in range(2)]
        self.lineage("TEST", extra, ["1996-01-01T00:00:00", "1996-01-02T00:00:00"])
        exclude_project(self.conn, extra[0])
        history = self.build("TEST")
        self.assertEqual(self.branches("TEST"), {"main": kept})
        self.assertIn("excluded by you", format_project(history))
        exclude_project(self.conn, kept[0])
        self.assertEqual(self.build("TEST").branches, {})

    def test_different_choices_in_one_lineage_leave_it_out_until_chosen_again(self):
        family, hashes = self.program_lineage("AGENDA", 2)
        set_project_name(self.conn, hashes[0], "Book")
        self.conn.execute("UPDATE project_choice SET name='Other' WHERE hash=?", (hashes[1],))
        self.assertEqual(len(choice_of(self.conn, family).conflict), 2)
        for name in ("AGENDA", "Book", "Other"):
            history = self.build(name)
            self.assertEqual(history.branches, {}, name)
            self.assertIn("different choices", format_project(history))
        set_project_name(self.conn, hashes[1], "Book")
        self.assertEqual(self.branches("Book"), {"main": hashes})


class Writing(NameCase):
    def test_both_layouts_take_the_chosen_name(self):
        _, hashes = self.program_lineage("AGENDA")
        set_project_name(self.conn, hashes[0], "Address Book")
        history = self.build("Address Book")
        repo = write_projects(self.conn, self.config, self.ws, [history], self.out / "r")["projects"]["Address Book"]
        self.assertEqual(repo, self.out / "r" / "projects" / "Address_Book")
        mono = write_monorepo(self.conn, self.config, self.ws, [history], self.out / "m")["repository"]
        self.assertIn("projects/Address_Book/main/AGENDA.PAS", git(mono, "ls-tree", "-r", "--name-only", "main"))

    def run_command(self, *args):
        config = Path(self._tmp.name) / "kurator.toml"
        config.write_text(f'[export]\nauthor = "{IDENTITY}"\n', encoding="utf-8")
        self.conn.commit()
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            status = main(["--workspace", str(self.ws), "--config", str(config), "export-git", *args, "--project",
                           "--out", str(self.out)])
        return status, shown.getvalue()

    def test_excluded_and_renamed_names_do_not_stop_a_run_and_a_project_is_written_once(self):
        _, agenda = self.program_lineage("AGENDA")
        _, test = self.program_lineage("TEST")
        set_project_name(self.conn, agenda[0], "Book")
        exclude_project(self.conn, test[0])
        status, shown = self.run_command("AGENDA", "TEST", "Book", "book")
        self.assertEqual(status, 0, shown)
        self.assertIn("AGENDA: nothing to export", shown)
        self.assertIn("excluded by you", shown)
        self.assertEqual([p.name for p in (self.out / "projects").iterdir()], ["Book"])

    def test_a_name_that_is_nowhere_is_still_an_error(self):
        self.program_lineage("AGENDA")
        status, shown = self.run_command("AGENDA", "NOPE")
        self.assertEqual(status, 1)
        self.assertFalse(self.out.exists())


class OwnerData(NameCase):
    def test_choices_go_out_and_come_back_and_bad_rows_are_skipped(self):
        _, agenda = self.program_lineage("AGENDA")
        _, test = self.program_lineage("TEST")
        set_project_name(self.conn, agenda[0], "Book")
        exclude_project(self.conn, test[0])
        data = export_all(self.conn)
        good = data["project_choices"]
        self.assertEqual(len(good), 2)
        bad = [
            {"hash": "x", "name": "A", "excluded": 0, "chosen_at": "now"},
            {"hash": "a" * 64, "name": "a/b", "excluded": 0, "chosen_at": "now"},
            {"hash": "b" * 64, "name": None, "excluded": 0, "chosen_at": "now"},
            {"hash": "c" * 64, "name": "A", "excluded": 1, "chosen_at": "now"},
            {"hash": "d" * 64, "name": None, "excluded": "yes", "chosen_at": "now"},
        ]
        other = connect(Path(self._tmp.name) / "other")
        self.addCleanup(other.close)
        report = import_all(other, {"project_choices": good + bad}, Path(self._tmp.name) / "other")
        self.assertEqual((report.taken["project_choices"], report.skipped["project_choices"]), (2, 5))
        self.assertEqual(
            sorted(tuple(r) for r in other.execute("SELECT hash, name, excluded FROM project_choice")),
            sorted((r["hash"], r["name"], r["excluded"]) for r in good),
        )


if __name__ == "__main__":
    unittest.main()
