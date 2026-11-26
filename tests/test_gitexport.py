import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.config import Config, load_config
from kurator.db import connect
from kurator.gitexport import (
    EPOCH_START, build_history, format_dry_run, parse_identity, safe_filename, to_text, write_repository,
)
from kurator.scan import blob_path

IDENTITY = "Jane Doe <jane@example.org>"
CONFIG = Config(names=["Jane Doe"], sensitive_patterns=["/PRIVATE/"], export_author=IDENTITY)


def epoch(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())


class Convert(unittest.TestCase):
    def test_cp437_becomes_utf8_with_lf_and_loses_the_final_ctrl_z(self):
        self.assertEqual(to_text(b"Gr\x81\xe1e\r\nZeile\r\n\x1a"), "Grüße\nZeile\n".encode("utf-8"))

    def test_ctrl_z_inside_the_text_and_a_lone_cr_stay(self):
        self.assertEqual(to_text(b"a\x1ab\rc\r\n"), "a\x1ab\rc\n".encode("utf-8"))

    def test_text_without_changes_is_unchanged(self):
        self.assertEqual(to_text(b"plain\n"), b"plain\n")


class ConvertEncodings(unittest.TestCase):
    def test_the_encoding_of_the_content_decides_the_letters(self):
        self.assertEqual(to_text(b"Bj\x9brn", "cp850"), "Bjørn".encode("utf-8"))
        self.assertEqual(to_text(b"Bj\x9brn", "cp437"), "Bj¢rn".encode("utf-8"))
        self.assertEqual(to_text("Bjørn".encode("utf-8"), "utf-8"), "Bjørn".encode("utf-8"))

    def test_bytes_that_are_not_valid_raise_an_error(self):
        with self.assertRaises(UnicodeDecodeError):
            to_text(b"Bj\x9brn", "utf-8")


class Names(unittest.TestCase):
    def test_file_names_are_made_safe(self):
        self.assertEqual(safe_filename("GRIDLIB.PAS"), "GRIDLIB.PAS")
        self.assertEqual(safe_filename("<b>EVIL<b>.TXT"), "_b_EVIL_b_.TXT")
        self.assertEqual(safe_filename("../../etc/passwd"), "passwd")
        self.assertEqual(safe_filename("a\nb.pas"), "a_b.pas")
        self.assertEqual(safe_filename(".hidden"), "_hidden")
        self.assertEqual(safe_filename(".."), "unnamed")
        self.assertEqual(safe_filename(""), "unnamed")
        self.assertLessEqual(len(safe_filename("x" * 500 + ".pas")), 100)

    def test_identity_is_checked(self):
        self.assertEqual(parse_identity(IDENTITY), ("Jane Doe", "jane@example.org"))
        for bad in ("Jane", "<a@b>", "Jane <>", "Jane <a b@c>", "Jane\n<a@b>", ""):
            with self.assertRaises(ValueError, msg=bad):
                parse_identity(bad)

    def test_the_setting_is_read_and_checked_when_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text(f'[export]\nauthor = "{IDENTITY}"\n', encoding="utf-8")
            self.assertEqual(load_config(path).export_author, IDENTITY)
            path.write_text('[export]\nauthor = "nobody"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)
        self.assertIsNone(Config().export_author)


class Catalog(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)
        self.family_count = 0
        self.originals = {}

    def lineage(self, name="GRIDLIB", lineage=0, language="pascal"):
        self.family_count += 1
        self.conn.execute(
            "INSERT INTO family(id, name, lineage, language) VALUES (?,?,?,?)", (self.family_count, name, lineage, language)
        )
        return self.family_count

    def version(self, family, seq, text=None, authorship="own", kind="source", date="1995-03-02T10:20:30", ok=1,
                source="file", paths=("T/LIB/GRIDLIB.PAS",), decided=False, data=None):
        data = data if data is not None else (text or f"UNIT V{family}{seq};\r\n").encode("cp437")
        digest = f"{family:02x}{seq:02x}".ljust(64, "0")
        path = blob_path(self.ws, digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.originals[digest] = data
        self.conn.execute(
            "INSERT INTO blob(hash, size, depth, kind, authorship, proposal) VALUES (?,?,?,?,?,?)",
            (digest, len(data), 0, kind, authorship, authorship),
        )
        for logical in paths:
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "t", logical, logical.rsplit("/", 1)[-1], None, 1, 0),
            )
        self.conn.execute(
            "INSERT INTO family_member(family_id, hash, seq, best_date, date_ok, date_source) VALUES (?,?,?,?,?,?)",
            (family, digest, seq, date, ok, source),
        )
        if decided:
            self.conn.execute("INSERT INTO decision(hash, authorship, decided_at) VALUES (?,?,?)", (digest, authorship, "x"))
        return digest

    def history(self, name="GRIDLIB", config=CONFIG):
        return build_history(self.conn, config, self.ws, name)

    def commits(self, name="GRIDLIB", branch="main"):
        return self.history(name).branches[branch]


class Selection(Catalog):
    def test_a_lineage_becomes_commits_in_the_order_of_its_versions(self):
        family = self.lineage()
        second = self.version(family, 1, date="1996-01-01T00:00:00", source="notice")
        first = self.version(family, 0)
        commits = self.commits()
        self.assertEqual([c.path for c in commits], ["GRIDLIB.PAS", "GRIDLIB.PAS"])
        self.assertIn(first, commits[0].message)
        self.assertIn(second, commits[1].message)
        self.assertIn("version 1 of 2", commits[0].message.splitlines()[0])
        self.assertIn("version 2 of 2", commits[1].message.splitlines()[0])

    def test_the_name_is_found_without_regard_to_case_and_unknown_names_are_an_error(self):
        self.version(self.lineage(), 0)
        self.assertEqual(len(self.history("gridlib").branches["main"]), 1)
        with self.assertRaises(ValueError):
            self.history("NOPE")

    def test_other_lineages_with_the_same_name_become_variant_branches(self):
        self.version(self.lineage(lineage=0), 0)
        self.version(self.lineage(lineage=1), 0)
        self.version(self.lineage(lineage=2), 0)
        self.assertEqual(list(self.history().branches), ["main", "variant-1", "variant-2"])

    def test_the_longest_history_is_main_whatever_its_lineage_number(self):
        small = self.lineage(lineage=0)
        self.version(small, 0)
        big = self.lineage(lineage=1)
        for seq in range(3):
            self.version(big, seq)
        history = self.history()
        self.assertEqual({b: len(c) for b, c in history.branches.items()}, {"main": 3, "variant-1": 1})

    def test_the_file_is_named_by_the_most_common_name_and_made_safe(self):
        family = self.lineage()
        self.version(family, 0, paths=("T/a/OLD.PAS",))
        self.version(family, 1, paths=("T/b/<NEW>.PAS", "T/c/<NEW>.PAS"))
        self.assertEqual({c.path for c in self.commits()}, {"_NEW_.PAS"})

    def test_a_source_name_wins_over_a_backup_name_found_as_often(self):
        family = self.lineage()
        self.version(family, 0, paths=("T/LIB/GRIDLIB.BAK", "T/LIB/GRIDLIB.PAS"))
        self.assertEqual(self.commits()[0].path, "GRIDLIB.PAS")

    def test_a_backup_name_that_is_more_common_stays(self):
        family = self.lineage()
        self.version(family, 0, paths=("T/A/GRIDLIB.BAK", "T/B/GRIDLIB.BAK", "T/C/GRIDLIB.PAS"))
        self.assertEqual(self.commits()[0].path, "GRIDLIB.BAK")

    def test_the_content_is_the_converted_text(self):
        self.version(self.lineage(), 0, data="Größe\r\n".encode("cp437") + b"\x1a")
        self.assertEqual(self.commits()[0].content, "Größe\n".encode("utf-8"))


class LeftOut(Catalog):
    def test_each_version_that_must_not_be_exported_is_counted_with_its_reason(self):
        family = self.lineage()
        self.version(family, 0)
        self.version(family, 1, authorship="third_party")
        self.version(family, 2, authorship=None)
        self.version(family, 3, kind="damaged")
        self.version(family, 4, paths=("T/PRIVATE/GRIDLIB.PAS",))
        self.version(family, 5, paths=("T/LIB/GRIDLIB.PAS", "T/PRIVATE/COPY.PAS"))
        self.version(family, 6, authorship="group")
        history = self.history()
        self.assertEqual(len(history.branches["main"]), 2)
        self.assertEqual(
            dict(history.skipped),
            {"third-party code": 1, "no authorship": 1, "damaged": 1, "sensitive path": 2},
        )
        self.assertIn("version 7 of 7", history.branches["main"][1].message)

    def test_a_version_is_read_in_its_own_encoding_and_never_with_replacement_characters(self):
        family = self.lineage()
        good = self.version(family, 0, data=b"Bj\x9brn\r\n")
        bad = self.version(family, 1, data=b"Bj\x9brn\r\n")
        self.conn.execute("UPDATE blob SET encoding='cp850' WHERE hash=?", (good,))
        self.conn.execute("UPDATE blob SET encoding='utf-8' WHERE hash=?", (bad,))
        history = self.history()
        self.assertEqual([c.content for c in history.branches["main"]], ["Bjørn\n".encode("utf-8")])
        self.assertEqual(dict(history.skipped), {"not valid utf-8": 1})

    def test_a_missing_original_is_left_out(self):
        family = self.lineage()
        digest = self.version(family, 0)
        blob_path(self.ws, digest).unlink()
        self.assertEqual(dict(self.history().skipped), {"original missing": 1})

    def test_a_lineage_with_nothing_to_export_has_no_branch(self):
        self.version(self.lineage(), 0, authorship="third_party")
        self.assertEqual(self.history().branches, {})


class Dates(Catalog):
    def test_a_trusted_date_is_exact_in_utc(self):
        self.version(self.lineage(), 0)
        commit = self.commits()[0]
        self.assertEqual(commit.timestamp, epoch("1995-03-02T10:20:30"))
        self.assertIn("Date: 1995-03-02T10:20:30Z (date of the file)", commit.message)

    def test_a_date_set_by_the_owner_says_so(self):
        self.version(self.lineage(), 0, source="manual")
        self.assertIn("set by the owner", self.commits()[0].message)

    def test_a_year_only_is_january_first_and_called_an_estimate(self):
        self.version(self.lineage(), 0, date="1996-01-01T00:00:00", source="notice")
        commit = self.commits()[0]
        self.assertEqual(commit.timestamp, epoch("1996-01-01T00:00:00"))
        self.assertIn("estimated", commit.message)
        self.assertNotIn("1996-01-01T00:00:00Z", commit.message)

    def test_an_unknown_date_takes_the_previous_commit_and_says_so(self):
        family = self.lineage()
        self.version(family, 0)
        self.version(family, 1, date="", ok=0, source="none")
        first, second = self.commits()
        self.assertEqual(second.timestamp, first.timestamp)
        self.assertIn("unknown", second.message.lower())
        self.assertIn("after the previous version", second.message)

    def test_an_untrusted_file_date_counts_as_unknown(self):
        family = self.lineage()
        self.version(family, 0, date="1980-01-01T00:00:00", ok=0, source="file")
        commit = self.commits()[0]
        self.assertEqual(commit.timestamp, epoch(EPOCH_START))
        self.assertIn("1980-01-01", commit.message)
        self.assertIn("unknown", commit.message.lower())

    def test_the_first_unknown_date_is_the_start_of_the_dos_clock(self):
        self.version(self.lineage(), 0, date="", ok=0, source="none")
        self.assertEqual(self.commits()[0].timestamp, epoch("1980-01-01T00:00:00"))


class Messages(Catalog):
    def message(self, **kwargs):
        self.version(self.lineage(), 0, **kwargs)
        return self.commits()[0].message

    def test_the_message_names_origin_hash_and_generator(self):
        text = self.message(paths=("T/one/GRIDLIB.PAS", "T/two/GRIDLIB.PAS"))
        self.assertIn("Origin: T/one/GRIDLIB.PAS", text)
        self.assertIn("T/two/GRIDLIB.PAS", text)
        self.assertIn(f"Original-SHA256: {next(iter(self.originals))}", text)
        self.assertTrue(text.rstrip().endswith("Generated-by: kurator"))

    def test_only_five_origins_are_listed_and_the_rest_counted(self):
        text = self.message(paths=tuple(f"T/d{i}/GRIDLIB.PAS" for i in range(7)))
        self.assertEqual(text.count("T/d"), 5)
        self.assertIn("(+2 more)", text)

    def test_the_basis_of_the_authorship_is_said(self):
        self.assertIn("Authorship: own (decided by the owner)", self.message(decided=True))

    def test_without_a_decision_the_basis_is_the_evidence(self):
        self.assertIn("Authorship: own (from notices and markings", self.message())

    def test_probably_own_is_marked_as_not_confirmed(self):
        self.assertIn("likely_own (not confirmed)", self.message(authorship="likely_own"))

    def test_control_characters_in_a_path_cannot_break_the_message(self):
        text = self.message(paths=("T/a\nGenerated-by: fake/GRIDLIB.PAS",))
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("Generated-by:")), 1)

    def test_the_same_catalog_gives_the_same_commits(self):
        self.version(self.lineage(), 0)
        self.assertEqual(self.commits(), self.commits())


class DryRun(Catalog):
    def test_it_lists_commits_dates_and_what_is_left_out(self):
        family = self.lineage()
        self.version(family, 0)
        self.version(family, 1, authorship="third_party")
        text = format_dry_run(self.history())
        self.assertIn("main", text)
        self.assertIn("GRIDLIB.PAS", text)
        self.assertIn("1995-03-02", text)
        self.assertIn("third-party code", text)


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class Repository(Catalog):
    ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

    def git(self, repo, *args):
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, env=self.ENV)
        return done.stdout

    def setUp(self):
        super().setUp()
        family = self.lineage()
        self.v0 = self.version(family, 0, data=b"UNIT A;\r\n{ Gr\x81\xe1e }\r\n\x1a", date="1995-03-02T10:20:30")
        self.v1 = self.version(family, 1, data=b"UNIT A;\r\n{ new }\r\n", date="1996-01-01T00:00:00", source="notice")
        self.v2 = self.version(family, 2, data=b"UNIT A;\r\n{ newer }\r\n", date="", ok=0, source="none")
        self.version(self.lineage(lineage=1), 0, data=b"UNIT B;\r\n", date="1997-05-05T05:05:05")
        self.out = Path(self._tmp.name) / "out"

    def export(self, target=None, config=CONFIG):
        target = target or self.out / "GRIDLIB"
        write_repository(self.history(config=config), target, config.export_author)
        return target

    def test_every_version_is_one_commit_with_its_date_on_the_right_branch(self):
        repo = self.export()
        self.assertEqual(self.git(repo, "rev-list", "--count", "main").strip(), b"3")
        stamps = self.git(repo, "log", "--reverse", "--format=%at", "main").split()
        expected = [epoch("1995-03-02T10:20:30"), epoch("1996-01-01T00:00:00"), epoch("1996-01-01T00:00:00")]
        self.assertEqual([int(s) for s in stamps], expected)
        self.assertEqual(self.git(repo, "rev-list", "--count", "variant-1").strip(), b"1")
        self.assertEqual(self.git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip(), b"main")

    def test_each_commit_holds_exactly_the_converted_original_and_nothing_else(self):
        repo = self.export()
        for back, digest in enumerate((self.v2, self.v1, self.v0)):
            original = self.originals[digest]
            expected = original.decode("cp437").replace("\r\n", "\n").rstrip("\x1a").encode("utf-8")  # worked out apart from the tool
            self.assertEqual(self.git(repo, "show", f"main~{back}:GRIDLIB.PAS"), expected)
            self.assertEqual(self.git(repo, "ls-tree", "-r", "--name-only", f"main~{back}").split(), [b"GRIDLIB.PAS"])
            self.assertIn(digest.encode(), self.git(repo, "log", "-1", "--format=%B", f"main~{back}"))

    def test_author_and_committer_are_the_configured_identity(self):
        repo = self.export()
        self.assertEqual(self.git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>", "main").strip(), b"Jane Doe <jane@example.org>|Jane Doe <jane@example.org>")

    def test_the_working_tree_is_filled(self):
        repo = self.export()
        self.assertEqual((repo / "GRIDLIB.PAS").read_bytes(), b"UNIT A;\n{ newer }\n")

    def test_the_same_catalog_gives_the_same_commit_hashes(self):
        first = self.export(self.out / "one")
        second = self.export(self.out / "two")
        for branch in ("main", "variant-1"):
            self.assertEqual(self.git(first, "rev-parse", branch), self.git(second, "rev-parse", branch))

    def test_a_non_empty_target_is_refused_and_an_empty_one_is_fine(self):
        target = self.out / "GRIDLIB"
        target.mkdir(parents=True)
        (target / "keep.txt").write_text("mine")
        with self.assertRaises(ValueError):
            self.export(target)
        self.assertEqual((target / "keep.txt").read_text(), "mine")
        (target / "keep.txt").unlink()
        self.export(target)

    def test_nothing_is_written_without_an_identity_or_without_commits(self):
        with self.assertRaises(ValueError):
            self.export(self.out / "x", config=Config(names=["Jane Doe"]))
        self.assertFalse((self.out / "x").exists())
        self.conn.execute("UPDATE blob SET authorship='third_party'")
        with self.assertRaises(ValueError):
            write_repository(self.history(), self.out / "y", IDENTITY)
        self.assertFalse((self.out / "y").exists())

    def test_a_target_with_odd_characters_is_just_a_directory(self):
        repo = self.export(self.out / "we ird; name")
        self.assertEqual(self.git(repo, "rev-list", "--count", "main").strip(), b"3")


class RelativeTarget(Catalog):
    def test_a_repository_can_be_written_below_the_current_folder(self):
        """The default target is `export`, a relative path, and git runs inside the target."""
        digest = self.version(self.lineage(), 0)
        before = os.getcwd()
        os.chdir(self._tmp.name)
        self.addCleanup(os.chdir, before)
        found = write_repository(self.history(), Path("export") / "GRIDLIB", IDENTITY)
        self.assertEqual(list(found), [digest])
        self.assertTrue((Path(self._tmp.name) / "export" / "GRIDLIB" / "GRIDLIB.PAS").is_file())
        self.assertEqual(sorted(p.name for p in (Path("export") / "GRIDLIB").iterdir()), [".git", "GRIDLIB.PAS"])


if __name__ == "__main__":
    unittest.main()
