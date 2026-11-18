import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.buildability import analyse, format_report
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.pascal import directives
from kurator.scan import blob_path

CONFIG = Config()


class Directives(unittest.TestCase):
    def test_includes_and_objects_are_found_in_both_comment_styles(self):
        text = "{$I defs.inc}\n(*$L fast.obj*)\n{$INCLUDE more.pas} {$LINK  speed.obj}"
        self.assertEqual(directives(text), (["defs.inc", "more.pas"], ["fast.obj", "speed.obj"]))

    def test_switches_are_not_files_and_duplicates_count_once(self):
        self.assertEqual(directives("{$I+} {$I-} {$R-} {$I a.inc} {$I a.inc}"), (["a.inc"], []))

    def test_quotes_are_dropped(self):
        self.assertEqual(directives("{$L 'x.obj'}"), ([], ["x.obj"]))


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.conn = connect(self.ws)
        self.addCleanup(self.conn.close)

    def put(self, path, kind="source", data=b"x", language="pascal", decl=None, uses=None, decl_name=None, source="s"):
        digest = hashlib.sha256(path.encode()).hexdigest()
        target = blob_path(self.ws, digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind, language) VALUES (?,?,?,?,?)", (digest, len(data), 0, kind, language)
        )
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, source, path, path.rsplit("!", 1)[-1].rsplit("/", 1)[-1], None, 0, 0),
        )
        if uses is not None or decl:
            self.conn.execute(
                "INSERT OR IGNORE INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)",
                (digest, decl, decl_name, json.dumps(uses or [])),
            )
        return digest

    def program(self, path, uses, text="", decl="program"):
        return self.put(path, data=text.encode("cp437"), decl=decl, uses=uses, decl_name="APP" if decl else None)

    def unit(self, path, decl_name=None):
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].upper()
        return self.put(path, decl="unit", uses=[], decl_name=decl_name or stem)

    def analysis(self, config=CONFIG):
        return analyse(self.conn, config, self.ws)


class Resolution(CatalogCase):
    def test_each_reference_lands_in_one_tier(self):
        self.program("T/P.RAR!/game/MAIN.PAS", ["SAME", "OTHER", "COMPILED", "CRT", "ELSEWHERE", "GONE"])
        self.unit("T/P.RAR!/game/SAME.PAS")
        self.unit("T/P.RAR!/lib/OTHER.PAS")
        self.put("T/P.RAR!/lib/COMPILED.TPU", kind="compiled", data=b"TPUQ", language=None)
        self.unit("T/Q.RAR!/ELSEWHERE.PAS")
        units = self.analysis().units
        self.assertEqual(
            dict(units), {"folder": 1, "archive": 1, "compiled": 1, "standard": 1, "elsewhere": 1, "missing": 1}
        )

    def test_a_local_unit_with_the_name_of_a_standard_unit_wins_and_is_counted_as_shadowing(self):
        self.program("T/P.RAR!/MAIN.PAS", ["CRT"])
        self.unit("T/P.RAR!/CRT.PAS")
        analysis = self.analysis()
        self.assertEqual(dict(analysis.units), {"folder": 1})
        self.assertEqual(dict(analysis.shadowed), {"CRT": 1})

    def test_without_a_local_unit_the_name_is_the_standard_unit(self):
        self.program("T/P.RAR!/MAIN.PAS", ["CRT"])
        self.unit("T/Q.RAR!/CRT.PAS")  # in another archive: it does not shadow here
        analysis = self.analysis()
        self.assertEqual(dict(analysis.units), {"standard": 1})
        self.assertEqual(dict(analysis.shadowed), {})

    def test_units_are_found_by_file_name_not_by_declared_name(self):
        self.program("T/P.RAR!/MAIN.PAS", ["GRIDLIB"])
        self.unit("T/P.RAR!/TOOLX.PAS", decl_name="GRIDLIB")
        self.assertEqual(dict(self.analysis().units), {"missing": 1})
        self.unit("T/P.RAR!/GRIDLIB.PAS")
        self.assertEqual(dict(self.analysis().units), {"folder": 1})

    def test_names_do_not_depend_on_case(self):
        self.program("T/P.RAR!/MAIN.PAS", ["mixed"])
        self.unit("T/P.RAR!/Mixed.pas")
        self.assertEqual(dict(self.analysis().units), {"folder": 1})

    def test_a_loose_program_sees_only_its_own_folder(self):
        self.program("T/dir/MAIN.PAS", ["NEAR", "FAR"])
        self.unit("T/dir/NEAR.PAS")
        self.unit("T/other/FAR.PAS")
        self.assertEqual(dict(self.analysis().units), {"folder": 1, "elsewhere": 1})

    def test_away_from_the_program_the_same_source_is_told_from_another_one(self):
        self.program("T/P.RAR!/MAIN.PAS", ["NEAR", "FAR", "NONE"])
        self.unit("T/Q.RAR!/NEAR.PAS")
        self.put("X/Z.RAR!/FAR.PAS", decl="unit", uses=[], source="other")
        self.assertEqual(dict(self.analysis().units), {"elsewhere": 1, "other": 1, "missing": 1})

    def test_it_is_counted_whether_a_unit_away_from_the_program_is_unambiguous(self):
        self.program("T/P.RAR!/MAIN.PAS", ["ONCE", "TWICE"])
        self.unit("T/Q.RAR!/ONCE.PAS")
        self.unit("T/Q.RAR!/TWICE.PAS")
        self.unit("T/R.RAR!/TWICE.PAS")
        analysis = self.analysis()
        self.assertEqual((analysis.elsewhere_single, analysis.elsewhere_many), (1, 1))
        self.assertIn("1 have one possible content and 1 have several", format_report(analysis, top=5))

    def test_a_name_with_a_bang_does_not_make_a_loose_file_an_archive_member(self):
        self.program("T/dir/!MAIN.PAS", ["NEAR"])
        self.unit("T/dir/NEAR.PAS")
        self.assertEqual(dict(self.analysis().units), {"folder": 1})

    def test_an_empty_file_does_not_count_as_a_unit(self):
        self.program("T/P.RAR!/MAIN.PAS", ["EMPTY"])
        self.put("T/P.RAR!/EMPTY.PAS", data=b"", decl="unit", uses=[])
        self.assertEqual(dict(self.analysis().units), {"missing": 1})

    def test_a_nested_archive_is_part_of_the_outer_archive(self):
        self.program("T/P.RAR!/MAIN.PAS", ["INNER"])
        self.unit("T/P.RAR!/LIBS.ZIP!/INNER.PAS")
        self.assertEqual(dict(self.analysis().units), {"archive": 1})

    def test_every_place_a_program_was_found_is_judged_on_its_own(self):
        text = "program x;"
        digest = self.program("T/ONE.RAR!/MAIN.PAS", ["LIB"], text)
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", "T/TWO.RAR!/MAIN.PAS", "MAIN.PAS", None, 0, 0),
        )
        self.unit("T/ONE.RAR!/LIB.PAS")
        analysis = self.analysis()
        self.assertEqual(analysis.instances, 2)
        self.assertEqual(dict(analysis.units), {"folder": 1, "elsewhere": 1})
        self.assertEqual(analysis.self_contained, 1)


class Programs(CatalogCase):
    def test_programs_with_and_without_a_header_are_counted_apart(self):
        self.program("T/P.RAR!/A.PAS", ["CRT"])
        self.program("T/P.RAR!/B.PAS", ["CRT"], decl=None)
        self.put("T/P.RAR!/C.INC", decl=None, uses=[])  # a fragment without uses is no program
        self.unit("T/P.RAR!/D.PAS")
        analysis = self.analysis()
        self.assertEqual((analysis.with_header, analysis.without_header, analysis.instances), (1, 1, 2))


class SelfContained(CatalogCase):
    def test_everything_local_or_standard_is_self_contained(self):
        self.program("T/P.RAR!/MAIN.PAS", ["CRT", "LIB"], "{$I defs.inc}\n{$L fast.obj}")
        self.unit("T/P.RAR!/LIB.PAS")
        self.put("T/P.RAR!/DEFS.INC", language="include")
        self.put("T/P.RAR!/FAST.OBJ", kind="compiled", language=None)
        analysis = self.analysis()
        self.assertEqual((analysis.self_contained, analysis.instances), (1, 1))
        self.assertEqual(dict(analysis.includes), {"folder": 1})
        self.assertEqual(dict(analysis.objects), {"folder": 1})
        self.assertEqual(dict(analysis.blockers), {})

    def test_each_kind_of_gap_is_named(self):
        self.program("T/P.RAR!/MAIN.PAS", ["GONE", "AWAY"], "{$I nowhere.inc}\n{$L lost.obj}")
        self.unit("T/Q.RAR!/AWAY.PAS")
        analysis = self.analysis()
        self.assertEqual(analysis.self_contained, 0)
        self.assertEqual(
            dict(analysis.blockers),
            {"missing units": 1, "units only elsewhere": 1, "missing includes": 1, "missing objects": 1},
        )

    def test_a_default_extension_is_added_to_includes_and_objects(self):
        self.program("T/P.RAR!/MAIN.PAS", [], "{$I part}\n{$L fast}")
        self.put("T/P.RAR!/PART.PAS")
        self.put("T/P.RAR!/FAST.OBJ", kind="compiled", language=None)
        self.assertEqual(self.analysis().self_contained, 1)

    def test_a_path_in_an_include_is_reduced_to_the_file_name(self):
        self.program("T/P.RAR!/MAIN.PAS", [], "{$I ..\\inc\\defs.inc}")
        self.put("T/P.RAR!/inc/DEFS.INC", language="include")
        self.assertEqual(dict(self.analysis().includes), {"archive": 1})

    def test_the_most_common_gaps_are_listed_biggest_first(self):
        for index in range(3):
            self.program(f"T/P{index}.RAR!/MAIN.PAS", ["RARE", "COMMON"] if index == 0 else ["COMMON"])
        gaps = self.analysis().missing
        self.assertEqual(gaps.most_common(2), [("COMMON", 3), ("RARE", 1)])


class CompilerVersions(CatalogCase):
    def test_the_header_of_compiled_units_is_counted(self):
        self.put("T/A.TPU", kind="compiled", data=b"TPUQ....", language=None)
        self.put("T/B.TPU", kind="compiled", data=b"TPUQ....", language=None)
        self.put("T/C.TPU", kind="compiled", data=b"TPU5....", language=None)
        self.put("T/D.OBJ", kind="compiled", data=b"\x80xxxx", language=None)
        self.assertEqual(dict(self.analysis().headers), {"TPUQ": 2, "TPU5": 1})

    def test_a_copy_in_two_places_counts_once(self):
        digest = self.put("T/A.TPU", kind="compiled", data=b"TPUQ", language=None)
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "s", "T/B.TPU", "B.TPU", None, 0, 0),
        )
        self.assertEqual(dict(self.analysis().headers), {"TPUQ": 1})


class Standard(CatalogCase):
    def test_the_list_of_standard_units_is_configurable(self):
        self.program("T/P.RAR!/MAIN.PAS", ["MYSTD"])
        config = Config(standard_units=["MYSTD"])
        self.assertEqual(dict(self.analysis(config).units), {"standard": 1})

    def test_the_setting_is_read_from_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text('[build]\nstandard_units = ["mystd", "Other"]\n', encoding="utf-8")
            self.assertEqual(load_config(path).standard_units, ["MYSTD", "OTHER"])
            path.write_text("[build]\nstandard_units = 5\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)
        self.assertIn("CRT", Config().standard_units)


class Report(CatalogCase):
    def test_the_report_names_the_numbers_and_the_gaps(self):
        self.program("T/P.RAR!/MAIN.PAS", ["CRT", "GONE"], "{$L lost.obj}")
        self.put("T/A.TPU", kind="compiled", data=b"TPUQ", language=None)
        text = format_report(self.analysis(), top=5)
        for expected in ("1 with a header", "standard", "missing", "GONE", "TPUQ", "lost.obj", "self-contained", "0 of 1"):
            self.assertIn(expected, text)

    def test_an_empty_catalog_does_not_fail(self):
        self.assertIn("0 with a header", format_report(self.analysis(), top=5))


if __name__ == "__main__":
    unittest.main()
