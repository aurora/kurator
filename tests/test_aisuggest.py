import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.aiclient import AiError, AiQuotaError
from kurator.annotations import annotations_of
from kurator.aigate import Candidate
from kurator.aisettings import AiSettings, Provider
from kurator.aisuggest import (
    MAX_ERRORS_IN_A_ROW, PROMPT_SYSTEM, accept_suggestion, ask_about, derive_value, dismiss_suggestion, estimate_cost, format_estimate,
    open_suggestions,
    parse_answer, quotes_of, run_suggestions, suggestion_for, unasked, verify_quotes,
)
from kurator.config import Config
from kurator.db import connect

HEAD = "{ (c) 1995 by Jane Doe\n  and the Example Crew }\nUNIT X;\n"
CONFIG = Config(names=["Jane Doe"], groups=["Example Crew"], ai=AiSettings(max_requests=50, max_characters=10_000))


def reply(*quotes, reason="credited"):
    return json.dumps({"quotes": list(quotes), "reason": reason})


class ParseAnswer(unittest.TestCase):
    def test_plain_json(self):
        self.assertEqual(parse_answer(reply("a b c d")), (["a b c d"], "credited"))

    def test_fenced_or_wrapped_json_is_found(self):
        wrapped = 'Here you go:\n```json\n' + reply("one two") + '\n```\n'
        self.assertEqual(parse_answer(wrapped)[0], ["one two"])

    def test_empty_list_and_missing_reason_are_fine(self):
        self.assertEqual(parse_answer('{"quotes": []}'), ([], ""))

    def test_anything_else_is_an_error(self):
        for raw in ("no json here", "[1, 2]", '{"quotes": "text"}', '{"quotes": [1]}', '{"reason": "x"}', ""):
            with self.assertRaises(ValueError, msg=raw):
                parse_answer(raw)

    def test_a_long_reason_is_cut(self):
        self.assertLessEqual(len(parse_answer(reply("a b c d", reason="x" * 5000))[1]), 300)


class EstimateCase(unittest.TestCase):
    def provider(self, **changes):
        return Provider(**{"name": "p", "protocol": "openai", "base_url": "https://x.example/v1", "model": "m", **changes})

    def candidates(self, count, size=300):
        return [Candidate(f"{i:064x}", "x" * size) for i in range(count)]

    def test_without_prices_only_the_size_is_shown(self):
        estimate = estimate_cost(self.provider(), self.candidates(2))
        self.assertIsNone(estimate.cost)
        self.assertEqual((estimate.requests, estimate.output_tokens), (2, 200))
        self.assertGreater(estimate.input_tokens, 2 * 300 // 3)
        text = format_estimate(estimate)
        self.assertIn("No cost shown", text)
        self.assertNotIn("Expected cost", text)

    def test_with_both_prices_the_cost_follows_from_the_tokens(self):
        provider = self.provider(price_input_per_million=1.0, price_output_per_million=2.0, currency="EUR")
        estimate = estimate_cost(provider, self.candidates(10))
        self.assertAlmostEqual(estimate.cost, (estimate.input_tokens * 1.0 + estimate.output_tokens * 2.0) / 1_000_000)
        text = format_estimate(estimate)
        self.assertIn("Expected cost: about", text)
        self.assertIn("EUR", text)

    def test_the_size_grows_with_the_text_and_the_number_of_requests(self):
        small = estimate_cost(self.provider(), self.candidates(1))
        more = estimate_cost(self.provider(), self.candidates(3))
        longer = estimate_cost(self.provider(), self.candidates(1, 3000))
        self.assertGreater(more.input_tokens, small.input_tokens)
        self.assertGreater(longer.input_tokens, small.input_tokens)

    def test_a_free_local_run_shows_a_cost_of_nothing_when_prices_are_zero(self):
        text = format_estimate(estimate_cost(self.provider(price_input_per_million=0, price_output_per_million=0), self.candidates(1)))
        self.assertIn("less than 0.0001", text)


class VerifyQuotes(unittest.TestCase):
    def test_an_exact_quote_is_found_with_its_position(self):
        (quote,) = verify_quotes(HEAD, ["(c) 1995 by Jane Doe"])
        self.assertEqual(HEAD[quote.start:quote.end], "(c) 1995 by Jane Doe")
        self.assertEqual(quote.text, "(c) 1995 by Jane Doe")

    def test_white_space_may_differ_across_lines(self):
        (quote,) = verify_quotes(HEAD, ["Jane Doe and the Example Crew"])
        self.assertEqual(quote.text, "Jane Doe\n  and the Example Crew")

    def test_letters_must_agree(self):
        self.assertEqual(verify_quotes(HEAD, ["(C) 1995 BY JANE DOE", "Jane Roe"]), [])

    def test_text_that_is_not_there_is_dropped_and_the_rest_kept(self):
        found = verify_quotes(HEAD, ["made up by nobody", "by Jane Doe"])
        self.assertEqual([q.text for q in found], ["by Jane Doe"])

    def test_too_short_or_too_long_quotes_are_dropped(self):
        self.assertEqual(verify_quotes("a b c d e", ["a b"]), [])
        long = "word " * 200
        self.assertEqual(verify_quotes(long, [long.strip()]), [])

    def test_the_same_passage_twice_counts_once(self):
        self.assertEqual(len(verify_quotes(HEAD, ["by Jane Doe", "by  Jane   Doe"])), 1)


class DeriveValue(unittest.TestCase):
    def test_group_before_own_and_both_with_others_stay_open(self):
        self.assertEqual(derive_value(["by Jane Doe"], CONFIG), "own")
        self.assertEqual(derive_value(["by Jane Doe", "the Example Crew"], CONFIG), "group")
        self.assertEqual(derive_value(["by Jane Doe", "by Borland"], CONFIG), "mixed")
        self.assertEqual(derive_value(["the Example Crew", "by Borland"], CONFIG), "mixed")
        self.assertEqual(derive_value(["by Borland"], CONFIG), "third_party")
        self.assertIsNone(derive_value([], CONFIG))

    def test_a_changed_name_list_changes_the_value(self):
        self.assertEqual(derive_value(["by Jay"], CONFIG), "third_party")
        self.assertEqual(derive_value(["by Jay"], Config(names=["Jay"])), "own")


class RunCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)
        self.asked = []
        self.answer = lambda system, user: reply("(c) 1995 by Jane Doe")

    def candidates(self, count=1, head=HEAD):
        found = []
        for index in range(count):
            digest = f"{index + 1:064x}"
            self.conn.execute("INSERT INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, 10, 0, "source"))
            found.append(Candidate(digest, head))
        return found

    def ask(self, system, user):
        self.asked.append((system, user))
        return self.answer(system, user)

    def go(self, candidates, **kwargs):
        kwargs.setdefault("model", "m1")
        return run_suggestions(self.conn, CONFIG, candidates, self.ask, **kwargs)

    def rows(self):
        return self.conn.execute("SELECT * FROM ai_suggestion ORDER BY hash").fetchall()


class Run(RunCase):
    def test_a_verified_quote_becomes_an_open_suggestion(self):
        result = self.go(self.candidates())
        (row,) = self.rows()
        self.assertEqual((row["status"], row["model"], row["prompt_version"]), ("open", "m1", 1))
        self.assertEqual(json.loads(row["quotes"])[0]["text"], "(c) 1995 by Jane Doe")
        self.assertEqual((result.counts["open"], result.counts["asked"]), (1, 1))

    def test_no_quotes_means_nothing_found(self):
        self.answer = lambda s, u: reply()
        self.go(self.candidates())
        self.assertEqual(self.rows()[0]["status"], "none")

    def test_quotes_that_fail_the_check_are_kept_as_unverified_not_as_suggestions(self):
        self.answer = lambda s, u: reply("by somebody who is not in the text")
        self.go(self.candidates())
        self.assertEqual(self.rows()[0]["status"], "unverified")
        self.assertEqual(open_suggestions(self.conn), [])

    def test_the_same_content_is_not_asked_twice_but_a_new_model_is(self):
        candidates = self.candidates()
        self.go(candidates)
        self.go(candidates)
        self.assertEqual(len(self.asked), 1)
        self.go(candidates, model="m2")
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(len(unasked(self.conn, candidates, "m2")), 0)
        self.assertEqual(len(unasked(self.conn, candidates, "m3")), 1)

    def test_what_is_sent_holds_the_head_and_no_names_of_the_owner(self):
        self.go(self.candidates())
        system, user = self.asked[0]
        self.assertIn(HEAD, user)
        for text in (system, user.replace(HEAD, "")):
            self.assertNotIn("Jane Doe", text)
            self.assertNotIn("Example Crew", text)

    def test_the_instructions_call_the_file_data(self):
        self.assertIn("data", PROMPT_SYSTEM)
        self.assertIn("instructions", PROMPT_SYSTEM)

    def test_limits_stop_the_run(self):
        candidates = self.candidates(5)
        self.assertEqual(self.go(candidates, limit=2).counts["asked"], 2)
        self.assertEqual(self.go(candidates, limit=2, model="m9", ).counts["asked"], 2)
        small = Config(ai=AiSettings(max_requests=1))
        self.assertEqual(run_suggestions(self.conn, small, candidates, self.ask, model="m7").counts["asked"], 1)
        chars = Config(ai=AiSettings(max_characters=len(HEAD) * 2))
        self.assertEqual(run_suggestions(self.conn, chars, candidates, self.ask, model="m8").counts["asked"], 2)

    def test_an_error_is_counted_and_not_stored(self):
        def broken(system, user):
            raise AiError("HTTP 500")

        self.answer = broken
        result = self.go(self.candidates(2))
        self.assertEqual((result.counts["errors"], self.rows()), (2, []))

    def test_the_run_stops_after_several_errors_in_a_row(self):
        def broken(system, user):
            raise AiError("HTTP 500")

        self.answer = broken
        result = self.go(self.candidates(10))
        self.assertEqual(len(self.asked), MAX_ERRORS_IN_A_ROW)
        self.assertIn("HTTP 500", result.stopped)

    def test_an_answer_that_cannot_be_read_is_not_stored(self):
        self.answer = lambda s, u: "I cannot help with that"
        result = self.go(self.candidates())
        self.assertEqual((result.counts["unreadable"], self.rows()), (1, []))

    def test_progress_is_kept_when_a_later_request_fails(self):
        calls = []

        def flaky(system, user):
            calls.append(1)
            if len(calls) == 2:
                raise AiError("down")
            return reply("(c) 1995 by Jane Doe")

        self.answer = flaky
        self.go(self.candidates(3))
        self.assertEqual(len(self.rows()), 2)


class AskAbout(RunCase):
    """One content, asked for by the owner (the button beside a file)."""

    def setUp(self):
        super().setUp()
        (self.candidate,) = self.candidates()
        self.digest = self.candidate.digest
        self.texts = {self.digest: HEAD}

    def ask_one(self, digest=None, **kwargs):
        return ask_about(self.conn, CONFIG, digest or self.digest, self.ask, "m1", self.texts.get, **kwargs)

    def test_an_open_suggestion_is_stored_and_reported(self):
        message = self.ask_one()
        self.assertIn("1 quote", message)
        self.assertEqual(self.rows()[0]["status"], "open")

    def test_nothing_found_and_unverified_quotes_are_said_plainly(self):
        self.answer = lambda s, u: reply()
        self.assertIn("no credit", self.ask_one().lower())
        self.conn.execute("DELETE FROM ai_suggestion")
        self.answer = lambda s, u: reply("text that is not in the file")
        self.assertIn("not in the file", self.ask_one())

    def test_a_content_asked_before_is_not_asked_again_and_keeps_its_status(self):
        self.ask_one()
        row = suggestion_for(self.conn, self.digest)
        accept_suggestion(self.conn, self.digest, "m1", 1, HEAD)
        asked_before = len(self.asked)
        message = self.ask_one()
        self.assertEqual(len(self.asked), asked_before)
        self.assertIn("already", message.lower())
        self.assertIn("accepted", message)
        self.assertEqual(self.rows()[0]["status"], "accepted")

    def test_decided_and_marked_contents_may_be_asked_for(self):
        self.conn.execute("INSERT INTO decision(hash, authorship, decided_at) VALUES (?,?,?)", (self.digest, "own", "x"))
        self.assertIn("quote", self.ask_one())

    def test_contents_that_fail_the_gate_are_never_sent(self):
        self.texts[self.digest] = "mail me at jane@example.org\n" + HEAD
        message = self.ask_one()
        self.assertEqual(self.asked, [])
        self.assertIn("personal data", message)

    def test_only_text_kinds_are_asked_about(self):
        self.conn.execute("UPDATE blob SET kind='image'")
        self.assertIn("image", self.ask_one())
        self.assertEqual(self.asked, [])

    def test_an_unknown_content_is_reported(self):
        self.assertIn("not in the catalog", self.ask_one("f" * 64))

    def test_errors_and_a_used_up_quota_come_back_as_a_message(self):
        def broken(system, user):
            raise AiError("HTTP 500: down")

        self.answer = broken
        self.assertIn("HTTP 500", self.ask_one())
        self.assertEqual(self.rows(), [])

        def used_up(system, user):
            raise AiQuotaError("Quota used up today.")

        self.answer = used_up
        self.assertIn("Quota used up", self.ask_one())

    def test_an_unreadable_answer_is_not_stored(self):
        self.answer = lambda s, u: "no json"
        self.assertIn("could not be read", self.ask_one())
        self.assertEqual(self.rows(), [])


class Quota(RunCase):
    def test_a_used_up_quota_stops_the_run_at_once_and_keeps_what_was_answered(self):
        calls = []

        def limited(system, user):
            calls.append(1)
            if len(calls) == 3:
                raise AiQuotaError("Quota used up for today.")
            return reply("(c) 1995 by Jane Doe")

        self.answer = limited
        result = self.go(self.candidates(10))
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(len(self.rows()), 2)
        self.assertIn("Quota used up", result.stopped)
        self.assertIn("again later", result.stopped)
        self.assertEqual(result.counts["errors"], 0)

    def test_the_next_run_continues_where_the_last_one_stopped(self):
        candidates = self.candidates(4)
        calls = []

        def limited(system, user):
            calls.append(1)
            if len(calls) == 3:
                raise AiQuotaError("today")
            return reply("(c) 1995 by Jane Doe")

        self.answer = limited
        self.go(candidates)
        self.answer = lambda s, u: reply("(c) 1995 by Jane Doe")
        self.assertEqual(self.go(candidates).counts["asked"], 2)
        self.assertEqual(len(self.rows()), 4)


class Listing(RunCase):
    def test_open_suggestions_carry_quotes_and_reason(self):
        self.go(self.candidates(2))
        found = open_suggestions(self.conn)
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["reason"], "credited")
        self.assertEqual(json.loads(found[0]["quotes"])[0]["start"], HEAD.index("(c)"))


class Decide(RunCase):
    def setUp(self):
        super().setUp()
        (self.candidate,) = self.candidates()
        self.digest = self.candidate.digest
        self.go([self.candidate])

    def test_the_open_suggestion_of_a_content_is_found(self):
        row = suggestion_for(self.conn, self.digest)
        self.assertEqual([q.text for q in quotes_of(row)], ["(c) 1995 by Jane Doe"])
        self.assertIsNone(suggestion_for(self.conn, "f" * 64))

    def test_accepting_marks_every_quote_as_author_evidence(self):
        row = suggestion_for(self.conn, self.digest)
        self.assertEqual(accept_suggestion(self.conn, self.digest, row["model"], row["prompt_version"], HEAD), 1)
        (note,) = annotations_of(self.conn, self.digest)
        self.assertEqual((note["meaning"], note["text"]), ("author", "(c) 1995 by Jane Doe"))
        self.assertEqual(HEAD[note["start"]:note["end"]], note["text"])
        self.assertEqual(self.conn.execute("SELECT status FROM ai_suggestion").fetchone()["status"], "accepted")
        self.assertIsNone(suggestion_for(self.conn, self.digest))

    def test_a_suggestion_can_only_be_accepted_once(self):
        row = suggestion_for(self.conn, self.digest)
        accept_suggestion(self.conn, self.digest, row["model"], row["prompt_version"], HEAD)
        with self.assertRaises(ValueError):
            accept_suggestion(self.conn, self.digest, row["model"], row["prompt_version"], HEAD)

    def test_text_that_does_not_match_the_quotes_creates_nothing(self):
        row = suggestion_for(self.conn, self.digest)
        with self.assertRaises(ValueError):
            accept_suggestion(self.conn, self.digest, row["model"], row["prompt_version"], "something else entirely")
        self.assertEqual(annotations_of(self.conn, self.digest), [])
        self.assertEqual(self.conn.execute("SELECT status FROM ai_suggestion").fetchone()["status"], "open")

    def test_dismissing_keeps_it_from_coming_back(self):
        row = suggestion_for(self.conn, self.digest)
        dismiss_suggestion(self.conn, self.digest, row["model"], row["prompt_version"])
        self.assertEqual(open_suggestions(self.conn), [])
        self.assertEqual(annotations_of(self.conn, self.digest), [])
        self.assertEqual(unasked(self.conn, [self.candidate], row["model"]), [])
        with self.assertRaises(ValueError):
            dismiss_suggestion(self.conn, self.digest, row["model"], row["prompt_version"])

    def test_suggestions_without_quotes_cannot_be_accepted(self):
        self.conn.execute("UPDATE ai_suggestion SET status='unverified'")
        with self.assertRaises(ValueError):
            accept_suggestion(self.conn, self.digest, "m1", 1, HEAD)


if __name__ == "__main__":
    unittest.main()
