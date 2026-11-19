import hashlib
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.annotations import add_annotation, annotations_of, detached_of, export_annotations, reanchor
from kurator.classify import classify
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.encodings import analyse, format_report, group_of, proposals
from kurator.ownerdata import export_all, import_all
from kurator.reencode import choose_encoding, clear_choice, current, preview_change
from kurator.scan import blob_path, scan_source
from kurator.textcodec import (
    Texts, apply_encodings, build_rules, check_encoding, decode, encoding_of, reading_text, resolve,
)

QUIET = lambda *_: None
# Byte 0x9B is a cent sign in cp437 and "ø" in cp850.
NOTICE = b"{ (c) 1995 by Bj\x9brn Nord }\r\nPROGRAM NOTICE;\r\nBEGIN\r\nEND.\r\n"


class Codec(unittest.TestCase):
    def test_names_are_checked_and_made_canonical(self):
        self.assertEqual(check_encoding(" CP437 "), "cp437")
        self.assertEqual(check_encoding("utf8"), "utf-8")
        for bad in ("nonsense", "rot13", "", None, 5):
            with self.assertRaises(ValueError, msg=bad):
                check_encoding(bad)

    def test_decoding_replaces_bad_bytes_unless_it_is_strict(self):
        self.assertEqual(decode(b"a\xffb", "utf-8"), "a�b")
        with self.assertRaises(UnicodeDecodeError):
            decode(b"a\xffb", "utf-8", strict=True)

    def test_the_reading_text_has_lf_line_ends_and_no_control_characters(self):
        self.assertEqual(reading_text(b"a\r\nb\rc\x01d", "cp437"), "a\nb\nc·d")
        self.assertEqual(reading_text(b"Bj\x9brn", "cp850"), "Bjørn")


class Settings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "k.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    def test_nothing_set_means_cp437_and_no_rules(self):
        config = Config()
        self.assertEqual((config.encoding_default, config.encoding_rules), ("cp437", []))

    def test_the_section_is_read_and_names_are_made_canonical(self):
        config = self.load('[encoding]\ndefault = "latin-1"\n[[encoding.rules]]\npattern = "WIN/**"\nencoding = "CP1252"\nsource = "disk"\n')
        self.assertEqual(config.encoding_default, "iso8859-1")
        self.assertEqual(config.encoding_rules, [{"pattern": "WIN/**", "encoding": "cp1252", "source": "disk"}])

    def test_errors_in_the_section_are_errors_when_it_is_loaded(self):
        for text in (
            '[encoding]\ndefault = "nonsense"\n',
            '[[encoding.rules]]\nencoding = "cp850"\n',
            '[[encoding.rules]]\npattern = "A/**"\nencoding = "rot13"\n',
            '[[encoding.rules]]\npattern = "A/**"\n',
            '[[encoding.rules]]\npattern = "A/**"\nencoding = "cp850"\nsource = 5\n',
        ):
            with self.assertRaises(ValueError, msg=text):
                self.load(text)


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)

    def put(self, *places, data=b"x", source="s"):
        digest = hashlib.sha256(data + repr(places).encode()).hexdigest()
        self.conn.execute("INSERT OR IGNORE INTO blob(hash, size, depth) VALUES (?,?,0)", (digest, len(data)))
        for place in places:
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, source, place, place.rsplit("/", 1)[-1], None, 0, 0),
            )
        return digest

    def rules(self, *settings):
        return build_rules([{"pattern": p, "encoding": check_encoding(e), **({"source": s} if s else {})} for p, e, s in settings])


class Resolution(CatalogCase):
    def test_the_default_applies_when_nothing_else_does(self):
        digest = self.put("A/X.TXT")
        self.assertEqual((resolve(conn := self.conn, [], "cp437")[digest].encoding, resolve(conn, [], "cp437")[digest].basis), ("cp437", "default"))

    def test_a_rule_matches_the_logical_path_and_names_its_number(self):
        win, dos = self.put("WIN/X.TXT"), self.put("DOS/X.TXT")
        found = resolve(self.conn, self.rules(("DOS/**", "cp850", None), ("WIN/**", "cp1252", None)), "cp437")
        self.assertEqual((found[win].encoding, found[win].basis), ("cp1252", "rule 2"))
        self.assertEqual((found[dos].encoding, found[dos].basis), ("cp850", "rule 1"))

    def test_the_first_matching_rule_wins(self):
        digest = self.put("WIN/X.TXT")
        found = resolve(self.conn, self.rules(("WIN/**", "cp850", None), ("**", "cp1252", None)), "cp437")
        self.assertEqual(found[digest].encoding, "cp850")

    def test_a_rule_can_be_limited_to_a_source_whatever_its_case(self):
        mine, other = self.put("A/X.TXT", source="Disk"), self.put("A/Y.TXT", source="tape")
        found = resolve(self.conn, self.rules(("A/**", "cp850", "disk")), "cp437")
        self.assertEqual((found[mine].encoding, found[other].encoding), ("cp850", "cp437"))

    def test_archive_members_are_matched_by_their_whole_logical_path(self):
        inside, loose = self.put("T/PACK.RAR!/DOC/A.TXT"), self.put("T/DOC/A.TXT")
        found = resolve(self.conn, self.rules(("T/PACK.RAR!/**", "cp850", None)), "cp437")
        self.assertEqual((found[inside].encoding, found[loose].encoding), ("cp850", "cp437"))

    def test_the_owners_choice_beats_a_rule(self):
        digest = self.put("WIN/X.TXT")
        self.conn.execute("INSERT INTO encoding_choice VALUES (?,?,?)", (digest, "utf-8", "x"))
        found = resolve(self.conn, self.rules(("WIN/**", "cp1252", None)), "cp437")
        self.assertEqual((found[digest].encoding, found[digest].basis), ("utf-8", "choice"))

    def test_places_that_disagree_give_one_encoding_and_name_the_others(self):
        digest = self.put("A/X.TXT", "B/X.TXT")
        found = resolve(self.conn, self.rules(("A/**", "cp850", None), ("B/**", "cp1252", None)), "cp437")
        self.assertEqual((found[digest].encoding, found[digest].others), ("cp850", ["cp1252"]))

    def test_applying_stores_it_and_counts_what_differs_from_the_default(self):
        win, dos = self.put("WIN/X.TXT"), self.put("DOS/X.TXT")
        self.assertEqual(apply_encodings(self.conn, self.rules(("WIN/**", "cp1252", None)), "cp437"), 1)
        stored = {r["hash"]: (r["encoding"], r["encoding_basis"]) for r in self.conn.execute("SELECT * FROM blob")}
        self.assertEqual(stored, {win: ("cp1252", "rule 1"), dos: ("cp437", "default")})
        self.assertEqual(encoding_of(self.conn, win), "cp1252")

    def test_an_unknown_content_reads_as_the_default(self):
        self.assertEqual(encoding_of(self.conn, "f" * 64), "cp437")


class PipelineCase(unittest.TestCase):
    NAMES = ["Bjørn Nord"]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.src, self.ws = self.tmp / "src", self.tmp / "ws"
        self.config = Config(names=self.NAMES, encoding_rules=[{"pattern": "WIN/**", "encoding": "cp850"}])
        for name in ("WIN", "DOS"):
            (self.src / name).mkdir(parents=True)
        (self.src / "WIN" / "NOTICE.PAS").write_bytes(NOTICE)
        (self.src / "DOS" / "OTHER.PAS").write_bytes(NOTICE.replace(b"NOTICE", b"OTHER"))
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)
        scan_source(self.conn, self.ws, "a", self.src, log=QUIET)
        self.classify()

    def classify(self, config=None):
        classify(self.conn, self.ws, config or self.config, log=QUIET)

    def hash_of(self, name):
        return self.conn.execute("SELECT hash FROM location WHERE name=?", (name,)).fetchone()["hash"]

    def row(self, name):
        return self.conn.execute("SELECT * FROM blob WHERE hash=?", (self.hash_of(name),)).fetchone()


class Classify(PipelineCase):
    def test_the_analysis_reads_each_content_in_its_encoding(self):
        self.assertEqual((self.row("NOTICE.PAS")["encoding"], self.row("NOTICE.PAS")["authorship"]), ("cp850", "own"))
        self.assertEqual((self.row("OTHER.PAS")["encoding"], self.row("OTHER.PAS")["authorship"]), ("cp437", "third_party"))

    def test_without_rules_everything_is_read_as_before(self):
        self.classify(replace(self.config, encoding_rules=[]))
        self.assertEqual(self.row("NOTICE.PAS")["authorship"], "third_party")
        self.assertEqual(self.row("NOTICE.PAS")["encoding_basis"], "default")

    def test_the_default_can_be_changed(self):
        self.classify(replace(self.config, encoding_rules=[], encoding_default="cp850"))
        self.assertEqual([r["authorship"] for r in self.conn.execute("SELECT authorship FROM blob WHERE kind='source'")], ["own", "own"])

    def test_texts_loaded_for_rules_and_the_ai_follow_the_encoding(self):
        texts = Texts(self.conn, self.ws)
        self.assertIn("Bjørn", texts.load(self.hash_of("NOTICE.PAS")))
        self.assertIn("Bj¢rn", texts.load(self.hash_of("OTHER.PAS")))
        self.assertIsNone(texts.load("e" * 64))


class Reanchoring(CatalogCase):
    def store(self, data, encoding):
        digest = hashlib.sha256(data).hexdigest()
        self.conn.execute("INSERT OR IGNORE INTO blob(hash, size, depth, encoding) VALUES (?,?,0,?)", (digest, len(data), encoding))
        return digest

    def mark(self, digest, data, encoding, phrase, meaning="author", nth=0):
        text = reading_text(data, encoding)
        start = -1
        for _ in range(nth + 1):
            start = text.index(phrase, start + 1)
        add_annotation(self.conn, digest, text, start, start + len(phrase), meaning, encoding)

    def test_a_marking_is_found_again_in_the_new_reading(self):
        data = b"{ (c) by Bj\x9brn Nord }\r\nUNIT X;\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "Bj¢rn Nord")
        self.assertEqual(reanchor(self.conn, digest, data, "cp850"), (1, 0))
        (note,) = annotations_of(self.conn, digest)
        self.assertEqual((note["text"], note["encoding"]), ("Bjørn Nord", "cp850"))
        self.assertEqual(reading_text(data, "cp850")[note["start"]:note["end"]], "Bjørn Nord")

    def test_offsets_move_when_a_letter_takes_more_than_one_byte(self):
        data = "{ (c) by Jürgen }\r\nÜber alles\r\nUNIT X;\r\n".encode("utf-8")
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "UNIT")
        old = annotations_of(self.conn, digest)[0]["start"]
        self.assertEqual(reanchor(self.conn, digest, data, "utf-8"), (1, 0))
        (note,) = annotations_of(self.conn, digest)
        self.assertEqual(note["start"], old - 2)
        self.assertEqual(reading_text(data, "utf-8")[note["start"]:note["end"]], "UNIT")

    def test_a_marking_across_lines_is_found_with_either_line_end(self):
        data = b"a\r\nbc\r\nde\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "bc\nde", "origin")
        self.assertEqual(reanchor(self.conn, digest, data, "cp850"), (1, 0))

    def test_a_marking_that_is_not_found_exactly_once_is_detached(self):
        data = b"(c) Bj\x9brn\r\n(c) Bj\x9brn\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "Bj¢rn", nth=0)
        self.assertEqual(reanchor(self.conn, digest, data, "cp850"), (0, 1))
        self.assertEqual(annotations_of(self.conn, digest), [])
        (gone,) = detached_of(self.conn, digest)
        self.assertEqual((gone["text"], gone["encoding"], gone["meaning"]), ("Bj¢rn", "cp437", "author"))

    def test_a_year_marking_stays_only_if_it_still_holds_a_year(self):
        data = b"(c) 1995 by X\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "1995", "year")
        self.assertEqual(reanchor(self.conn, digest, data, "utf-16-le"), (0, 1))
        self.assertEqual(annotations_of(self.conn, digest), [])

    def test_a_dry_run_writes_nothing(self):
        data = b"(c) Bj\x9brn\r\nX\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "Bj¢rn")
        self.assertEqual(reanchor(self.conn, digest, data, "cp850", apply=False), (1, 0))
        self.assertEqual(annotations_of(self.conn, digest)[0]["encoding"], "cp437")

    def test_markings_under_the_same_encoding_are_left_alone(self):
        data = b"(c) Bj\x9brn\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "Bj¢rn")
        self.assertEqual(reanchor(self.conn, digest, data, "cp437"), (0, 0))

    def test_two_markings_that_end_up_in_the_same_place_become_one(self):
        data = b"(c) Bj\x9brn Nord\r\n"
        digest = self.store(data, "cp437")
        self.mark(digest, data, "cp437", "Bj¢rn Nord")
        self.conn.execute("UPDATE annotation SET encoding='latin-1'")
        self.mark(digest, data, "cp437", "Bj¢rn Nord")
        self.assertEqual(len(annotations_of(self.conn, digest)), 1)

    def test_an_encoding_the_text_cannot_be_written_in_detaches(self):
        data = "(c) Jürgen\r\n".encode("utf-8")
        digest = self.store(data, "utf-8")
        self.mark(digest, data, "utf-8", "Jürgen")
        self.conn.execute("UPDATE annotation SET text='Ж', before='', after=''")
        self.assertEqual(reanchor(self.conn, digest, data, "cp437"), (0, 1))


class Choosing(PipelineCase):
    def test_a_choice_changes_the_reading_and_what_follows_from_it(self):
        digest = self.hash_of("OTHER.PAS")
        self.assertEqual(self.row("OTHER.PAS")["authorship"], "third_party")
        choose_encoding(self.conn, self.ws, self.config, digest, "cp850")
        row = self.row("OTHER.PAS")
        self.assertEqual((row["encoding"], row["encoding_basis"], row["authorship"], row["proposal"]), ("cp850", "choice", "own", "own"))
        self.assertEqual(current(self.conn, digest), ("cp850", "choice"))
        self.assertEqual(self.conn.execute("SELECT encoding FROM encoding_choice WHERE hash=?", (digest,)).fetchone()[0], "cp850")

    def test_the_result_equals_a_full_classify(self):
        digest = self.hash_of("OTHER.PAS")
        choose_encoding(self.conn, self.ws, self.config, digest, "cp850")
        quick = [tuple(r) for r in self.conn.execute("SELECT hash, kind, language, authorship, proposal, encoding FROM blob ORDER BY hash")]
        marks = [tuple(r) for r in self.conn.execute("SELECT * FROM mark ORDER BY hash, line_no")]
        self.classify()
        self.assertEqual(quick, [tuple(r) for r in self.conn.execute("SELECT hash, kind, language, authorship, proposal, encoding FROM blob ORDER BY hash")])
        self.assertEqual(marks, [tuple(r) for r in self.conn.execute("SELECT * FROM mark ORDER BY hash, line_no")])

    def test_a_choice_survives_a_new_classify(self):
        digest = self.hash_of("OTHER.PAS")
        choose_encoding(self.conn, self.ws, self.config, digest, "cp850")
        self.classify()
        self.assertEqual(self.row("OTHER.PAS")["encoding_basis"], "choice")

    def test_clearing_goes_back_to_the_rules_and_the_default(self):
        digest = self.hash_of("NOTICE.PAS")
        choose_encoding(self.conn, self.ws, self.config, digest, "cp437")
        self.assertEqual(self.row("NOTICE.PAS")["authorship"], "third_party")
        clear_choice(self.conn, self.ws, self.config, digest)
        row = self.row("NOTICE.PAS")
        self.assertEqual((row["encoding"], row["encoding_basis"], row["authorship"]), ("cp850", "rule 1", "own"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM encoding_choice").fetchone()[0], 0)

    def test_markings_move_with_the_choice(self):
        digest = self.hash_of("OTHER.PAS")
        data = blob_path(self.ws, digest).read_bytes()
        text = reading_text(data, "cp437")
        start = text.index("Bj¢rn")
        add_annotation(self.conn, digest, text, start, start + 5, "author", "cp437")
        self.assertEqual(choose_encoding(self.conn, self.ws, self.config, digest, "cp850"), (1, 0))
        self.assertEqual(annotations_of(self.conn, digest)[0]["text"], "Bjørn")

    def test_checking_a_change_writes_nothing(self):
        digest = self.hash_of("OTHER.PAS")
        self.assertEqual(preview_change(self.conn, self.ws, digest, "cp850"), (0, 0))
        self.assertEqual(self.row("OTHER.PAS")["encoding"], "cp437")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM encoding_choice").fetchone()[0], 0)

    def test_a_bad_name_or_a_missing_content_is_an_error_and_changes_nothing(self):
        digest = self.hash_of("OTHER.PAS")
        for bad in ("nonsense", "rot13"):
            with self.assertRaises(ValueError):
                choose_encoding(self.conn, self.ws, self.config, digest, bad)
        with self.assertRaises(ValueError):
            choose_encoding(self.conn, self.ws, self.config, "d" * 64, "cp850")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM encoding_choice").fetchone()[0], 0)

    def test_the_bytes_never_change(self):
        digest = self.hash_of("OTHER.PAS")
        before = blob_path(self.ws, digest).read_bytes()
        choose_encoding(self.conn, self.ws, self.config, digest, "utf-8")
        self.assertEqual(blob_path(self.ws, digest).read_bytes(), before)
        self.assertEqual(hashlib.sha256(before).hexdigest(), digest)


class OwnerData(PipelineCase):
    def test_choices_travel_with_the_owner_data(self):
        digest = self.hash_of("OTHER.PAS")
        choose_encoding(self.conn, self.ws, self.config, digest, "cp850")
        data = json.loads(json.dumps(export_all(self.conn)))
        self.assertEqual([r["encoding"] for r in data["encoding_choices"]], ["cp850"])
        fresh = connect(self.tmp / "fresh")
        self.addCleanup(fresh.close)
        scan_source(fresh, self.tmp / "fresh", "a", self.src, log=QUIET)
        classify(fresh, self.tmp / "fresh", self.config, log=QUIET)
        report = import_all(fresh, data, self.tmp / "fresh")
        self.assertEqual(report.taken["encoding_choices"], 1)
        self.assertEqual(fresh.execute("SELECT encoding, encoding_basis FROM blob WHERE hash=?", (digest,)).fetchone()[:], ("cp850", "choice"))

    def test_bad_choices_are_skipped(self):
        digest = self.hash_of("OTHER.PAS")
        rows = [
            {"hash": digest, "encoding": "rot13", "chosen_at": "x"}, {"hash": "zz", "encoding": "cp850", "chosen_at": "x"},
            {"hash": digest, "encoding": "cp850", "chosen_at": ""}, {"hash": digest, "encoding": "cp850", "chosen_at": "x"},
        ]
        report = import_all(self.conn, {"encoding_choices": rows}, self.ws)
        self.assertEqual((report.taken["encoding_choices"], report.skipped["encoding_choices"]), (1, 3))

    def test_an_export_names_the_encoding_of_each_marking(self):
        digest = self.hash_of("NOTICE.PAS")
        text = reading_text(blob_path(self.ws, digest).read_bytes(), "cp850")
        add_annotation(self.conn, digest, text, 10, 15, "author", "cp850")
        self.assertEqual([r["encoding"] for r in export_annotations(self.conn)], ["cp850"])

    def test_a_marking_from_another_encoding_is_found_again_on_import(self):
        digest = self.hash_of("OTHER.PAS")
        data = blob_path(self.ws, digest).read_bytes()
        start = reading_text(data, "cp437").index("Bj¢rn")
        row = {"hash": digest, "start": start, "end": start + 5, "meaning": "author", "encoding": "cp437", "created_at": "x"}
        choose_encoding(self.conn, self.ws, self.config, digest, "cp850")
        report = import_all(self.conn, {"annotations": [row]}, self.ws, lambda d, enc: reading_text(data, enc))
        self.assertEqual(report.taken["annotations"], 1)
        (note,) = annotations_of(self.conn, digest)
        self.assertEqual((note["text"], note["encoding"]), ("Bjørn", "cp850"))

    def test_an_old_file_without_an_encoding_means_cp437(self):
        digest = self.hash_of("OTHER.PAS")
        data = blob_path(self.ws, digest).read_bytes()
        start = reading_text(data, "cp437").index("Bj¢rn")
        row = {"hash": digest, "start": start, "end": start + 5, "meaning": "author", "created_at": "x"}
        import_all(self.conn, {"annotations": [row]}, self.ws, lambda d, enc: reading_text(data, enc))
        self.assertEqual(annotations_of(self.conn, digest)[0]["text"], "Bj¢rn")


class Report(PipelineCase):
    def make(self, folder, name, data):
        (self.src / folder).mkdir(parents=True, exist_ok=True)
        (self.src / folder / name).write_bytes(data)
        scan_source(self.conn, self.ws, "a", self.src, log=QUIET)
        self.classify()

    def test_groups_are_an_archive_or_a_folder_near_the_top(self):
        self.assertEqual(group_of("s", "T/PACK.RAR!/DOC/A.TXT"), ("s:T/PACK.RAR!/", "T/PACK.RAR!/**"))
        self.assertEqual(group_of("s", "T/dir/sub/A.TXT"), ("s:T/dir/", "T/dir/**"))
        self.assertEqual(group_of("s", "!FONTS.RAR!/a.ttf"), ("s:!FONTS.RAR!/", "!FONTS.RAR!/**"))
        self.assertEqual(group_of("s", "A.TXT"), ("s:(top)", "*"))

    def test_the_report_counts_how_texts_are_read_and_names_the_rules(self):
        analysis = analyse(self.conn, self.ws, self.config)
        self.assertEqual((analysis.default, analysis.rules), ("cp437", 1))
        self.assertEqual(dict(analysis.read_as), {"cp850": 1, "cp437": 1})
        text = format_report(analysis)
        self.assertIn("cp850", text)
        self.assertIn("1 rule(s)", text)

    def test_valid_utf8_with_letters_proposes_a_rule_and_applies_nothing(self):
        for index in range(3):
            self.make("NEW", f"F{index}.PAS", f"{{ (c) Jürgen {index} }}\r\nPROGRAM F{index};\r\n".encode("utf-8"))
        found = proposals(analyse(self.conn, self.ws, self.config))
        self.assertEqual([(g.label, g.pattern, g.utf8, g.high) for g in found], [("a:NEW/", "NEW/**", 3, 3)])
        text = format_report(analyse(self.conn, self.ws, self.config))
        self.assertIn('pattern = "NEW/**"', text)
        self.assertIn('encoding = "utf-8"', text)
        self.assertEqual({r["encoding"] for r in self.conn.execute("SELECT encoding FROM blob WHERE hash IN (SELECT hash FROM location WHERE logical_path LIKE 'NEW/%')")}, {"cp437"})

    def test_fewer_than_three_texts_are_no_proposal(self):
        for index in range(2):
            self.make("NEW", f"F{index}.PAS", f"{{ (c) Jürgen {index} }}\r\nPROGRAM F{index};\r\n".encode("utf-8"))
        self.assertEqual(proposals(analyse(self.conn, self.ws, self.config)), [])

    def test_a_place_that_is_already_read_as_utf8_is_not_proposed(self):
        for index in range(3):
            self.make("NEW", f"F{index}.PAS", f"{{ (c) Jürgen {index} }}\r\nPROGRAM F{index};\r\n".encode("utf-8"))
        config = replace(self.config, encoding_rules=[*self.config.encoding_rules, {"pattern": "NEW/**", "encoding": "utf-8"}])
        self.classify(config)
        self.assertEqual(proposals(analyse(self.conn, self.ws, config)), [])

    def test_plain_ascii_and_other_bytes_are_no_proposal(self):
        self.assertEqual(proposals(analyse(self.conn, self.ws, self.config)), [])

    def test_a_cut_character_at_the_end_of_the_sample_does_not_hide_utf8(self):
        from kurator.encodings import SAMPLE_BYTES, _valid_utf8

        data = ("é" * (SAMPLE_BYTES // 2 + 1)).encode("utf-8")
        self.assertTrue(_valid_utf8(data[:SAMPLE_BYTES - 1], True))
        self.assertFalse(_valid_utf8(data[:SAMPLE_BYTES - 1], False))

    def test_contents_whose_places_the_rules_read_differently_are_listed(self):
        shared = NOTICE.replace(b"NOTICE", b"SHARED")
        for folder in ("WIN", "UNIX"):
            (self.src / folder).mkdir(exist_ok=True)
            (self.src / folder / "SHARED.PAS").write_bytes(shared)
        config = replace(self.config, encoding_rules=[*self.config.encoding_rules, {"pattern": "UNIX/**", "encoding": "latin-1"}])
        self.classify(config)
        scan_source(self.conn, self.ws, "a", self.src, log=QUIET)
        self.classify(config)
        analysis = analyse(self.conn, self.ws, config)
        self.assertEqual([(name, enc) for name, enc in analysis.conflicts], [("SHARED.PAS", ["latin-1", "cp850"])])
        self.assertIn("SHARED.PAS: latin-1, cp850", format_report(analysis))


if __name__ == "__main__":
    unittest.main()
