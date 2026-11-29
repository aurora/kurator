import io
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.archive import extract, sniff_format
from kurator.classify import classify
from kurator.config import Config
from kurator.db import connect
from kurator.pascal import looks_like_pascal, parse_pascal
from kurator.report import write_report
from kurator.salvage import _failed_names, _key, process_all, salvage_zip
from kurator.scan import scan_source

CONFIG = Config(names=["Jane Doe", "jdoe"], groups=["CREW"], sensitive_patterns=["/LETTERS/"])
OWN_V1 = "{ (c) 1995 by Jane Doe }\r\nUNIT MWORDS;\r\nINTERFACE\r\nUSES CRT, DOS;\r\nFUNCTION A:Byte;\r\nIMPLEMENTATION\r\nFUNCTION A:Byte;\r\nBEGIN\r\nEND;\r\nEND.\r\n"
OWN_V2 = OWN_V1.replace("FUNCTION A:Byte;\r\nIMPLEMENTATION", "FUNCTION A:Byte;\r\nFUNCTION B:Byte;\r\nIMPLEMENTATION")
FOREIGN = "{ (c) 1996 by Someone Else }\r\nUNIT MWORDS;\r\nINTERFACE\r\nCONST Totally=1;\r\nDifferent=2;\r\nIMPLEMENTATION\r\nEND.\r\n"


def make_zip(entries: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class Pipeline(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.src = self.tmp / "src"
        self.ws = self.tmp / "ws"
        self.src.mkdir()
        self.conn = connect(self.ws)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.conn.close)

    def write(self, rel: str, data) -> None:
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())

    def run_all(self):
        scan_source(self.conn, self.ws, "a", self.src, log=lambda *_: None)
        stats = process_all(self.conn, self.ws, CONFIG, log=lambda *_: None)
        classify(self.conn, self.ws, CONFIG, log=lambda *_: None)
        return stats

    def paths(self, name: str) -> list[str]:
        return sorted(
            r["logical_path"] for r in self.conn.execute("SELECT logical_path FROM location WHERE name=?", (name,))
        )

    def test_nested_archive_keeps_exact_origin(self):
        inner = make_zip({"LIB/MWORDS.PAS": OWN_V1})
        self.write("VOL1/CODE.ZIP", make_zip({"INNER.ZIP": inner}))
        self.run_all()
        self.assertEqual(self.paths("MWORDS.PAS"), ["VOL1/CODE.ZIP!/INNER.ZIP!/LIB/MWORDS.PAS"])

    def test_duplicates_are_stored_once_but_all_locations_are_kept(self):
        self.write("A/MWORDS.PAS", OWN_V1)
        self.write("B/MWORDS.PAS", OWN_V1)
        self.write("C.ZIP", make_zip({"MWORDS.PAS": OWN_V1}))
        self.run_all()
        self.assertEqual(self.paths("MWORDS.PAS"), ["A/MWORDS.PAS", "B/MWORDS.PAS", "C.ZIP!/MWORDS.PAS"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM blob WHERE kind='source'").fetchone()[0], 1)

    def test_same_archive_twice_is_extracted_once_and_listed_for_both(self):
        data = make_zip({"X.TXT": "hello"})
        self.write("ONE/X.ZIP", data)
        self.write("TWO/X.ZIP", data)
        self.assertEqual(self.run_all(), {"ok": 1})
        self.assertEqual(self.paths("X.TXT"), ["ONE/X.ZIP!/X.TXT", "TWO/X.ZIP!/X.TXT"])

    def test_rescan_is_idempotent(self):
        self.write("X.ZIP", make_zip({"X.TXT": "hello"}))
        self.run_all()
        self.assertEqual(self.run_all(), {})
        self.assertEqual(self.paths("X.TXT"), ["X.ZIP!/X.TXT"])

    def test_versions_and_same_name_lineages(self):
        self.write("A/MWORDS.PAS", OWN_V1)
        self.write("B/MWORDS.PAS", OWN_V2)
        self.write("C/MWORDS.PAS", FOREIGN)
        self.run_all()
        rows = self.conn.execute(
            "SELECT f.lineage, COUNT(*) AS n FROM family f JOIN family_member m ON m.family_id=f.id WHERE f.name='MWORDS' GROUP BY f.id ORDER BY n DESC"
        ).fetchall()
        self.assertEqual([r["n"] for r in rows], [2, 1])

    def test_authorship(self):
        self.write("OWN/A.PAS", OWN_V1)
        self.write("OWN/NOMARK.PAS", "UNIT NOMARK;\r\nINTERFACE\r\nIMPLEMENTATION\r\nEND.\r\n")
        self.write("OTHER/B.PAS", FOREIGN)
        self.write("GRP/C.PAS", "{ (c) 1996 by CREW }\r\nPROGRAM C;\r\nBEGIN\r\nEND.\r\n")
        self.write("NONE/D.PAS", "PROGRAM D;\r\nBEGIN\r\nEND.\r\n")
        self.run_all()
        got = {
            r["name"]: r["authorship"]
            for r in self.conn.execute("SELECT l.name, b.authorship FROM location l JOIN blob b ON b.hash=l.hash")
        }
        self.assertEqual(got, {
            "A.PAS": "own", "NOMARK.PAS": "likely_own", "B.PAS": "third_party", "C.PAS": "group", "D.PAS": None,
        })

    def test_field_named_autor_is_no_authorship_mark(self):
        self.write("X/REC.PAS", "PROGRAM REC;\r\nVAR\r\n  autor : string[30];\r\nBEGIN\r\nEND.\r\n")
        self.run_all()
        self.assertIsNone(self.conn.execute("SELECT authorship FROM blob").fetchone()[0])

    def test_authorship_spreads_through_family_without_own_mark(self):
        body = "UNIT LIB;\r\nINTERFACE\r\nFUNCTION A:Byte;\r\nFUNCTION B:Byte;\r\nFUNCTION C:Byte;\r\nIMPLEMENTATION\r\nEND.\r\n"
        self.write("P/OWN.PAS", OWN_V1)
        self.write("P/LIB.PAS", body)
        self.write("ELSEWHERE/LIB.PAS", body.replace("FUNCTION C:Byte;", "FUNCTION C:Word;"))
        self.run_all()
        got = {r["logical_path"]: r["authorship"] for r in self.conn.execute(
            "SELECT l.logical_path, b.authorship FROM location l JOIN blob b ON b.hash=l.hash")}
        self.assertEqual(got["ELSEWHERE/LIB.PAS"], "likely_own")

    def test_backup_with_pascal_content_counts_as_source_version(self):
        self.write("X/MWORDS.PAS", OWN_V2)
        self.write("X/MWORDS.BAK", OWN_V1)
        self.run_all()
        row = self.conn.execute(
            "SELECT b.kind, b.language FROM blob b JOIN location l ON l.hash=b.hash WHERE l.name='MWORDS.BAK'"
        ).fetchone()
        self.assertEqual((row["kind"], row["language"]), ("source", "pascal"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM family_member").fetchone()[0], 2)

    FRAGMENT = "  total := total + 1;\r\n  WriteLn(total);\r\n"  # nothing in it says which language this is

    def kind_of(self, path):
        row = self.conn.execute(
            "SELECT b.kind, b.language FROM blob b JOIN location l ON l.hash=b.hash WHERE l.logical_path=?", (path,)
        ).fetchone()
        return row["kind"], row["language"]

    def test_a_text_backup_beside_its_source_takes_the_language_of_that_file(self):
        self.write("A/COUNT.PAS", OWN_V1)
        self.write("A/COUNT.BAK", self.FRAGMENT)
        self.write("B.ZIP", make_zip({"SUB/Tally.inc": "const a = 1;\r\n", "SUB/TALLY.OLD": self.FRAGMENT + " "}))
        self.run_all()
        self.assertEqual(self.kind_of("A/COUNT.BAK"), ("source", "pascal"))
        self.assertEqual(self.kind_of("B.ZIP!/SUB/TALLY.OLD"), ("source", "include"))

    def test_a_backup_without_its_source_beside_it_stays_a_backup(self):
        self.write("A/COUNT.BAK", self.FRAGMENT)
        self.write("B/COUNT.PAS", OWN_V1)  # another folder
        self.write("A/OTHER.PAS", OWN_V2)  # another name
        self.write("C/TWO.BAK", self.FRAGMENT + "  ")  # two languages beside it: no way to tell
        self.write("C/TWO.PAS", OWN_V1 + " ")
        self.write("C/TWO.ASM", "mov ax, 1\r\n")
        self.write("D/BIN.BAK", bytes(range(256)) * 4)
        self.write("D/BIN.PAS", FOREIGN)
        self.run_all()
        for path in ("A/COUNT.BAK", "C/TWO.BAK"):
            self.assertEqual(self.kind_of(path), ("backup", None), path)
        self.assertNotEqual(self.kind_of("D/BIN.BAK")[0], "source")

    def test_a_content_that_also_has_another_name_is_not_taken_for_source_by_a_sibling(self):
        self.write("A/COUNT.PAS", OWN_V1)
        self.write("A/COUNT.BAK", self.FRAGMENT)
        self.write("E/NOTES.DAT", self.FRAGMENT)  # the same content under a name that is no backup
        self.run_all()
        self.assertNotEqual(self.kind_of("A/COUNT.BAK")[0], "source")

    def test_dos_epoch_date_is_marked_implausible(self):
        import os
        self.write("OLD.TXT", "x")
        os.utime(self.src / "OLD.TXT", (315532800, 315532800))
        self.run_all()
        self.assertEqual(self.conn.execute("SELECT date_ok FROM location").fetchone()[0], 0)

    def test_corrupt_archive_is_reported_and_scan_continues(self):
        self.write("BAD.ZIP", b"PK\x03\x04" + b"garbage" * 20)
        self.write("GOOD.ZIP", make_zip({"G.TXT": "ok"}))
        stats = self.run_all()
        self.assertEqual(stats.get("ok"), 1)
        self.assertEqual(stats.get("failed"), 1)

    def test_report_is_written(self):
        self.write("OWN/MWORDS.PAS", OWN_V1)
        self.write("OWN2/MWORDS.PAS", OWN_V2)
        self.write("X/LETTERS/B.TXT", "Hello")
        self.run_all()
        text = write_report(self.conn, CONFIG, self.ws / "r.md").read_text(encoding="utf-8")
        self.assertIn("## Version families", text)
        self.assertIn("MWORDS", text)

    def test_the_standard_units_in_the_report_come_from_the_configuration(self):
        self.write("OWN/MWORDS.PAS", OWN_V1)
        self.run_all()
        default = write_report(self.conn, CONFIG, self.ws / "a.md").read_text(encoding="utf-8")
        self.assertIn("| CRT | 1 | standard |", default)
        custom = Config(names=CONFIG.names, standard_units=["DOS"])
        text = write_report(self.conn, custom, self.ws / "b.md").read_text(encoding="utf-8")
        self.assertIn("| DOS | 1 | standard |", text)
        self.assertIn("| CRT | 1 | no |", text)


def deflated_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def text_bytes(seed: str, count: int) -> bytes:
    return "".join(f"{seed} Zeile {i}\r\n" for i in range(count)).encode()


class Salvage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.src = self.tmp / "src"
        self.ws = self.tmp / "ws"
        self.src.mkdir()
        self.conn = connect(self.ws)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.conn.close)

    def run_all(self):
        quiet = lambda *_: None
        scan_source(self.conn, self.ws, "a", self.src, log=quiet)
        process_all(self.conn, self.ws, CONFIG, log=quiet)
        classify(self.conn, self.ws, CONFIG, log=quiet)

    def damage(self) -> dict:
        return {r["path"]: dict(r) for r in self.conn.execute("SELECT * FROM damaged_member")}

    def test_truncated_zip_keeps_intact_files_and_marks_fragment(self):
        first, second = text_bytes("A", 3000), text_bytes("B", 3000)
        data = deflated_zip({"FIRST.TXT": first, "SECOND.TXT": second})
        offset = data.find(b"PK\x03\x04", 10)
        (self.src / "CUT.ZIP").write_bytes(data[:offset + 2000])
        self.run_all()

        damage = self.damage()
        self.assertEqual(list(damage), ["SECOND.TXT"])
        self.assertEqual(damage["SECOND.TXT"]["damage"], "fragment")
        self.assertEqual(damage["SECOND.TXT"]["expected_size"], len(second))
        rows = {r["name"]: r for r in self.conn.execute(
            "SELECT l.name, l.damage, b.hash, b.kind FROM location l JOIN blob b ON b.hash=l.hash WHERE l.depth=1")}
        self.assertIsNone(rows["FIRST.TXT"]["damage"])
        self.assertEqual(rows["SECOND.TXT"]["damage"], "fragment")
        self.assertEqual(rows["SECOND.TXT"]["kind"], "damaged")
        fragment = (self.ws / "blobs" / rows["SECOND.TXT"]["hash"][:2] / rows["SECOND.TXT"]["hash"]).read_bytes()
        self.assertTrue(len(fragment) > 100 and second.startswith(fragment))

    def test_flipped_byte_never_counts_as_intact(self):
        content = text_bytes("A", 3000)
        data = bytearray(deflated_zip({"X.TXT": content, "Y.TXT": b"fine"}))
        data[1000] ^= 0xFF
        (self.src / "BAD.ZIP").write_bytes(bytes(data))
        self.run_all()
        damage = self.damage()
        self.assertEqual(list(damage), ["X.TXT"])
        self.assertNotIn("Y.TXT", damage)

    def test_damaged_pascal_is_no_version(self):
        source = (OWN_V1 + "{ " + "Fülltext " * 3000 + " }\r\n").encode("cp437")
        data = deflated_zip({"MWORDS.PAS": source})
        (self.src / "CUT.ZIP").write_bytes(data[:len(data) // 2])
        (self.src / "MWORDS.PAS").write_text(OWN_V2)
        self.run_all()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM family_member").fetchone()[0], 1)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM mark m JOIN location l ON l.hash=m.hash WHERE l.damage IS NOT NULL").fetchone()[0], 0)

    def test_listed_but_lost_file_is_missing(self):
        data = bytearray(deflated_zip({"KEEP.TXT": b"y" * 500, "GONE.TXT": text_bytes("G", 500)}))
        # The local header is unusable, but the central directory still knows the file.
        start = data.find(b"PK\x03\x04", 10)
        data[start:start + 60] = b"X" * 60
        (self.src / "A.ZIP").write_bytes(bytes(data))
        self.run_all()
        damage = self.damage()
        self.assertEqual(damage["GONE.TXT"]["damage"], "missing")
        self.assertEqual(damage["GONE.TXT"]["recovered_size"], 0)
        self.assertNotIn("KEEP.TXT", damage)

    def test_intact_archive_is_not_touched(self):
        (self.src / "A.ZIP").write_bytes(deflated_zip({"A.TXT": b"a" * 100}))
        self.run_all()
        self.assertEqual(self.damage(), {})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM salvage_run").fetchone()[0], 0)

    def test_salvage_is_idempotent(self):
        data = deflated_zip({"A.TXT": text_bytes("A", 3000)})
        (self.src / "CUT.ZIP").write_bytes(data[:len(data) // 2])
        self.run_all()
        before = self.damage()
        self.run_all()
        self.assertEqual(self.damage(), before)

    def test_salvage_zip_reader_works_without_directory_and_stays_in_out(self):
        content = text_bytes("A", 3000)
        data = deflated_zip({"../../EVIL.TXT": content})
        path = self.tmp / "z.zip"
        path.write_bytes(data[:len(data) // 2])
        out = self.tmp / "out"
        out.mkdir()
        results = salvage_zip(path, out, 10**8)
        self.assertEqual(results[0].path, "../../EVIL.TXT")
        self.assertFalse(results[0].intact)
        self.assertTrue(results[0].file.is_relative_to(out))
        self.assertTrue(content.startswith(results[0].file.read_bytes()))

    def test_tool_error_lines_are_understood(self):
        output = (
            "  INTROS/PROBE2.EXE  (18954 B)... Failed! (Wrong checksum)\n"
            "Extracting  o/PICT2.BMP   25% 51%\rPICT2.BMP             - checksum error\n"
            "ERROR: Data Error : DRILL.EXE\n"
        )
        self.assertEqual(_failed_names(output), {"INTROS/PROBE2.EXE", "PICT2.BMP", "DRILL.EXE"})

    def test_names_compare_across_tool_spellings(self):
        self.assertEqual(_key("intros\\■PROBE■.EXE"), _key("INTROS/�PROBE�.EXE"))


class Safety(unittest.TestCase):
    """Archives must not write anything outside their target directory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.job = self.root / "outer" / "job"
        self.job.mkdir(parents=True)
        self.addCleanup(self._tmp.cleanup)

    def files_outside_out(self):
        allowed = (self.job / "out", self.job / "partial")
        return [
            p for p in self.root.rglob("*")
            if p.is_file() and not p.is_symlink() and p.name != "evil.zip"
            and not any(p.is_relative_to(folder) for folder in allowed)
        ]

    def test_path_traversal_stays_inside(self):
        archive = self.root / "evil.zip"
        archive.write_bytes(make_zip({"../../escaped.txt": "x", "/tmp/kurator-absolute-escape.txt": "y", "ok.txt": "z"}))
        result = extract(archive, "zip", 0, self.job, 30, 10**8)
        self.assertEqual(self.files_outside_out(), [])
        self.assertFalse(Path("/tmp/kurator-absolute-escape.txt").exists())
        self.assertEqual(result.status, "ok")

    def test_symlink_member_cannot_write_through(self):
        victim = self.root / "victim"
        victim.mkdir()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, str(victim))
            archive.writestr("link/planted.txt", "x")
        path = self.root / "evil.zip"
        path.write_bytes(buffer.getvalue())
        extract(path, "zip", 0, self.job, 30, 10**8)
        self.assertEqual(list(victim.iterdir()), [])

    def test_size_limit_stops_tool(self):
        path = self.root / "evil.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(4):
                archive.writestr(f"big{index}.bin", b"\0" * 400_000_000)
        result = extract(path, "zip", 0, self.job, 60, 1_000_000)
        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.out_dir)
        self.assertFalse((self.job / "out").exists())


class Parsing(unittest.TestCase):
    def test_uses_ignores_comments_and_strings(self):
        text = "{ uses FAKE; }\nUNIT Foo;\nINTERFACE\nUSES Crt, Dos,\n  Mwords;\nCONST S='uses NOPE;';\nIMPLEMENTATION\nUSES Gridio;\nEND."
        info = parse_pascal(text)
        self.assertEqual((info.decl_kind, info.decl_name), ("unit", "FOO"))
        self.assertEqual(info.uses, ["CRT", "DOS", "MWORDS", "GRIDIO"])

    def test_plain_text_is_not_pascal(self):
        self.assertFalse(looks_like_pascal("Liebe Oma,\nich begin heute den Brief. Ende."))

    def test_sfx_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "X.EXE"
            path.write_bytes(b"MZ" + b"\0" * 200 + make_zip({"A.TXT": "x"}))
            self.assertEqual(sniff_format(path, "X.EXE"), ("zip", 202))
            path.write_bytes(b"MZ" + b"\0" * 200)
            self.assertIsNone(sniff_format(path, "X.EXE"))


if __name__ == "__main__":
    unittest.main()
