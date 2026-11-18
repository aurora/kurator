import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.cli import main
from kurator.config import Config
from kurator.db import connect
from kurator.restore import find_places, manifest_text, plan_snapshot, write_snapshot
from kurator.scan import blob_path

CONFIG = Config()
ARCHIVE = "T/GAME.RAR!"


def stamp(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


class RestoreCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)
        self.data = {}

    def put(self, path, data=b"", kind="source", decl=None, uses=None, mtime=None, source="s", decl_name=None):
        digest = hashlib.sha256(data).hexdigest()  # the real checksum: a restore checks it
        target = blob_path(self.ws, digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, language) VALUES (?,?,?,?,?)",
            (digest, len(data), 0, kind, "pascal" if decl or uses is not None else None),
        )
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, source, path, path.rsplit("!", 1)[-1].rsplit("/", 1)[-1], mtime, int(bool(mtime)), 0),
        )
        if decl or uses is not None:
            self.conn.execute(
                "INSERT OR IGNORE INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)",
                (digest, decl, decl_name or path.rsplit("/", 1)[-1].rsplit(".", 1)[0].upper(), json.dumps(uses or [])),
            )
        self.data[path] = (digest, data)
        return digest

    def program(self, path=ARCHIVE + "/game/MAIN.PAS", uses=(), text="program main;\r\n", **kwargs):
        return self.put(path, text.encode("cp437"), decl="program", uses=list(uses), **kwargs)

    def unit(self, path, uses=(), text=None, **kwargs):
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return self.put(path, (text or f"unit {stem};\r\n").encode("cp437"), decl="unit", uses=list(uses), **kwargs)

    def plan(self, name="MAIN.PAS", place=0, **kwargs):
        found = find_places(self.conn, name)
        return plan_snapshot(self.conn, CONFIG, self.ws, found[place], **kwargs)

    def restore(self, name="MAIN.PAS", target=None, **kwargs):
        snapshot = self.plan(name, **kwargs)
        target = target or self.root / "out"
        write_snapshot(snapshot, self.ws, target)
        return snapshot, target

    def files(self, target):
        return sorted(str(p.relative_to(target)).replace(os.sep, "/") for p in target.rglob("*") if p.is_file())


class Places(RestoreCase):
    def test_a_program_is_found_by_file_name_declared_name_or_hash(self):
        digest = self.program(decl_name="THEAPP")
        for term in ("main.pas", "MAIN.PAS", "theapp", digest[:10]):
            self.assertEqual([p.hash for p in find_places(self.conn, term)], [digest], term)

    def test_unknown_names_are_an_error_and_short_hashes_are_not_taken(self):
        self.program()
        with self.assertRaises(ValueError):
            find_places(self.conn, "NOPE.PAS")
        with self.assertRaises(ValueError):
            find_places(self.conn, "ab")

    def test_every_place_is_listed_in_a_fixed_order_with_its_date(self):
        digest = self.program(path="T/TWO.RAR!/MAIN.PAS", mtime="1996-01-01T00:00:00")
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", "T/ONE.RAR!/MAIN.PAS", "MAIN.PAS", "1995-05-05T00:00:00", 1, 0),
        )
        places = find_places(self.conn, "MAIN.PAS")
        self.assertEqual([p.path for p in places], ["T/ONE.RAR!/MAIN.PAS", "T/TWO.RAR!/MAIN.PAS"])
        self.assertEqual(places[0].date, stamp("1995-05-05T00:00:00"))

    def test_libraries_are_found_too_and_plain_units_are_not_programs(self):
        self.put("T/L.RAR!/LIBX.PAS", b"library libx;", decl="library", uses=[])
        self.unit("T/L.RAR!/HELP.PAS")
        self.assertEqual(len(find_places(self.conn, "LIBX.PAS")), 1)
        with self.assertRaises(ValueError):
            find_places(self.conn, "HELP.PAS")


class Closure(RestoreCase):
    def build(self):
        self.program(uses=["HELPER", "CRT"], text="{$L fast.obj}\r\nuses helper, crt;\r\n")
        self.unit(ARCHIVE + "/game/HELPER.PAS", uses=["DEEP"], text="{$I defs.inc}\r\nunit helper;\r\n")
        self.unit(ARCHIVE + "/lib/DEEP.PAS")
        self.put(ARCHIVE + "/lib/DEFS.INC", b"const a=1;\r\n", kind="source")
        self.put(ARCHIVE + "/game/FAST.OBJ", b"\x80obj", kind="compiled")

    def test_units_of_units_includes_and_objects_come_along_and_standard_units_do_not(self):
        self.build()
        snapshot = self.plan()
        names = {e.rel for e in snapshot.entries}
        self.assertEqual(names, {"game/MAIN.PAS", "game/HELPER.PAS", "lib/DEEP.PAS", "lib/DEFS.INC", "game/FAST.OBJ"})
        self.assertEqual(snapshot.standard, ["CRT"])
        self.assertEqual(snapshot.gaps, [])

    def test_each_file_says_how_it_was_found(self):
        self.build()
        how = {e.rel: e.how for e in self.plan().entries}
        self.assertEqual(how["game/MAIN.PAS"], "program")
        self.assertEqual(how["game/HELPER.PAS"], "beside the program")
        self.assertEqual(how["lib/DEEP.PAS"], "in the archive")

    def test_a_compiled_unit_is_taken_but_its_own_dependencies_cannot_be_followed(self):
        self.program(uses=["PACKED"])
        self.put(ARCHIVE + "/game/PACKED.TPU", b"TPUQ....", kind="compiled")
        snapshot = self.plan()
        self.assertEqual({e.rel: e.how for e in snapshot.entries}["game/PACKED.TPU"], "compiled only")
        self.assertTrue(any("compiled" in note for note in snapshot.notes))

    def test_a_unit_is_found_by_file_name(self):
        self.program(uses=["GRIDLIB"])
        self.unit(ARCHIVE + "/game/TOOLX.PAS", text="unit gridlib;\r\n")
        self.assertIn("missing unit: GRIDLIB", self.plan().gaps)

    def test_a_cycle_between_units_ends(self):
        self.program(uses=["A"])
        self.unit(ARCHIVE + "/game/A.PAS", uses=["B"])
        self.unit(ARCHIVE + "/game/B.PAS", uses=["A"])
        self.assertEqual(len(self.plan().entries), 3)

    def test_includes_of_includes_are_followed(self):
        self.program(text="{$I one.inc}\r\n")
        self.put(ARCHIVE + "/game/ONE.INC", b"{$I two.inc}\r\n")
        self.put(ARCHIVE + "/game/TWO.INC", b"x\r\n")
        self.assertIn("game/TWO.INC", {e.rel for e in self.plan().entries})

    def test_gaps_are_named_and_nothing_is_made_up(self):
        self.program(uses=["GONE"], text="{$I nowhere.inc}\r\n{$L lost.obj}\r\n")
        snapshot = self.plan()
        self.assertEqual(
            snapshot.gaps, ["missing unit: GONE", "missing include: nowhere.inc", "missing object: lost.obj"]
        )
        self.assertEqual([e.rel for e in snapshot.entries], ["game/MAIN.PAS"])
        self.assertFalse(snapshot.complete)


class Bangs(RestoreCase):
    def test_a_loose_folder_with_a_bang_works_like_any_other(self):
        self.program(path="T/!dir/MAIN.PAS", uses=["NEAR"])
        self.unit("T/!dir/NEAR.PAS")
        self.assertEqual({e.rel for e in self.plan().entries}, {"MAIN.PAS", "NEAR.PAS"})

    def test_an_archive_with_a_bang_in_its_name_keeps_its_layout(self):
        self.program(path="T/!GAME.RAR!/game/MAIN.PAS", uses=["LIB"])
        self.unit("T/!GAME.RAR!/lib/LIB.PAS")
        self.assertEqual({e.rel for e in self.plan().entries}, {"game/MAIN.PAS", "lib/LIB.PAS"})


class Layout(RestoreCase):
    def test_the_layout_of_the_archive_is_kept_and_a_nested_archive_becomes_a_folder(self):
        self.program(uses=["INNER"])
        self.unit(ARCHIVE + "/LIBS.ZIP!/INNER.PAS")
        self.assertEqual({e.rel for e in self.plan().entries}, {"game/MAIN.PAS", "LIBS.ZIP/INNER.PAS"})

    def test_a_loose_program_has_its_folder_as_root(self):
        self.program(path="T/dir/MAIN.PAS", uses=["NEAR"])
        self.unit("T/dir/NEAR.PAS")
        self.assertEqual({e.rel for e in self.plan().entries}, {"MAIN.PAS", "NEAR.PAS"})

    def test_companions_are_the_other_files_in_the_programs_own_folder_only(self):
        self.program()
        self.put(ARCHIVE + "/game/LOGO.PCX", b"pcx", kind="image")
        self.put(ARCHIVE + "/game/sub/DEEPER.DAT", b"dat", kind="unknown")
        with_companions = {e.rel: e.how for e in self.plan().entries}
        self.assertEqual(with_companions["game/LOGO.PCX"], "companion")
        self.assertNotIn("game/sub/DEEPER.DAT", with_companions)
        self.assertNotIn("game/LOGO.PCX", {e.rel for e in self.plan(companions=False).entries})

    def test_files_found_elsewhere_go_into_one_flat_folder(self):
        self.program(uses=["LIB"])
        self.unit("T/OTHER.RAR!/deep/path/LIB.PAS")
        snapshot = self.plan()
        self.assertEqual({e.rel for e in snapshot.entries}, {"game/MAIN.PAS", "_elsewhere/LIB.PAS"})
        self.assertTrue(any("_elsewhere" in note for note in snapshot.notes))


class Versions(RestoreCase):
    def versions(self, dates):
        self.program(uses=["GRIDIO"], mtime="1996-01-01T00:00:00")
        for index, date in enumerate(dates):
            self.unit(f"T/V{index}.RAR!/GRIDIO.PAS", text=f"unit gridio; {{ v{index} }}\r\n", mtime=date)

    def chosen(self, snapshot):
        return [e for e in snapshot.entries if e.rel == "_elsewhere/GRIDIO.PAS"]

    def test_the_latest_version_not_after_the_program_is_taken(self):
        self.versions(["1994-01-01T00:00:00", "1995-06-01T00:00:00", "1997-01-01T00:00:00"])
        snapshot = self.plan()
        (entry,) = self.chosen(snapshot)
        self.assertEqual(entry.hash, self.data["T/V1.RAR!/GRIDIO.PAS"][0])
        self.assertIn("latest dated before the program", entry.how)

    def test_when_every_version_is_later_it_is_ambiguous_and_nothing_is_taken(self):
        self.versions(["1997-01-01T00:00:00", "1998-01-01T00:00:00"])
        snapshot = self.plan()
        self.assertEqual(self.chosen(snapshot), [])
        self.assertTrue(any(g.startswith("ambiguous: GRIDIO.PAS") for g in snapshot.gaps))

    def test_without_dates_it_is_ambiguous(self):
        self.versions([None, None])
        self.assertTrue(any(g.startswith("ambiguous: GRIDIO.PAS") for g in self.plan().gaps))

    def test_a_program_without_a_date_cannot_choose_between_versions(self):
        self.program(uses=["GRIDIO"])
        self.unit("T/V0.RAR!/GRIDIO.PAS", text="unit gridio; { a }\r\n", mtime="1995-01-01T00:00:00")
        self.unit("T/V1.RAR!/GRIDIO.PAS", text="unit gridio; { b }\r\n", mtime="1995-02-01T00:00:00")
        self.assertTrue(any(g.startswith("ambiguous") for g in self.plan().gaps))

    def test_one_version_needs_no_date(self):
        self.program(uses=["GRIDIO"])
        self.unit("T/V0.RAR!/GRIDIO.PAS")
        snapshot = self.plan()
        (entry,) = self.chosen(snapshot)
        self.assertIn("only version", entry.how)
        self.assertEqual(snapshot.gaps, [])

    def test_two_versions_with_the_same_best_date_are_ambiguous(self):
        self.versions(["1995-01-01T00:00:00", "1995-01-01T00:00:00"])
        self.assertTrue(any(g.startswith("ambiguous") for g in self.plan().gaps))

    def test_the_owner_can_choose_by_the_start_of_a_hash(self):
        self.versions([None, None])
        first = self.data["T/V0.RAR!/GRIDIO.PAS"][0]
        snapshot = self.plan(choose={"gridio": first[:10]})
        (entry,) = self.chosen(snapshot)
        self.assertEqual((entry.hash, entry.how), (first, "elsewhere, chosen by you"))
        self.assertEqual(snapshot.gaps, [])

    def test_a_choice_that_matches_no_candidate_is_an_error(self):
        self.versions([None, None])
        with self.assertRaises(ValueError):
            self.plan(choose={"GRIDIO": "ffffffff"})

    def test_an_empty_file_is_never_the_version(self):
        self.program(uses=["GRIDIO"], mtime="1996-01-01T00:00:00")
        self.unit("T/V0.RAR!/GRIDIO.PAS", text="unit gridio; { real }\r\n", mtime="1994-01-01T00:00:00")
        self.put("T/V1.RAR!/GRIDIO.PAS", b"", decl="unit", uses=[], mtime="1995-06-01T00:00:00")
        snapshot = self.plan()
        (entry,) = self.chosen(snapshot)
        self.assertEqual(entry.hash, self.data["T/V0.RAR!/GRIDIO.PAS"][0])
        self.assertEqual(snapshot.gaps, [])

    def test_a_unit_that_exists_only_as_an_empty_file_is_a_gap_that_says_so(self):
        self.program(uses=["GRIDIO"])
        self.put(ARCHIVE + "/game/GRIDIO.PAS", b"", decl="unit", uses=[])
        snapshot = self.plan()
        self.assertEqual(snapshot.gaps, ["empty: GRIDIO.PAS exists only as an empty file"])
        self.assertNotIn("game/GRIDIO.PAS", {e.rel for e in snapshot.entries if e.how != "companion"})

    def test_an_empty_file_beside_a_real_unit_elsewhere_does_not_hide_it(self):
        self.program(uses=["GRIDIO"])
        self.put(ARCHIVE + "/game/GRIDIO.PAS", b"", decl="unit", uses=[])
        self.unit("T/V0.RAR!/GRIDIO.PAS")
        (entry,) = self.chosen(self.plan())
        self.assertEqual(entry.hash, self.data["T/V0.RAR!/GRIDIO.PAS"][0])

    def test_the_family_date_of_a_version_counts_when_there_is_one(self):
        self.program(uses=["GRIDIO"], mtime="1996-01-01T00:00:00")
        old = self.unit("T/V0.RAR!/GRIDIO.PAS", text="unit gridio; { old }\r\n")
        new = self.unit("T/V1.RAR!/GRIDIO.PAS", text="unit gridio; { new }\r\n")
        self.conn.execute("INSERT INTO family(id, name, lineage, language) VALUES (1,'GRIDIO',0,'pascal')")
        for seq, (digest, date) in enumerate(((old, "1995-01-01T00:00:00"), (new, "1997-01-01T00:00:00"))):
            self.conn.execute(
                "INSERT INTO family_member(family_id, hash, seq, best_date, date_ok, date_source) VALUES (1,?,?,?,1,'file')",
                (digest, seq, date),
            )
        (entry,) = self.chosen(self.plan())
        self.assertEqual(entry.hash, old)


class Writing(RestoreCase):
    def test_crlf_and_ctrl_z_survive(self):
        data = "{ Größe }\r\nbegin\r\nend.\r\n".encode("cp437") + b"\x1a"
        self.put(ARCHIVE + "/game/MAIN.PAS", data, decl="program", uses=[])
        _, target = self.restore()
        self.assertEqual((target / "game/MAIN.PAS").read_bytes(), data)

    def test_every_file_is_checked_against_its_hash_before_it_is_written(self):
        self.program(uses=["HELP"])
        digest = self.unit(ARCHIVE + "/game/HELP.PAS")
        blob_path(self.ws, digest).write_bytes(b"tampered")
        snapshot, target = self.restore()
        self.assertFalse((target / "game/HELP.PAS").exists())
        self.assertTrue(any(g.startswith("damaged: game/HELP.PAS") for g in snapshot.gaps))

    def test_damaged_contents_are_never_written(self):
        self.program(uses=["HELP"])
        self.put(ARCHIVE + "/game/HELP.PAS", b"unit help;", kind="damaged", decl="unit", uses=[])
        snapshot, target = self.restore()
        self.assertFalse((target / "game/HELP.PAS").exists())
        self.assertTrue(any(g.startswith("damaged") for g in snapshot.gaps))

    def test_a_trusted_modification_time_is_set(self):
        self.program(mtime="1995-03-02T10:20:30")
        _, target = self.restore()
        self.assertEqual(int((target / "game/MAIN.PAS").stat().st_mtime), int(stamp("1995-03-02T10:20:30")))

    def test_nothing_is_made_executable(self):
        self.program()
        self.put(ARCHIVE + "/game/RUN.EXE", b"MZ", kind="executable")
        _, target = self.restore()
        for path in target.rglob("*"):
            if path.is_file():
                self.assertFalse(path.stat().st_mode & 0o111, path)

    def test_odd_paths_cannot_leave_the_target(self):
        self.program(path=ARCHIVE + "/../../evil/MAIN.PAS", uses=[])
        self.put(ARCHIVE + "/../../evil/COMP.DAT", b"data", kind="unknown")
        snapshot, target = self.restore()
        root = target.resolve()
        found = list(target.rglob("*"))
        self.assertTrue(found)
        for path in found:
            self.assertTrue(path.resolve().is_relative_to(root), path)
        self.assertFalse((self.root / "evil").exists())

    def test_a_non_empty_target_is_refused_and_an_empty_one_is_fine(self):
        self.program()
        snapshot = self.plan()
        target = self.root / "out"
        target.mkdir()
        (target / "mine.txt").write_text("keep")
        with self.assertRaises(ValueError):
            write_snapshot(snapshot, self.ws, target)
        self.assertEqual(self.files(target), ["mine.txt"])
        (target / "mine.txt").unlink()
        write_snapshot(snapshot, self.ws, target)
        self.assertIn("game/MAIN.PAS", self.files(target))

    def test_planning_writes_nothing(self):
        self.program(uses=["HELP"])
        self.unit(ARCHIVE + "/game/HELP.PAS")
        self.plan()
        self.assertFalse((self.root / "out").exists())


class Mixed(RestoreCase):
    def test_compiled_units_of_different_compiler_versions_are_reported(self):
        self.program(uses=["A", "B"])
        self.put(ARCHIVE + "/game/A.TPU", b"TPUQ....", kind="compiled")
        self.put(ARCHIVE + "/game/B.TPU", b"TPU5....", kind="compiled")
        gaps = self.plan().gaps
        self.assertTrue(any(g.startswith("mixed compiler versions") and "TPU5" in g and "TPUQ" in g for g in gaps))

    def test_one_compiler_version_is_fine(self):
        self.program(uses=["A", "B"])
        self.put(ARCHIVE + "/game/A.TPU", b"TPUQ....", kind="compiled")
        self.put(ARCHIVE + "/game/B.TPU", b"TPUQ....2", kind="compiled")
        self.assertEqual(self.plan().gaps, [])


class Manifest(RestoreCase):
    def test_it_starts_with_the_gaps_and_lists_every_file_with_hash_and_origin(self):
        self.program(uses=["GONE", "CRT", "HELP"])
        help_hash = self.unit(ARCHIVE + "/game/HELP.PAS")
        snapshot, target = self.restore()
        text = (target / "MANIFEST.TXT").read_text(encoding="utf-8")
        self.assertLess(text.index("INCOMPLETE"), text.index("game/HELP.PAS"))
        self.assertLess(text.index("missing unit: GONE"), text.index("game/HELP.PAS"))
        self.assertIn(f"{help_hash}  game/HELP.PAS  beside the program", text)
        self.assertIn("Standard units, not written: CRT", text)
        self.assertEqual(manifest_text(snapshot), text)

    def test_a_complete_snapshot_says_so(self):
        self.program()
        _, target = self.restore()
        self.assertIn("complete", (target / "MANIFEST.TXT").read_text(encoding="utf-8").lower())

    def test_a_checksum_failure_found_while_writing_reaches_the_manifest(self):
        self.program(uses=["HELP"])
        digest = self.unit(ARCHIVE + "/game/HELP.PAS")
        blob_path(self.ws, digest).write_bytes(b"tampered")
        _, target = self.restore()
        self.assertIn("damaged: game/HELP.PAS", (target / "MANIFEST.TXT").read_text(encoding="utf-8"))


class CommandLine(RestoreCase):
    def run_cli(self, *args):
        return main(["--workspace", str(self.ws), "--config", str(self.root / "none.toml"), "restore", *args])

    def test_a_complete_restore_exits_with_zero(self):
        self.program()
        self.conn.commit()
        self.assertEqual(self.run_cli("MAIN.PAS", "--out", str(self.root / "out")), 0)
        self.assertTrue((self.root / "out" / "game" / "MAIN.PAS").is_file())

    def test_gaps_give_a_non_zero_exit_but_the_folder_is_written(self):
        self.program(uses=["GONE"])
        self.conn.commit()
        self.assertEqual(self.run_cli("MAIN.PAS", "--out", str(self.root / "out")), 1)
        self.assertTrue((self.root / "out" / "MANIFEST.TXT").is_file())

    def test_several_places_need_a_choice_and_nothing_is_written_before_it(self):
        digest = self.program(path="T/ONE.RAR!/MAIN.PAS")
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", "T/TWO.RAR!/MAIN.PAS", "MAIN.PAS", None, 0, 0),
        )
        self.conn.commit()
        self.assertEqual(self.run_cli("MAIN.PAS", "--out", str(self.root / "out")), 1)
        self.assertFalse((self.root / "out").exists())
        self.assertEqual(self.run_cli("MAIN.PAS", "--out", str(self.root / "out"), "--place", "2"), 0)

    def test_a_dry_run_writes_nothing_and_unknown_programs_are_reported(self):
        self.program()
        self.conn.commit()
        self.assertEqual(self.run_cli("MAIN.PAS", "--out", str(self.root / "out"), "--dry-run"), 0)
        self.assertFalse((self.root / "out").exists())
        self.assertEqual(self.run_cli("NOPE.PAS", "--out", str(self.root / "out")), 1)


if __name__ == "__main__":
    unittest.main()
