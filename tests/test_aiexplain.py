"""The AI reading of a difference (ADR-0033): what is sent, what is believed, and what the cards show."""

import json
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kurator.aiclient import AiError
from kurator.aiexplain import (
    MAX_POINTS, PROMPT_SYSTEM, ask_pair, dismiss_reading, expected_cost, parse_answer, points_of, readings_for, user_text,
    verify_points,
)
from kurator.aigate import gate_pair
from kurator.aisettings import AiSettings, Provider, build_ai_settings
from kurator.config import Config
from kurator.db import DERIVED_TABLES
from kurator.ownerdata import export_all
from kurator.relations import find_candidates
from kurator.textcodec import Texts
from test_relations import RelationCase, routines

FILLER = routines("same", 0, 30)
OLD = f"unit quill;\r\n{FILLER}x := limit - 1;\r\nwriteln('done');\r\n{routines('tail', 0, 10)}"
NEW = f"unit thimble;\r\n{FILLER}x := limit;\r\nwriteln('done');\r\n{routines('tail', 0, 10)}"


def provider(**changes):
    return Provider(**{"name": "p", "protocol": "openai", "base_url": "https://ai.example/v1", "model": "m1",
                       "api_key_env": "KEY", **changes})


def configured(limit=12_000, **changes):
    return Config(names=["Jane Doe"], sensitive_patterns=["/PRIVATE/"],
                  ai=AiSettings(provider="p", providers={"p": provider(**changes)}, max_diff_characters=limit))


def reply(*points):
    return json.dumps({"changes": [{"side": s, "quote": q, "says": t} for s, q, t in points]})


GOOD = ("second", "x := limit;", "The limit is no longer reduced by one.")


class ExplainCase(RelationCase):
    def setUp(self):
        super().setUp()
        self.old = self.content("T/ONE.RAR!/QUILL.PAS", OLD, decl="unit")
        self.new = self.content("T/TWO.RAR!/THIMBLE.PAS", NEW, decl="unit")
        self.config = configured()
        self.load = Texts(self.conn, self.ws).load
        self.sent = []
        self.answer = reply(GOOD)

    def ask(self, system, user):
        self.sent.append((system, user))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def pair(self, first=None, second=None, config=None, load=None):
        return gate_pair(self.conn, config or self.config, first or self.old, second or self.new, load or self.load)

    def ask_it(self, first=None, second=None):
        return ask_pair(self.conn, self.config, first or self.old, second or self.new, self.ask, "m1", self.load)


class Gate(ExplainCase):
    def test_only_the_differing_lines_and_three_around_them_leave(self):
        candidate, reason = self.pair()
        self.assertIsNone(reason)
        lines = candidate.text.split("\n")
        self.assertIn("-x := limit - 1;", lines)
        self.assertIn("+x := limit;", lines)
        self.assertIn(" writeln('done');", lines)
        self.assertIn(" procedure same_routine_27;", lines)
        self.assertNotIn(" procedure same_routine_26;", lines)
        self.assertTrue(all(line == "@@" or line[0] in "-+ " for line in lines))
        for foreign in ("RAR", ".PAS", "ONE", "TWO", "own"):
            self.assertNotIn(foreign, candidate.text)

    def test_a_sensitive_place_of_either_content_holds_both_back_unread(self):
        secret = self.content("T/PRIVATE/QUILL.PAS", OLD + "y := 1;\r\n")

        def never(digest):
            raise AssertionError("read before the gate")

        for first, second in ((secret, self.new), (self.old, secret)):
            candidate, reason = self.pair(first, second, load=never)
            self.assertEqual((candidate, reason), (None, "sensitive path"))

    def test_personal_data_in_the_lines_to_send_holds_the_request_back(self):
        near = self.content("T/A.PAS", NEW.replace("x := limit;", "x := limit; { jane@example.org }"))
        self.assertEqual(self.pair(self.old, near)[1], "looks like personal data")

    def test_the_check_reads_the_lines_without_their_markers(self):
        near = self.content("T/B.PAS", NEW.replace("x := limit;", "x := limit; (*\r\n12345 Beispielstadt\r\n*)"))
        self.assertEqual(self.pair(self.old, near)[1], "looks like personal data")

    def test_personal_data_that_is_not_sent_does_not_matter(self):
        first = self.content("T/C.PAS", "{ jane@example.org }\r\n" + OLD)
        second = self.content("T/D.PAS", "{ jane@example.org }\r\n" + NEW.replace("unit thimble;", "unit quill;"))
        candidate, reason = self.pair(first, second)
        self.assertIsNone(reason)
        self.assertNotIn("example.org", candidate.text)

    def test_what_is_no_text_is_held_back(self):
        binary = self.content("T/E.BIN", NEW + "z", kind="binary")
        self.assertEqual(self.pair(self.old, binary)[1], "not a text file")
        damaged = self.content("T/F.PAS", NEW + "zz", kind="damaged")
        self.assertEqual(self.pair(self.old, damaged)[1], "not a text file")

    def test_a_large_difference_is_not_sent_and_never_cut(self):
        candidate, reason = self.pair(config=configured(limit=100))
        self.assertIsNone(candidate)
        self.assertIn("larger than 100 characters", reason)

    def test_files_without_a_differing_line_have_nothing_to_send(self):
        same = self.content("T/G.PAS", OLD.replace("\r\n", "\n"))
        self.assertEqual(self.pair(self.old, same)[1], "no line differs")


class Check(ExplainCase):
    def verified(self, *points):
        raw = [{"side": s, "quote": q, "says": t} for s, q, t in points]
        return [(p.side, p.quote) for p in verify_points(self.pair()[0], raw)]

    def test_a_quote_of_a_line_that_only_its_side_has_counts(self):
        self.assertEqual(self.verified(GOOD, ("first", "limit   - 1", "Was reduced.")),
                         [("second", "x := limit;"), ("first", "limit - 1")])

    def test_everything_else_is_dropped(self):
        for point in (
            ("first", "writeln('done');", "context only"),
            ("first", "x := limit;", "wrong side"),
            ("second", "x := LIMIT;", "other letters"),
            ("second", "x :=", "too short"),
            ("second", "not there at all", "invented"),
            ("both", "x := limit;", "no side"),
            ("second", "x := limit;", "   "),
            ("second", 7, "no text"),
        ):
            self.assertEqual(self.verified(point), [], point)

    def test_a_quote_may_begin_in_the_context_if_it_reaches_a_changed_line(self):
        self.assertEqual(len(self.verified(("second", "x := limit;\nwriteln('done');", "Both lines."))), 1)

    def test_a_later_match_on_a_changed_line_counts(self):
        first = self.content("T/H.PAS", f"{FILLER}call(alpha);\r\nb := 2;\r\n")
        second = self.content("T/I.PAS", f"{FILLER}call(alpha);\r\nb := 2;\r\ncall(alpha);\r\n")
        found = verify_points(self.pair(first, second)[0], [{"side": "second", "quote": "call(alpha);", "says": "Called again."}])
        self.assertEqual(len(found), 1)

    def test_the_number_and_length_of_points_are_limited(self):
        points = [{"side": "second", "quote": "x := limit;", "says": f"{i} " + "y" * 900} for i in range(MAX_POINTS + 5)]
        found = verify_points(self.pair()[0], points)
        self.assertEqual(len(found), MAX_POINTS)
        self.assertLessEqual(len(found[0].says), 300)

    def test_an_answer_must_be_the_agreed_object(self):
        self.assertEqual(parse_answer('```json\n{"changes": []}\n```'), [])
        for raw in ("nothing", "[]", '{"changes": "x"}', '{"changes": ["x"]}', '{"quotes": []}'):
            with self.assertRaises(ValueError, msg=raw):
                parse_answer(raw)


class Asking(ExplainCase):
    def rows(self):
        return self.conn.execute("SELECT * FROM ai_reading").fetchall()

    def test_a_reading_is_stored_with_its_checked_points(self):
        self.answer = reply(GOOD, ("first", "invented line", "Not there."))
        self.assertEqual(self.ask_it(), "")
        (row,) = readings_for(self.conn, self.old, self.new)
        self.assertEqual((row["first"], row["second"], row["model"], row["status"]), (self.old, self.new, "m1", "open"))
        self.assertEqual([(p.side, p.quote, p.says) for p in points_of(row)], [GOOD])

    def test_the_request_holds_the_marked_lines_and_nothing_else(self):
        self.ask_it()
        ((system, user),) = self.sent
        self.assertEqual(system, PROMPT_SYSTEM)
        self.assertEqual(user, user_text(self.pair()[0]))
        self.assertTrue(user.startswith("<<<DIFF\n") and user.endswith("\nDIFF>>>"))
        for foreign in ("Jane Doe", "QUILL.PAS", "THIMBLE", "ONE.RAR"):
            self.assertNotIn(foreign, system + user)

    def test_nothing_is_asked_twice_in_either_order(self):
        self.ask_it()
        self.assertIn("Already asked", self.ask_it())
        self.assertIn("Already asked", self.ask_it(self.new, self.old))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(readings_for(self.conn, self.new, self.old)), 1)

    def test_without_a_checked_point_nothing_is_shown(self):
        self.answer = reply(("second", "invented line", "Not there."))
        self.assertIn("nothing is shown", self.ask_it())
        self.assertEqual([r["status"] for r in self.rows()], ["unverified"])
        self.assertNotIn("Not there", self.rows()[0]["points"])

    def test_an_empty_answer_is_remembered(self):
        self.answer = reply()
        self.assertIn("no change", self.ask_it())
        self.assertEqual([r["status"] for r in self.rows()], ["none"])

    def test_a_failure_stores_nothing(self):
        for answer, words in ((AiError("The provider is away."), "away"), ("no json", "could not be read")):
            self.answer = answer
            self.assertIn(words, self.ask_it())
        self.assertEqual(self.rows(), [])

    def test_what_the_gate_holds_back_is_never_asked(self):
        secret = self.content("T/PRIVATE/QUILL.PAS", OLD + "y := 1;\r\n")
        self.assertEqual(self.ask_it(secret, self.new), "Not sent: sensitive path.")
        self.assertEqual((self.sent, self.rows()), ([], []))

    def test_a_dismissed_reading_stays_dismissed(self):
        self.ask_it()
        dismiss_reading(self.conn, self.old, self.new, "m1", 1)
        self.assertEqual([r["status"] for r in self.rows()], ["dismissed"])
        self.assertIn("Already asked", self.ask_it())
        with self.assertRaises(ValueError):
            dismiss_reading(self.conn, self.old, self.new, "m1", 1)

    def test_a_reading_is_neither_derived_nor_part_of_the_owner_export(self):
        self.ask_it()
        self.assertNotIn("ai_reading", DERIVED_TABLES)
        self.assertNotIn("no longer reduced", json.dumps(export_all(self.conn)))


class Settings(unittest.TestCase):
    def test_the_size_limit_has_a_default_and_can_be_set(self):
        self.assertEqual(build_ai_settings({}).max_diff_characters, 12_000)
        self.assertEqual(build_ai_settings({"max_diff_characters": 500}).max_diff_characters, 500)
        with self.assertRaises(ValueError):
            build_ai_settings({"max_diff_characters": 0})

    def test_a_price_is_only_named_when_configured(self):
        self.assertEqual(expected_cost(provider(), "x" * 3000), "")
        priced = provider(price_input_per_million=1.0, price_output_per_million=2.0, currency="USD")
        self.assertIn("USD", expected_cost(priced, "x" * 3000))


class Cards(ExplainCase):
    def setUp(self):
        super().setUp()
        self.lineage("QUILL", [self.old], ["1995-01-01T00:00:00"])
        self.lineage("THIMBLE", [self.new], ["1995-06-01T00:00:00"])
        find_candidates(self.conn, self.ws)
        self.conn.commit()
        self.app = self.application(self.config)

    def application(self, config):
        from kurator.review import App
        return App(self.ws, config)

    def views(self, **query):
        return (
            self.app.page_relations(self.conn, dict(query)),
            self.app.page_family(self.conn, {"h": self.old, **query}),
            self.app.page_relations(self.conn, {"with": self.old, "name": "THIMBLE", **query}),
        )

    def post(self, action="action_ai_explain", **extra):
        import kurator.review_explain as module
        real, module.complete = module.complete, lambda p, system, user: self.ask(system, user)
        try:
            form = {"a": self.old, "b": self.new, "back": "/relations?kind=copy", **extra}
            return getattr(self.app, action)(self.conn, form)
        finally:
            module.complete = real

    def test_every_card_offers_the_question_and_says_what_leaves(self):
        size = len(self.pair()[0].text)
        for page in self.views():
            self.assertIn("Ask AI what changed", page)
            self.assertIn('action="/ai-explain"', page)
            self.assertIn(f"Send {size} characters of the differences between these two files to ai.example?", page)
            self.assertNotIn("Expected cost", page)

    def test_the_routes_exist(self):
        from kurator.review import ACTIONS
        self.assertIn("/ai-explain", ACTIONS)
        self.assertIn("/ai-explain-dismiss", ACTIONS)

    def test_a_configured_price_is_named_before_sending(self):
        self.app = self.application(configured(price_input_per_million=1.0, price_output_per_million=2.0, currency="USD"))
        self.assertIn("Expected cost", self.views()[0])

    def test_without_a_provider_there_is_no_question(self):
        self.app = self.application(Config())
        for page in self.views():
            self.assertNotIn("Ask AI what changed", page)
        with self.assertRaises(Exception):
            self.post()

    def test_a_pair_that_cannot_be_sent_says_why(self):
        self.app = self.application(configured(limit=50))
        for page in self.views():
            self.assertNotIn("Ask AI what changed", page)
            self.assertIn("AI: not sent, the difference is larger than 50 characters.", page)

    def test_files_that_differ_only_by_name_get_no_question(self):
        twin = self.content("T/T.PAS", OLD.replace("unit quill;", "unit bobbin;"), decl="unit")
        self.lineage("BOBBIN", [twin], ["1995-07-01T00:00:00"])
        page = self.app.page_relations(self.conn, {"with": self.old, "name": "BOBBIN"})
        self.assertIn("Only the name differs", page)
        self.assertNotIn("ai-explain", page)

    def test_the_reading_shows_on_the_card_escaped_and_marked_as_the_models(self):
        self.answer = reply(("second", "x := limit;", "<script>alert(1)</script> no minus"))
        self.assertEqual(self.post(), "/relations?kind=copy")  # nothing to report: back to the list as it was
        for page in self.views():
            for part in ("AI reading", "only the quotes are checked", "m1", "x := limit;", "&lt;script&gt;", "THIMBLE"):
                self.assertIn(part, page)
            self.assertNotIn("<script>alert", page)
            self.assertNotIn("Ask AI what changed", page)

    def test_a_failure_is_said_on_its_own_card(self):
        self.answer = AiError("The provider is <away>.")
        query = {k: v[0] for k, v in parse_qs(urlsplit(self.post()).query).items()}
        for page in self.views(**{k: query[k] for k in ("aimsg", "aipair")}):
            self.assertIn(">The provider is &lt;away&gt;.<", page)  # in the client's words, nothing added
            self.assertIn("Ask AI what changed", page)
        self.assertNotIn("away", self.views(aimsg="No answer: away", aipair="other")[0])

    def test_the_owner_can_dismiss_a_reading(self):
        self.post()
        self.assertIn('action="/ai-explain-dismiss"', self.views()[0])
        self.post("action_ai_explain_dismiss", model="m1", version="1")
        for page in self.views():
            self.assertNotIn("no longer reduced", page)
            self.assertIn("AI: reading dismissed.", page)


if __name__ == "__main__":
    unittest.main()
