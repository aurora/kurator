import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.dating import estimate_year, marked_year
from kurator.timeline import YearFilter, period_text, year_bar


class MarkedYear(unittest.TestCase):
    def test_a_bare_year_is_enough_because_a_human_marked_it(self):
        self.assertEqual(marked_year("1991"), 1991)
        self.assertEqual(marked_year("96"), 1996)
        self.assertEqual(marked_year("(c) 1994 by Jane"), 1994)

    def test_latest_year_and_dates(self):
        self.assertEqual(marked_year("1991-1996"), 1996)
        self.assertEqual(marked_year("05.06.96"), 1996)
        self.assertEqual(marked_year("12/24/1995"), 1995)

    def test_no_year(self):
        for text in ("Borland", "v1.95", "45.13.96", "2999", ""):
            self.assertIsNone(marked_year(text), text)


class EstimateYear(unittest.TestCase):
    def year(self, text):
        found = estimate_year(text)
        return found[0] if found else None

    def test_copyright_notice(self):
        self.assertEqual(self.year("{ (c) 1996 by Jane Doe }"), 1996)
        self.assertEqual(self.year("Copyright (C) 1994 Someone"), 1994)

    def test_range_and_two_digit_years_use_the_latest(self):
        self.assertEqual(self.year("(c) 1991-1996, Someone"), 1996)
        self.assertEqual(self.year("(C) 94/95 by Jane"), 1995)

    def test_coded_and_written_notices(self):
        self.assertEqual(self.year("; coded 1997 by Jane"), 1997)
        self.assertEqual(self.year("written in 1993 by somebody"), 1993)

    def test_full_dates(self):
        self.assertEqual(self.year("Datum : 05.06.96"), 1996)
        self.assertEqual(self.year("Date: 4-3-91"), 1991)
        self.assertEqual(self.year("changed 12/24/1995"), 1995)

    def test_evidence_is_the_matching_line(self):
        _, evidence = estimate_year("UNIT X;\n{ (c)   1996 by Jane }\nINTERFACE")
        self.assertEqual(evidence, "{ (c) 1996 by Jane }")

    def test_version_numbers_are_not_years(self):
        self.assertIsNone(self.year("Version 1.95"))
        self.assertIsNone(self.year("v1.2.95 released"))
        self.assertIsNone(self.year("build v2.03.96"))

    def test_impossible_dates_are_ignored(self):
        self.assertIsNone(self.year("value 45.13.96"))
        self.assertIsNone(self.year("value 99.99.99"))

    def test_plain_numbers_are_not_years(self):
        self.assertIsNone(self.year("FOR I := 1 TO 1996 DO"))
        self.assertIsNone(self.year("CONST Limit = 95;"))
        self.assertIsNone(self.year("mov ax, 1995"))

    def test_percentages_after_keyword_are_not_years(self):
        self.assertIsNone(self.year("written 90% in assembler"))

    def test_only_the_file_header_counts(self):
        self.assertIsNone(self.year("x" * 5000 + "\n(c) 1996 by Jane"))

    def test_future_years_are_ignored(self):
        self.assertIsNone(self.year("(c) 2999 by Time Traveller"))


class Filter(unittest.TestCase):
    def test_parse_ignores_nonsense(self):
        chosen = YearFilter.parse({"from": "abc", "to": "1996", "when": "evil"})
        self.assertEqual((chosen.first, chosen.last, chosen.when), (None, 1996, ""))

    def test_swapped_range_is_corrected(self):
        chosen = YearFilter.parse({"from": "1997", "to": "1995"})
        self.assertEqual((chosen.first, chosen.last), (1995, 1997))

    def test_period_overlap(self):
        chosen = YearFilter.parse({"from": "1995", "to": "1996"})
        self.assertTrue(chosen.matches(1994, 1995, 0))
        self.assertTrue(chosen.matches(1996, 1999, 0))
        self.assertFalse(chosen.matches(1990, 1994, 0))
        self.assertFalse(chosen.matches(1997, 1998, 0))
        self.assertFalse(chosen.matches(None, None, 3))

    def test_no_filter_matches_everything(self):
        self.assertTrue(YearFilter.parse({}).matches(None, None, 5))

    def test_undated_and_several_years(self):
        undated = YearFilter.parse({"when": "undated"})
        self.assertTrue(undated.matches(1995, 1996, 1))
        self.assertFalse(undated.matches(1995, 1996, 0))
        several = YearFilter.parse({"when": "several"})
        self.assertTrue(several.matches(1995, 1996, 0))
        self.assertFalse(several.matches(1995, 1995, 0))
        self.assertFalse(several.matches(None, None, 2))


class Display(unittest.TestCase):
    def test_period_text(self):
        self.assertEqual(period_text(None, None, False), "–")
        self.assertEqual(period_text(1996, 1996, False), "1996")
        self.assertEqual(period_text(1995, 1997, False), "1995–97")
        self.assertEqual(period_text(1989, 2001, False), "1989–2001")
        self.assertEqual(period_text(1996, 1996, True), "~1996")

    def test_year_bar_links_and_labels_each_year(self):
        html = year_bar(lambda year: f"/?from={year}", {1995: 10, 1997: 5}, YearFilter.parse({"from": "1995", "to": "1995"}))
        self.assertIn('href="/?from=1995"', html)
        self.assertIn('aria-label="1995: 10"', html)
        self.assertIn('aria-label="1996: 0"', html)
        self.assertIn("year-on", html)

    def test_year_bar_height_stays_in_known_classes(self):
        html = year_bar(lambda year: "/", {1995: 100000, 1996: 1}, YearFilter.parse({}))
        self.assertIn("h10", html)
        self.assertIn("h1 ", html)

    def test_empty_year_bar_renders_nothing(self):
        self.assertEqual(year_bar(lambda year: "/", {}, YearFilter.parse({})), "")


if __name__ == "__main__":
    unittest.main()
