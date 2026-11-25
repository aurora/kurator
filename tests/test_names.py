import struct
import sys
import tempfile
import unittest
import zlib
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.aigate import _is_sensitive
from kurator.classify import classify
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.namecodec import AUTO, NameResolver, build_name_rules, check_names_encoding, decode_name
from kurator.names import (
    analyse, archive_encoding, backfill_raw, choose_names, clear_names_choice, format_report, preview_names, stale_patterns,
)
from kurator.ownerdata import export_all, import_all
from kurator.rawnames import NameIndex, decode_auto, fallback_raw
from kurator.salvage import process_all, salvage_zip
from kurator.scan import scan_source

QUIET = lambda *_: None
DATA = b"hello world\n"


def raw_zip(entries: list[tuple[bytes, int]]) -> bytes:
    """A ZIP written byte by byte: each entry is a raw name and the general purpose flags (0x800 = UTF-8 names)."""
    local, central = b"", b""
    for name, flags in entries:
        data = DATA + name  # every entry has a content of its own
        crc = zlib.crc32(data)
        central += struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, flags, 0, 0, 0x21, crc, len(data), len(data), len(name), 0, 0, 0, 0, 0, len(local)
        ) + name
        local += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, flags, 0, 0, 0x21, crc, len(data), len(data), len(name), 0) + name + data
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(central), len(local), 0)
    return local + central + end


class Pipeline(unittest.TestCase):
    config = Config(names=["Jane Doe"])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.src, self.ws = self.tmp / "src", self.tmp / "ws"
        self.src.mkdir()
        self.conn = connect(self.ws)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.conn.close)

    def write(self, rel: str, data: bytes) -> None:
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def run_all(self, config=None):
        config = config or self.config
        scan_source(self.conn, self.ws, "disk", self.src, log=QUIET)
        process_all(self.conn, self.ws, config, log=QUIET)
        classify(self.conn, self.ws, config, log=QUIET)

    def places(self, like="%"):
        return [r["logical_path"] for r in self.conn.execute(
            "SELECT logical_path FROM location WHERE logical_path LIKE ? ORDER BY logical_path", (like,))]

    def archive_hash(self, name):
        return self.conn.execute("SELECT hash FROM location WHERE logical_path=?", (name,)).fetchone()["hash"]


class RawBytes(Pipeline):
    def test_a_name_stored_as_bytes_keeps_its_bytes_and_reads_as_cp437_by_default(self):
        self.write("T/W.ZIP", raw_zip([(b"B\xf6RSE.JPG", 0)]))
        self.run_all()
        row = self.conn.execute("SELECT path, raw FROM archive_member").fetchone()
        self.assertEqual((row["path"], row["raw"]), ("B÷RSE.JPG", b"B\xf6RSE.JPG"))
        self.assertEqual(self.places("T/W.ZIP!/%"), ["T/W.ZIP!/B÷RSE.JPG"])

    def test_a_name_that_the_format_gives_as_unicode_has_no_raw_bytes(self):
        self.write("T/U.ZIP", raw_zip([("Börse€.TXT".encode(), 0x800)]))
        self.run_all()
        row = self.conn.execute("SELECT path, raw FROM archive_member").fetchone()
        self.assertEqual((row["path"], row["raw"]), ("Börse€.TXT", None))

    def test_utf8_bytes_without_the_flag_are_read_as_utf8_by_default(self):
        self.write("T/N.ZIP", raw_zip([("Börse.TXT".encode(), 0)]))
        self.run_all()
        row = self.conn.execute("SELECT path, raw FROM archive_member").fetchone()
        self.assertEqual((row["path"], row["raw"]), ("Börse.TXT", "Börse.TXT".encode()))

    def test_plain_ascii_names_need_no_raw_bytes(self):
        self.write("T/A.ZIP", raw_zip([(b"PLAIN.TXT", 0)]))
        self.run_all()
        self.assertIsNone(self.conn.execute("SELECT raw FROM archive_member").fetchone()["raw"])

    def test_a_loose_file_name_that_is_not_utf8_keeps_its_bytes(self):
        (self.src / "T").mkdir()
        with open(str(self.src).encode() + b"/T/K\xf6NIG.TXT", "wb") as handle:
            handle.write(b"y")
        self.run_all()
        row = self.conn.execute("SELECT path, raw FROM occurrence").fetchone()
        self.assertEqual((row["path"], row["raw"]), ("T/K÷NIG.TXT", b"T/K\xf6NIG.TXT"))


class Decoding(Pipeline):
    def setUp(self):
        super().setUp()
        self.write("T/W.ZIP", raw_zip([(b"B\xf6RSE.JPG", 0)]))
        self.run_all()
        self.digest = self.archive_hash("T/W.ZIP")

    def rebuilt(self, config):
        classify(self.conn, self.ws, config, log=QUIET)
        return self.places("T/W.ZIP!/%")

    def test_a_rule_reads_the_names_of_the_archives_it_matches(self):
        config = replace(self.config, names_rules=[{"pattern": "T/**", "encoding": "cp1252"}])
        self.assertEqual(self.rebuilt(config), ["T/W.ZIP!/BöRSE.JPG"])

    def test_a_rule_can_be_limited_to_a_source(self):
        other = replace(self.config, names_rules=[{"pattern": "T/**", "encoding": "cp1252", "source": "elsewhere"}])
        self.assertEqual(self.rebuilt(other), ["T/W.ZIP!/B÷RSE.JPG"])

    def test_the_default_applies_where_no_rule_matches(self):
        self.assertEqual(self.rebuilt(replace(self.config, names_default="cp1252")), ["T/W.ZIP!/BöRSE.JPG"])

    def test_the_owners_choice_beats_a_rule_and_survives_a_rebuild(self):
        rule = replace(self.config, names_rules=[{"pattern": "T/**", "encoding": "cp850"}])
        choose_names(self.conn, self.ws, rule, self.digest, "cp1252")
        self.assertEqual(self.places("T/W.ZIP!/%"), ["T/W.ZIP!/BöRSE.JPG"])
        self.assertEqual(self.rebuilt(rule), ["T/W.ZIP!/BöRSE.JPG"])
        self.assertEqual(archive_encoding(self.conn, rule, self.digest), ("cp1252", "choice"))
        clear_names_choice(self.conn, self.ws, rule, self.digest)
        self.assertEqual(self.places("T/W.ZIP!/%"), ["T/W.ZIP!/B÷RSE.JPG"])  # byte F6 is "÷" in cp850 as in cp437
        self.assertEqual(archive_encoding(self.conn, rule, self.digest)[1], "rule 1")

    def test_the_path_under_the_default_reading_is_kept_for_sensitive_patterns(self):
        config = replace(self.config, names_default="cp1252", sensitive_patterns=["B÷RSE"])
        classify(self.conn, self.ws, config, log=QUIET)
        row = self.conn.execute("SELECT logical_path, default_path, names_encoding FROM location WHERE logical_path LIKE '%JPG'").fetchone()
        self.assertEqual((row["logical_path"], row["default_path"], row["names_encoding"]), ("T/W.ZIP!/BöRSE.JPG", "T/W.ZIP!/B÷RSE.JPG", "cp1252"))
        self.assertFalse(any(r.search(row["logical_path"]) for r in config.sensitive_regexes()))
        member = self.conn.execute("SELECT hash FROM archive_member").fetchone()["hash"]
        self.assertTrue(_is_sensitive(self.conn, config, member))

    def test_a_path_under_the_default_reading_is_left_empty_when_it_is_the_same(self):
        row = self.conn.execute("SELECT default_path, names_encoding FROM location WHERE logical_path LIKE '%JPG'").fetchone()
        self.assertEqual((row["default_path"], row["names_encoding"]), (None, None))

    def test_a_choice_for_something_that_is_not_an_archive_is_refused(self):
        with self.assertRaises(ValueError):
            choose_names(self.conn, self.ws, self.config, "0" * 64, "cp1252")
        with self.assertRaises(ValueError):
            choose_names(self.conn, self.ws, self.config, self.digest, "nonsense")

    def test_the_preview_shows_names_that_would_change(self):
        self.assertEqual(preview_names(self.conn, self.config, self.digest, "cp1252"), [("B÷RSE.JPG", "BöRSE.JPG")])
        self.assertEqual(preview_names(self.conn, self.config, self.digest, "cp437"), [])

    def test_lineages_follow_a_choice_without_a_separate_classify(self):
        self.write("T/P.ZIP", raw_zip([(b"K\xf6NIG.PAS", 0)]))
        self.run_all()
        digest = self.archive_hash("T/P.ZIP")
        names = lambda: [r["name"] for r in self.conn.execute("SELECT name FROM family")]
        self.assertEqual(names(), ["K÷NIG"])
        choose_names(self.conn, self.ws, self.config, digest, "cp1252")
        self.assertEqual(names(), ["KÖNIG"])
        clear_names_choice(self.conn, self.ws, self.config, digest)
        self.assertEqual(names(), ["K÷NIG"])

    def test_decisions_stay_where_they_are_when_names_change(self):
        member = self.conn.execute("SELECT hash FROM archive_member").fetchone()["hash"]
        self.conn.execute("INSERT INTO decision VALUES (?,?,?,?)", (member, "own", None, "2026-01-01T00:00:00"))
        choose_names(self.conn, self.ws, self.config, self.digest, "cp1252")
        classify(self.conn, self.ws, self.config, log=QUIET)
        self.assertEqual(self.conn.execute("SELECT authorship FROM decision WHERE hash=?", (member,)).fetchone()[0], "own")


class Manifests(Pipeline):
    def setUp(self):
        super().setUp()
        self.write("T/W.ZIP", raw_zip([(b"B\xf6RSE.JPG", 0), (b"PLAIN.TXT", 0)]))
        self.write("T/ASCII.ZIP", raw_zip([(b"PLAIN2.TXT", 0)]))
        self.run_all()

    def test_a_place_keeps_the_whole_path_as_stored_when_a_name_in_it_is_bytes(self):
        rows = {r["logical_path"]: r["name_raw"] for r in self.conn.execute("SELECT logical_path, name_raw FROM location")}
        self.assertEqual(rows["T/W.ZIP!/B÷RSE.JPG"], b"T/W.ZIP!/B\xf6RSE.JPG")
        self.assertIsNone(rows["T/W.ZIP!/PLAIN.TXT"])
        self.assertIsNone(rows["T/ASCII.ZIP!/PLAIN2.TXT"])
        self.assertIsNone(rows["T/W.ZIP"])

    def test_the_tidy_manifest_gives_the_bytes_as_hex(self):
        from kurator.tidywrite import plan_tree, write_tree

        plan = plan_tree(self.conn, self.config)
        out = self.tmp / "tidy"
        write_tree(plan, self.ws, out)
        lines = (out / "TIDY-MANIFEST.tsv").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].endswith("first place bytes (hex)"))
        hexes = {line.split("\t")[4]: line.split("\t")[6] for line in lines[1:]}
        self.assertEqual(hexes["T/W.ZIP!/B÷RSE.JPG"], b"T/W.ZIP!/B\xf6RSE.JPG".hex())
        self.assertEqual(hexes["T/W.ZIP!/PLAIN.TXT"], "")

    def test_the_restore_manifest_names_the_stored_path(self):
        from kurator.restore import Place, Snapshot, manifest_text

        raw = b"T/W.ZIP!/B\xf6RSE.PAS"
        text = manifest_text(Snapshot(Place("a" * 64, "disk", "T/W.ZIP!/B÷RSE.PAS", "B÷RSE.PAS", None, None, raw.hex())))
        self.assertIn(f"Found at, as stored (hex): {raw.hex()}", text)
        plain = manifest_text(Snapshot(Place("a" * 64, "disk", "T/X.PAS", "X.PAS", None, None)))
        self.assertNotIn("as stored", plain)


class Report(Pipeline):
    def setUp(self):
        super().setUp()
        self.write("T/W.ZIP", raw_zip([(b"B\xf6RSE.JPG", 0), (b"PLAIN.TXT", 0)]))
        self.write("T/D.ZIP", raw_zip([("Börse.TXT".encode(), 0)]))
        self.run_all()

    def test_the_report_lists_archives_with_names_above_127(self):
        analysis = analyse(self.conn, self.config)
        self.assertEqual([(a.path, a.names, a.utf8) for a in analysis.archives], [("T/D.ZIP", 1, 1), ("T/W.ZIP", 1, 0)])
        text = format_report(analysis)
        self.assertIn("T/W.ZIP", text)
        self.assertIn("B÷RSE.JPG", text)

    def test_the_report_counts_names_that_have_no_raw_bytes(self):
        self.conn.execute("UPDATE archive_member SET raw=NULL")
        self.assertEqual(analyse(self.conn, self.config).without_raw, 2)
        self.assertIn("kurator names --backfill", format_report(analyse(self.conn, self.config)))

    def test_backfill_finds_the_bytes_again_from_a_listing(self):
        self.conn.execute("UPDATE archive_member SET raw=NULL")
        found, unmatched = backfill_raw(self.conn, self.ws, log=QUIET)
        self.assertEqual((found, unmatched), (2, 0))
        raws = {r["path"]: r["raw"] for r in self.conn.execute("SELECT path, raw FROM archive_member")}
        self.assertEqual(raws["B÷RSE.JPG"], b"B\xf6RSE.JPG")

    def test_a_rule_that_matches_no_archive_is_reported(self):
        config = replace(self.config, names_rules=[{"pattern": "NOWHERE/**", "encoding": "cp1252"}])
        self.assertEqual(analyse(self.conn, config).unmatched_rules, ["NOWHERE/**"])
        self.assertEqual(stale_patterns(self.conn, config), ["[[names.rules]] NOWHERE/**"])


class Classification(unittest.TestCase):
    def test_the_two_listings_tell_stored_bytes_from_unicode(self):
        index = NameIndex.from_pairs([("B÷RSE.JPG", "BöRSE.JPG"), ("Börse€.TXT", "Börse€.TXT"), ("PLAIN.TXT", "PLAIN.TXT")])
        self.assertEqual(index.raw_of(b"B\xf6RSE.JPG"), b"B\xf6RSE.JPG")  # a tool that writes the bytes
        self.assertEqual(index.raw_of("BöRSE.JPG".encode()), b"B\xf6RSE.JPG")  # unar, read as ISO-8859-1
        self.assertIsNone(index.raw_of("Börse€.TXT".encode()))
        self.assertIsNone(index.raw_of(b"PLAIN.TXT"))

    def test_without_a_match_bytes_that_are_not_utf8_are_raw(self):
        self.assertEqual(fallback_raw(b"a\xf6b"), b"a\xf6b")
        self.assertIsNone(fallback_raw("aöb".encode()))
        self.assertIsNone(NameIndex().raw_of("aöb".encode()))

    def test_the_default_reading(self):
        self.assertEqual(decode_auto(b"B\xf6RSE"), "B÷RSE")
        self.assertEqual(decode_auto("Börse".encode()), "Börse")
        self.assertEqual(decode_name(b"B\xf6RSE", "cp1252"), "BöRSE")
        self.assertEqual(decode_name(b"B\xf6RSE", AUTO), "B÷RSE")


class ZipSalvage(unittest.TestCase):
    def test_salvage_follows_the_utf8_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.zip"
            path.write_bytes(raw_zip([(b"B\xf6RSE.JPG", 0), ("Börse€.TXT".encode(), 0x800), (b"PLAIN.TXT", 0)]))
            out = Path(tmp) / "out"
            out.mkdir()
            found = {r.path: r.raw for r in salvage_zip(path, out, 1 << 20)}
        self.assertEqual(found, {"B÷RSE.JPG": b"B\xf6RSE.JPG", "Börse€.TXT": None, "PLAIN.TXT": None})


class Settings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "k.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    def test_nothing_set_means_auto_and_no_rules(self):
        config = Config()
        self.assertEqual((config.names_default, config.names_rules), ("auto", []))

    def test_the_section_is_read(self):
        config = self.load('[names]\ndefault = "AUTO"\n[[names.rules]]\npattern = "WIN/**"\nencoding = "CP1252"\nsource = "disk"\n')
        self.assertEqual(config.names_default, "auto")
        self.assertEqual(config.names_rules, [{"pattern": "WIN/**", "encoding": "cp1252", "source": "disk"}])

    def test_a_wrong_setting_is_an_error(self):
        for text in ('[names]\ndefault = "nonsense"\n', '[[names.rules]]\npattern = "x"\nencoding = "nonsense"\n', '[[names.rules]]\nencoding = "cp437"\n'):
            with self.assertRaises(ValueError, msg=text):
                self.load(text)

    def test_names_encodings_are_checked(self):
        self.assertEqual(check_names_encoding(" Auto "), "auto")
        self.assertEqual(check_names_encoding("CP1252"), "cp1252")
        with self.assertRaises(ValueError):
            check_names_encoding("rot13")

    def test_the_default_and_the_rules_find_an_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp))
            try:
                resolver = NameResolver(conn, build_name_rules([{"pattern": "A/**", "encoding": "cp850"}]), "cp1252")
                self.assertEqual(resolver.for_archive("h" * 64, "disk", "A/X.ZIP"), ("cp850", "rule 1"))
                self.assertEqual(resolver.for_archive("h" * 64, "disk", "B/X.ZIP"), ("cp1252", "default"))
                self.assertEqual(resolver.for_loose("disk", "A/K.TXT"), "cp850")
            finally:
                conn.close()


class OwnerData(Pipeline):
    def test_the_choice_is_exported_and_imported(self):
        self.write("T/W.ZIP", raw_zip([(b"B\xf6RSE.JPG", 0)]))
        self.run_all()
        digest = self.archive_hash("T/W.ZIP")
        choose_names(self.conn, self.ws, self.config, digest, "cp1252")
        exported = export_all(self.conn)
        self.assertEqual([r["encoding"] for r in exported["names_choices"]], ["cp1252"])
        self.conn.execute("DELETE FROM names_choice")
        report = import_all(self.conn, exported, self.ws)
        self.assertEqual(report.taken["names_choices"], 1)
        self.assertEqual(self.conn.execute("SELECT encoding FROM names_choice").fetchone()[0], "cp1252")

    def test_a_wrong_choice_in_a_file_is_skipped(self):
        report = import_all(self.conn, {"names_choices": [{"hash": "a" * 64, "encoding": "nonsense", "chosen_at": "2026-01-01T00:00:00"}]}, self.ws)
        self.assertEqual(report.skipped["names_choices"], 1)


if __name__ == "__main__":
    unittest.main()
