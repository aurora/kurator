import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.db import connect
from kurator.gaps import GAP_KINDS, format_gaps, gaps_of_kind, undeclared_pascal


class GapCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)
        self.count = 0

    def content(self, kind, names, size=10, language=None, description=None, decl=False):
        self.count += 1
        digest = f"{self.count:064x}"
        self.conn.execute(
            "INSERT INTO blob(hash, size, depth, kind, language, description) VALUES (?,?,?,?,?,?)",
            (digest, size, 0, kind, language, description),
        )
        for name in names:
            self.conn.execute(
                "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
                (digest, "s", f"A/{name}", name, None, 0, 0),
            )
        if language == "pascal":
            self.conn.execute(
                "INSERT INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)",
                (digest, "unit" if decl else None, "X" if decl else None, ""),
            )
        return digest


class GapsOfKind(GapCase):
    def test_groups_by_extension_biggest_first(self):
        self.content("unknown", ["A.XYZ"], 5, description="data")
        self.content("unknown", ["B.XYZ", "B2.XYZ"], 7, description="data")
        self.content("unknown", ["C.QQQ"], 1)
        first, second = gaps_of_kind(self.conn, "unknown")
        self.assertEqual((first.extension, first.contents, first.size), ("XYZ", 2, 12))
        self.assertEqual((second.extension, second.contents), ("QQQ", 1))

    def test_names_without_extension_form_one_group(self):
        self.content("text", ["README", "Makefile"])
        (gap,) = gaps_of_kind(self.conn, "text")
        self.assertEqual(gap.extension, "")

    def test_other_kinds_are_not_listed(self):
        self.content("image", ["A.PCX"])
        self.content("damaged", ["B.XYZ"])
        self.assertEqual(gaps_of_kind(self.conn, "unknown"), [])

    def test_examples_are_capped_and_the_most_common_description_wins(self):
        for index in range(5):
            self.content("unknown", [f"F{index}.DAT"], description="ASCII text" if index else "data")
        (gap,) = gaps_of_kind(self.conn, "unknown")
        self.assertEqual(len(gap.examples), 3)
        self.assertEqual(gap.description, "ASCII text")

    def test_extension_is_upper_case_and_only_the_last_part(self):
        self.content("unknown", ["pack.tar.z"])
        self.assertEqual(gaps_of_kind(self.conn, "unknown")[0].extension, "Z")


class UndeclaredPascal(GapCase):
    def test_lists_pascal_without_a_declaration_only(self):
        self.content("source", ["GOOD.PAS"], language="pascal", decl=True)
        self.content("source", ["PART.INC"], language="pascal")
        self.content("source", ["PART2.INC"], language="pascal")
        self.content("source", ["LIB.C"], language="c")
        (gap,) = undeclared_pascal(self.conn)
        self.assertEqual((gap.extension, gap.contents), ("INC", 2))


class Format(GapCase):
    def test_table_shows_extension_count_size_and_examples_and_respects_top(self):
        self.content("unknown", ["A.XYZ"], 2048, description="data")
        self.content("unknown", ["C.XYZ"], 2048)
        self.content("unknown", ["B.QQQ"], 10)
        text = format_gaps("Unknown", gaps_of_kind(self.conn, "unknown"), top=1)
        self.assertIn("Unknown", text)
        self.assertIn(".XYZ", text)
        self.assertIn("A.XYZ", text)
        self.assertNotIn(".QQQ", text)
        self.assertIn("1 more", text)

    def test_empty_list_says_so(self):
        self.assertIn("nothing", format_gaps("Text", [], top=5).lower())

    def test_all_gap_kinds_are_documented_kinds(self):
        self.assertEqual(set(GAP_KINDS), {"unknown", "text", "backup"})


if __name__ == "__main__":
    unittest.main()
