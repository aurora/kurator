import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.config import Config
from kurator.db import connect
from kurator.scan import blob_path
from kurator.tidywrite import format_plan, plan_tree, write_tree

CONFIG = Config(sensitive_patterns=["/PRIVATE/"])


class TreeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)
        self.out = self.root / "out"

    def put(self, path, data=b"x", kind="executable", paths=(), mtime=None, place=None):
        digest = hashlib.sha256(data).hexdigest()
        target = blob_path(self.ws, digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.conn.execute("INSERT OR IGNORE INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, len(data), 0, kind))
        for index, spot in enumerate((path, *paths)):
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", spot, spot.rsplit("!", 1)[-1].rsplit("/", 1)[-1], mtime if index == 0 else None, int(bool(mtime) and index == 0), 0),
            )
        if place:
            self.conn.execute("INSERT INTO placement VALUES (?,?,?,?,?)", (digest, place[0], place[1], "owner", "x"))
        return digest

    def plan(self, **kwargs):
        return plan_tree(self.conn, CONFIG, **kwargs)

    def build(self, **kwargs):
        plan = self.plan(**kwargs)
        write_tree(plan, self.ws, self.out)
        return plan

    def files(self):
        return sorted(str(p.relative_to(self.out)).replace(os.sep, "/") for p in self.out.rglob("*") if p.is_file())


class Placed(TreeCase):
    def test_a_placed_content_lies_in_its_category_with_the_original_bytes(self):
        data = "Größe\r\n".encode("cp437") + b"\x1a"
        self.put("FDOS/BIN/A.EXE", data, place=("System/FreeDOS", "BIN/A.EXE"))
        self.build()
        self.assertEqual((self.out / "System/FreeDOS/BIN/A.EXE").read_bytes(), data)

    def test_a_content_is_written_once_however_many_places_it_has(self):
        self.put("A/X.EXE", paths=("B/X.EXE", "C/X.EXE"), place=("Cat", "X.EXE"))
        self.build()
        self.assertEqual(self.files()[:1], ["Cat/X.EXE"])
        self.assertEqual(len([f for f in self.files() if f != "TIDY-MANIFEST.tsv"]), 1)

    def test_odd_placements_cannot_leave_the_target(self):
        self.put("A/X.EXE", place=("Cat", "../../evil/X.EXE"))
        self.build()
        root = self.out.resolve()
        for path in self.out.rglob("*"):
            self.assertTrue(path.resolve().is_relative_to(root))
        self.assertFalse((self.root / "evil").exists())

    def test_a_trusted_modification_time_is_set(self):
        self.put("A/X.EXE", mtime="1995-03-02T10:20:30", place=("Cat", "X.EXE"))
        self.build()
        self.assertEqual(int((self.out / "Cat/X.EXE").stat().st_mtime), 794139630)

    def test_nothing_is_made_executable(self):
        self.put("A/X.EXE", b"MZ", place=("Cat", "X.EXE"))
        self.build()
        self.assertFalse((self.out / "Cat/X.EXE").stat().st_mode & 0o111)


class Unsorted(TreeCase):
    def test_contents_without_a_placement_keep_their_layout_under_unsorted(self):
        self.put("T/PACK.RAR!/dir/A.TXT", b"a", "document")
        self.build()
        self.assertIn("_Unsorted/T/PACK.RAR!/dir/A.TXT", self.files())

    def test_an_archive_and_its_members_both_get_a_path_without_a_clash(self):
        self.put("T/!FONTS.RAR", b"archive", "archive")
        self.put("T/!FONTS.RAR!/F.FNT", b"font", "font")
        plan = self.build()
        self.assertEqual(plan.collisions, 0)
        self.assertEqual(
            [f for f in self.files() if f != "TIDY-MANIFEST.tsv"], ["_Unsorted/T/!FONTS.RAR", "_Unsorted/T/!FONTS.RAR!/F.FNT"]
        )

    def test_they_can_be_left_out(self):
        self.put("T/A.TXT", b"a", "document")
        plan = self.build(unsorted=False)
        self.assertEqual(self.files(), ["TIDY-MANIFEST.tsv"])
        self.assertEqual(plan.left_out["not placed"], 1)


class LeftOut(TreeCase):
    def test_damaged_contents_are_never_written(self):
        self.put("A/BAD.EXE", b"bad", "damaged")
        plan = self.build()
        self.assertEqual(self.files(), ["TIDY-MANIFEST.tsv"])
        self.assertEqual(plan.left_out["damaged"], 1)

    def test_sensitive_contents_are_left_out_unless_asked_for(self):
        self.put("T/PRIVATE/LETTER.TXT", b"dear", "text", place=("Documents", "LETTER.TXT"))
        self.put("T/a/COPY.TXT", b"copy", "text", paths=("T/PRIVATE/copy.txt",))
        self.put("T/a/FINE.TXT", b"fine", "text")
        plan = self.build()
        self.assertEqual(self.files(), ["TIDY-MANIFEST.tsv", "_Unsorted/T/a/FINE.TXT"])
        self.assertEqual(plan.left_out["sensitive path"], 2)

    def test_with_the_flag_they_go_to_private_and_say_so(self):
        self.put("T/PRIVATE/LETTER.TXT", b"dear", "text", place=("Documents", "LETTER.TXT"))
        self.build(include_private=True)
        self.assertEqual(self.files(), ["Private/T/PRIVATE/LETTER.TXT", "TIDY-MANIFEST.tsv"])
        self.assertIn("private", (self.out / "TIDY-MANIFEST.tsv").read_text(encoding="utf-8"))

    def test_a_file_whose_bytes_do_not_match_its_hash_is_not_written(self):
        digest = self.put("A/X.EXE", b"original", place=("Cat", "X.EXE"))
        blob_path(self.ws, digest).write_bytes(b"tampered")
        plan = self.build()
        self.assertEqual(self.files(), ["TIDY-MANIFEST.tsv"])
        self.assertEqual(plan.left_out["checksum failed"], 1)


class Collisions(TreeCase):
    def test_two_contents_for_one_path_are_both_written_the_second_with_its_hash_in_the_name(self):
        first = self.put("A/X.EXE", b"one", place=("Cat", "X.EXE"))
        second = self.put("B/X.EXE", b"two", place=("Cat", "X.EXE"))
        plan = self.build()
        names = [f for f in self.files() if f.startswith("Cat/")]
        self.assertEqual(len(names), 2)
        self.assertIn("Cat/X.EXE", names)
        renamed = next(n for n in names if n != "Cat/X.EXE")
        self.assertRegex(renamed, r"^Cat/X~[0-9a-f]{8}\.EXE$")
        self.assertEqual(plan.collisions, 1)
        self.assertIn("name collision", (self.out / "TIDY-MANIFEST.tsv").read_text(encoding="utf-8"))
        self.assertEqual({(self.out / n).read_bytes() for n in names}, {b"one", b"two"})

    def test_which_one_keeps_the_name_does_not_depend_on_the_order_of_insertion(self):
        self.put("A/X.EXE", b"one", place=("Cat", "X.EXE"))
        self.put("B/X.EXE", b"two", place=("Cat", "x.exe"))
        plan = self.plan()
        again = self.plan()
        self.assertEqual([i.target for i in plan.items], [i.target for i in again.items])

    def test_a_file_cannot_be_a_folder_too(self):
        self.put("A/ONE", b"one", place=("Cat", "SPOT"))
        self.put("A/TWO", b"two", place=("Cat", "SPOT/inside.txt"))
        self.build()
        self.assertEqual(len([f for f in self.files() if f.startswith("Cat/")]), 2)


class Manifest(TreeCase):
    def test_it_lists_every_file_with_hash_category_and_origin(self):
        digest = self.put("A/X.EXE", paths=("B/X.EXE",), place=("System/Tools", "X.EXE"))
        self.build()
        lines = (self.out / "TIDY-MANIFEST.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0].split("\t"), ["hash", "path", "category", "places", "first place", "note", "first place bytes (hex)"])
        self.assertEqual(lines[1].split("\t")[:5], [digest, "System/Tools/X.EXE", "System/Tools", "2", "A/X.EXE"])


class Target(TreeCase):
    def test_a_non_empty_target_is_refused_and_a_plan_writes_nothing(self):
        self.put("A/X.EXE", place=("Cat", "X.EXE"))
        plan = self.plan()
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        (self.out / "mine.txt").write_text("keep")
        with self.assertRaises(ValueError):
            write_tree(plan, self.ws, self.out)
        self.assertEqual(self.files(), ["mine.txt"])


class DryRun(TreeCase):
    def test_it_counts_how_things_are_placed_and_what_is_left_out(self):
        self.put("A/X.EXE", place=("System/Tools", "X.EXE"))
        self.put("T/a/B.TXT", b"b", "document")
        self.put("T/PRIVATE/C.TXT", b"c", "text")
        self.put("A/BAD.EXE", b"bad", "damaged")
        text = format_plan(self.plan(), top=5)
        for expected in ("1 placed", "1 unsorted", "System", "_Unsorted", "sensitive path: 1", "damaged: 1"):
            self.assertIn(expected, text)

    def test_an_empty_catalog_does_not_fail(self):
        self.assertIn("0 placed", format_plan(self.plan(), top=5))


if __name__ == "__main__":
    unittest.main()
