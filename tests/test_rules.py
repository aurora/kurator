import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.annotations import add_annotation, annotations_of
from kurator.dating import marked_year
from kurator.db import connect
from kurator.rules import (
    clear_exceptions, compile_pattern, confirm_hits, create_rule, delete_rule, find_conflicts, list_rules,
    pattern_from_text, reject_hits, scan_hits,
)

A, B, C, D, E = ("a" * 64, "b" * 64, "c" * 64, "d" * 64, "e" * 64)
TEXTS = {
    A: "{ (c) 1991 Borland International }\nUNIT A;\n",
    B: "{ (C)   1992  BORLAND   international }\nUNIT B;\n",
    C: "{ (c) 1995 by Jane Doe }\nUNIT C;\n",
    D: "bin (c) 1991 Borland International",
    E: "(c) 1990 Foo\n(c) 1995 Bar\n",
}


def load(digest):
    return TEXTS.get(digest)


class PatternCase(unittest.TestCase):
    def test_pattern_from_marked_text(self):
        self.assertEqual(pattern_from_text("(c)  1991   Borland International", any_number=False),
                         "(c) 1991 Borland International")
        self.assertEqual(pattern_from_text("(c) 1991 Borland", any_number=True), "(c) <n> Borland")

    def test_numbers_whitespace_and_case_are_flexible(self):
        regex = compile_pattern("(c) <n> Borland International")
        for text in ("(c) 1991 Borland International", "(C)   1992  BORLAND\tinternational"):
            self.assertTrue(regex.search(text), text)

    def test_literal_pattern_without_number_is_exact_about_digits(self):
        regex = compile_pattern("(c) 1991 Borland")
        self.assertTrue(regex.search("(c) 1991 Borland"))
        self.assertFalse(regex.search("(c) 1992 Borland"))

    def test_whole_words_only(self):
        self.assertFalse(compile_pattern("Borland").search("Borlandia"))
        self.assertFalse(compile_pattern("1991").search("21991"))
        self.assertTrue(compile_pattern("Borland").search("by Borland, Inc"))

    def test_does_not_cross_lines(self):
        self.assertFalse(compile_pattern("Borland International").search("Borland\nInternational"))

    def test_regular_expression_characters_are_literal(self):
        regex = compile_pattern("a.b (c)+")
        self.assertTrue(regex.search("a.b (c)+"))
        self.assertFalse(regex.search("aXb (c)+"))


class RuleCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)
        for digest, kind in ((A, "source"), (B, "source"), (C, "source"), (D, "executable"), (E, "source")):
            self.conn.execute("INSERT INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, 10, 0, kind))

    def rule(self, pattern="(c) <n> Borland International", meaning="origin"):
        return create_rule(self.conn, pattern, meaning)

    def hits(self, rule_id):
        return scan_hits(self.conn, list_rules(self.conn), load).get(rule_id, [])


class CreateRule(RuleCase):
    def test_creates_and_lists_rules(self):
        rule_id = self.rule()
        (row,) = list_rules(self.conn)
        self.assertEqual((row["id"], row["pattern"], row["meaning"]), (rule_id, "(c) <n> Borland International", "origin"))

    def test_same_rule_is_stored_once(self):
        self.assertEqual(self.rule(), self.rule())
        self.assertEqual(len(list_rules(self.conn)), 1)

    def test_rejects_unknown_meaning_and_too_short_or_empty_patterns(self):
        for pattern, meaning in (("Borland", "colour"), ("<n>", "year"), ("  ", "owner"), ("ab", "owner"), ("a\nb c d e", "owner")):
            with self.assertRaises(ValueError, msg=(pattern, meaning)):
                create_rule(self.conn, pattern, meaning)

    def test_whitespace_in_pattern_is_normalised(self):
        self.assertEqual(self.rule("Borland    International "), self.rule("Borland International"))

    def test_delete_removes_exceptions_too(self):
        rule_id = self.rule()
        reject_hits(self.conn, rule_id, [A])
        delete_rule(self.conn, rule_id)
        self.assertEqual(list_rules(self.conn), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM rule_exception").fetchone()[0], 0)


class ScanHits(RuleCase):
    def test_one_hit_per_content_with_context(self):
        rule_id = self.rule()
        hits = self.hits(rule_id)
        self.assertEqual([h.digest for h in hits], [A, B])
        first = hits[0]
        self.assertEqual((first.before, first.matched, first.after), ("{ ", "(c) 1991 Borland International", " }"))
        self.assertEqual(TEXTS[A][first.start:first.end], first.matched)

    def test_only_text_kinds_are_searched(self):
        self.assertNotIn(D, [h.digest for h in self.hits(self.rule())])

    def test_damaged_content_is_never_a_hit(self):
        self.conn.execute("UPDATE blob SET kind='damaged' WHERE hash=?", (A,))
        self.assertEqual([h.digest for h in self.hits(self.rule())], [B])

    def test_rejected_hit_does_not_come_back(self):
        rule_id = self.rule()
        reject_hits(self.conn, rule_id, [B])
        self.assertEqual([h.digest for h in self.hits(rule_id)], [A])
        clear_exceptions(self.conn, rule_id)
        self.assertEqual(len(self.hits(rule_id)), 2)

    def test_exception_belongs_to_its_rule(self):
        first, second = self.rule(), self.rule("Borland International", "owner")
        reject_hits(self.conn, first, [A])
        self.assertIn(A, [h.digest for h in self.hits(second)])

    def test_content_already_marked_at_that_place_is_not_a_hit(self):
        rule_id = self.rule()
        start = TEXTS[A].index("1991")
        add_annotation(self.conn, A, TEXTS[A], start, start + 4, "origin")
        self.assertEqual([h.digest for h in self.hits(rule_id)], [B])

    def test_marking_of_another_meaning_does_not_hide_a_hit(self):
        rule_id = self.rule()
        start = TEXTS[A].index("1991")
        add_annotation(self.conn, A, TEXTS[A], start, start + 4, "year")
        self.assertIn(A, [h.digest for h in self.hits(rule_id)])

    def test_content_missing_from_the_loader_is_skipped(self):
        rule_id = self.rule()
        self.assertEqual(scan_hits(self.conn, list_rules(self.conn), lambda digest: None).get(rule_id, []), [])


class ConfirmHits(RuleCase):
    def test_confirming_creates_annotations_for_chosen_contents_only(self):
        rule_id = self.rule()
        self.assertEqual(confirm_hits(self.conn, rule_id, [A], load), (1, 0))
        (row,) = annotations_of(self.conn, A)
        self.assertEqual((row["meaning"], row["text"]), ("origin", "(c) 1991 Borland International"))
        self.assertEqual(annotations_of(self.conn, B), [])
        self.assertEqual([h.digest for h in self.hits(rule_id)], [B])

    def test_content_without_a_match_is_skipped(self):
        rule_id = self.rule()
        self.assertEqual(confirm_hits(self.conn, rule_id, [C, A], load), (1, 1))

    def test_unknown_rule_is_an_error(self):
        with self.assertRaises(ValueError):
            confirm_hits(self.conn, 999, [A], load)


class Conflicts(RuleCase):
    def value_of(self, meaning, text):
        return "own" if "Jane" in text else "third_party"

    def test_two_rules_with_different_authorship_conflict(self):
        self.rule("(c) <n> by Jane Doe", "author")
        self.rule("{ (c) <n>", "owner")
        found = find_conflicts(scan_hits(self.conn, list_rules(self.conn), load), self.value_of)
        self.assertEqual([digest for digest, _ in found], [C])
        self.assertEqual(sorted(v for _, v, _ in found[0][1]), ["own", "third_party"])

    def test_same_value_is_no_conflict(self):
        self.rule("(c) <n> Borland", "author")
        self.rule("Borland International", "owner")
        self.assertEqual(find_conflicts(scan_hits(self.conn, list_rules(self.conn), load), self.value_of), [])

    def test_origin_and_licence_never_conflict(self):
        self.rule("(c) <n> Borland", "origin")
        self.rule("Borland International", "licence")
        self.assertEqual(find_conflicts(scan_hits(self.conn, list_rules(self.conn), load), self.value_of), [])

    def test_years_conflict_when_they_differ(self):
        self.rule("(c) <n> Foo", "year")
        self.rule("(c) <n> Bar", "year")
        found = find_conflicts(
            scan_hits(self.conn, list_rules(self.conn), load),
            lambda meaning, text: str(marked_year(text)) if meaning == "year" else text,
        )
        self.assertEqual([digest for digest, _ in found], [E])
        self.assertEqual(sorted(v for _, v, _ in found[0][1]), ["1990", "1995"])


class Survival(RuleCase):
    def test_rules_and_exceptions_are_not_derived_data(self):
        from kurator.db import DERIVED_TABLES

        self.assertNotIn("note_rule", DERIVED_TABLES)
        self.assertNotIn("rule_exception", DERIVED_TABLES)


if __name__ == "__main__":
    unittest.main()
