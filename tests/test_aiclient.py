import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.aiclient import AiError, AiQuotaError, Pacer, complete
from kurator.aisettings import AiSettings, Provider
from kurator.config import Config, load_config

KEY = "sk-test-secret-123"


def answer(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.seen.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
        status, payload, extra = self.server.reply(self.path)
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        for key, value in extra.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client gave up, as the timeout and size tests intend


class ClientCase(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.server.seen = []
        self.server.reply = lambda path: (200, answer('{"ok": true}'), {})
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.env = {"TEST_KEY": KEY}

    def provider(self, **changes):
        values = dict(
            name="local", protocol="openai", base_url=f"http://127.0.0.1:{self.port}/v1", model="m1",
            api_key_env="TEST_KEY", json_mode=True,
        )
        return Provider(**{**values, **changes})

    def ask(self, provider=None, **kwargs):
        return complete(provider or self.provider(), "be brief", "hello", env=self.env, **kwargs)


class Request(ClientCase):
    def test_sends_one_chat_completion_with_system_and_user_text(self):
        self.assertEqual(self.ask(), '{"ok": true}')
        (seen,) = self.server.seen
        self.assertEqual(seen["path"], "/v1/chat/completions")
        body = seen["body"]
        self.assertEqual(body["model"], "m1")
        self.assertEqual(body["messages"], [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hello"}])
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(body["response_format"], {"type": "json_object"})

    def test_key_goes_in_the_header_from_the_named_variable(self):
        self.ask()
        self.assertEqual(self.server.seen[0]["headers"]["Authorization"], f"Bearer {KEY}")

    def test_json_mode_can_be_switched_off(self):
        self.ask(self.provider(json_mode=False))
        self.assertNotIn("response_format", self.server.seen[0]["body"])

    def test_a_provider_without_key_sends_no_authorization(self):
        self.ask(self.provider(api_key_env=None))
        self.assertNotIn("Authorization", self.server.seen[0]["headers"])

    def test_base_address_with_trailing_slash_works(self):
        self.ask(self.provider(base_url=f"http://127.0.0.1:{self.port}/v1/"))
        self.assertEqual(self.server.seen[0]["path"], "/v1/chat/completions")


class Failures(ClientCase):
    def fails(self, **kwargs):
        with self.assertRaises(AiError) as caught:
            self.ask(**kwargs)
        self.assertNotIn(KEY, str(caught.exception))
        return str(caught.exception)

    def test_missing_variable_is_named_but_nothing_is_sent(self):
        self.env = {}
        self.assertIn("TEST_KEY", self.fails())
        self.assertEqual(self.server.seen, [])

    def test_http_error_is_reported_without_the_key(self):
        self.server.reply = lambda path: (401, {"error": {"message": f"bad key {KEY}"}}, {})
        message = self.fails()
        self.assertIn("401", message)

    def test_answer_that_is_not_json_or_has_no_text(self):
        for payload in (b"<html>nope</html>", {"choices": []}, {"choices": [{"message": {"content": None}}]}, {"x": 1}):
            self.server.reply = lambda path, payload=payload: (200, payload, {})
            self.fails()

    def test_redirects_are_not_followed(self):
        self.server.reply = lambda path: (302, b"", {"Location": "http://example.invalid/steal"})
        self.assertIn("redirect", self.fails().lower())
        self.assertEqual(len(self.server.seen), 1)

    def test_slow_answer_times_out(self):
        def slow(path):
            time.sleep(1.0)
            return 200, answer("late"), {}

        self.server.reply = slow
        self.fails(timeout=0.2)

    def test_connection_refused_is_an_ai_error(self):
        self.fails(provider=self.provider(base_url="http://127.0.0.1:1/v1"))

    def test_huge_answers_are_refused(self):
        self.server.reply = lambda path: (200, answer("x" * 2_000_000), {})
        self.fails()


class Retry(ClientCase):
    def script(self, *replies):
        queue = list(replies)
        self.server.reply = lambda path: queue.pop(0) if len(queue) > 1 else queue[0]

    def ask_slowly(self, **kwargs):
        self.sleeps = []
        return self.ask(sleep=self.sleeps.append, **kwargs)

    def test_a_busy_provider_is_asked_again_with_growing_pauses(self):
        self.script((429, {"error": "slow down"}, {}), (503, {"error": "busy"}, {}), (200, answer("fine"), {}))
        self.assertEqual(self.ask_slowly(), "fine")
        self.assertEqual(len(self.server.seen), 3)
        self.assertEqual(self.sleeps, [1, 2])

    def test_retry_after_is_obeyed_but_capped(self):
        self.script((429, {}, {"Retry-After": "3"}), (429, {}, {"Retry-After": "9999"}), (200, answer("ok"), {}))
        self.ask_slowly()
        self.assertEqual(self.sleeps, [3, 60])

    def test_it_gives_up_after_three_retries(self):
        self.script((429, {"error": "no"}, {}))
        with self.assertRaises(AiError) as caught:
            self.ask_slowly()
        self.assertIn("429", str(caught.exception))
        self.assertEqual(len(self.server.seen), 4)

    def test_a_refusal_is_not_retried(self):
        self.script((401, {"error": "bad key"}, {}))
        with self.assertRaises(AiError):
            self.ask_slowly()
        self.assertEqual((len(self.server.seen), self.sleeps), (1, []))

    def test_pacer_keeps_the_minimum_interval(self):
        now = [0.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        pacer = Pacer(2.0, sleep=sleep, clock=lambda: now[0])
        pacer.wait()
        now[0] = 0.5
        pacer.wait()
        now[0] += 5
        pacer.wait()
        self.assertEqual(sleeps, [1.5])

    def test_pacer_without_interval_never_waits(self):
        sleeps = []
        pacer = Pacer(0, sleep=sleeps.append)
        pacer.wait()
        pacer.wait()
        self.assertEqual(sleeps, [])

    def test_the_pacer_is_used_before_every_request(self):
        self.script((429, {}, {}), (200, answer("ok"), {}))
        sleeps = []
        pacer = Pacer(1.0, sleep=sleeps.append, clock=lambda: 0.0)
        self.ask(pacer=pacer, sleep=lambda s: None)
        self.assertEqual(sleeps, [1.0])  # the second request waits, the first has no predecessor


GOOGLE_DAY = [{"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing details.",
    "status": "RESOURCE_EXHAUSTED", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaMetric": "generate_content_free_tier_requests",
             "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}]}}]
GOOGLE_MINUTE = [{"error": {"code": 429, "message": "You exceeded your current quota.", "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
        {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "7s"}]}}]


class Quota(ClientCase):
    def script(self, *replies):
        queue = list(replies)
        self.server.reply = lambda path: queue.pop(0) if len(queue) > 1 else queue[0]

    def ask_slowly(self):
        self.sleeps = []
        return self.ask(sleep=self.sleeps.append)

    def test_a_daily_quota_stops_at_once_without_retries(self):
        self.script((429, GOOGLE_DAY, {}))
        with self.assertRaises(AiQuotaError) as caught:
            self.ask_slowly()
        self.assertEqual((len(self.server.seen), self.sleeps), (1, []))
        message = str(caught.exception)
        self.assertIn("quota", message.lower())
        self.assertNotIn("{", message)
        self.assertNotIn("\n", message)
        self.assertLessEqual(len(message), 400)

    def test_a_per_minute_quota_waits_as_long_as_the_provider_says(self):
        self.script((429, GOOGLE_MINUTE, {}), (200, answer("fine"), {}))
        self.assertEqual(self.ask_slowly(), "fine")
        self.assertEqual(self.sleeps, [7])

    def test_a_wait_longer_than_a_minute_counts_as_used_up(self):
        long_wait = [{"error": {"code": 429, "message": "slow", "details": [
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "300s"}]}}]
        self.script((429, long_wait, {}))
        with self.assertRaises(AiQuotaError):
            self.ask_slowly()
        self.assertEqual(self.sleeps, [])

    def test_openai_style_insufficient_quota_stops_at_once(self):
        self.script((429, {"error": {"message": "You exceeded your current quota", "type": "insufficient_quota"}}, {}))
        with self.assertRaises(AiQuotaError):
            self.ask_slowly()
        self.assertEqual(len(self.server.seen), 1)

    def test_a_quota_error_is_an_ai_error_too(self):
        self.assertTrue(issubclass(AiQuotaError, AiError))

    def test_other_errors_show_the_provider_message_on_one_line(self):
        self.script((400, {"error": {"message": "model not found\nsecond line"}}, {}))
        with self.assertRaises(AiError) as caught:
            self.ask_slowly()
        self.assertIn("model not found second line", str(caught.exception))
        self.assertNotIn("{", str(caught.exception))


class Settings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    REMOTE = (
        '[ai]\nprovider = "or"\nmax_requests = 5\nmax_characters = 1000\n'
        '[ai.providers.or]\nprotocol = "openai"\nbase_url = "https://openrouter.ai/api/v1"\n'
        'model = "some/model"\napi_key_env = "OPENROUTER_API_KEY"\n'
    )

    def test_the_pause_between_requests_is_read_and_checked(self):
        self.assertEqual(self.load(self.REMOTE).ai.providers["or"].min_interval_seconds, 0)
        ai = self.load(self.REMOTE + "min_interval_seconds = 1.5\n").ai
        self.assertEqual(ai.providers["or"].min_interval_seconds, 1.5)
        for bad in ("-1", '"fast"', "true"):
            with self.assertRaises(ValueError, msg=bad):
                self.load(self.REMOTE + f"min_interval_seconds = {bad}\n")

    def test_prices_come_in_a_pair_and_are_checked(self):
        provider = self.load(self.REMOTE).ai.providers["or"]
        self.assertEqual((provider.price_input_per_million, provider.price_output_per_million, provider.currency), (None, None, ""))
        priced = self.load(self.REMOTE + 'price_input_per_million = 0.5\nprice_output_per_million = 1\ncurrency = "USD"\n').ai.providers["or"]
        self.assertEqual((priced.price_input_per_million, priced.price_output_per_million, priced.currency), (0.5, 1, "USD"))
        for bad in ("price_input_per_million = 1\n", "price_output_per_million = 1\n",
                    "price_input_per_million = -1\nprice_output_per_million = 1\n",
                    'price_input_per_million = "cheap"\nprice_output_per_million = 1\n',
                    "price_input_per_million = true\nprice_output_per_million = 1\n",
                    'currency = "much too long a label"\n'):
            with self.assertRaises(ValueError, msg=bad):
                self.load(self.REMOTE + bad)

    def test_default_has_no_provider(self):
        self.assertIsNone(Config().ai.provider)
        self.assertIsNone(load_config(None).ai.provider)
        self.assertEqual(AiSettings().max_requests, 200)

    def test_a_remote_provider_is_read(self):
        ai = self.load(self.REMOTE).ai
        self.assertEqual((ai.provider, ai.max_requests, ai.max_characters), ("or", 5, 1000))
        provider = ai.providers["or"]
        self.assertEqual(
            (provider.protocol, provider.model, provider.api_key_env, provider.json_mode),
            ("openai", "some/model", "OPENROUTER_API_KEY", True),
        )

    def test_a_local_provider_needs_no_key_and_may_use_http(self):
        ai = self.load(
            '[ai]\nprovider = "o"\n[ai.providers.o]\nprotocol = "openai"\n'
            'base_url = "http://127.0.0.1:11434/v1"\nmodel = "llama"\n'
        ).ai
        self.assertIsNone(ai.providers["o"].api_key_env)

    def test_mistakes_are_errors_when_loading(self):
        remote = self.REMOTE
        for broken in (
            remote.replace('provider = "or"', 'provider = "missing"'),
            remote.replace('"https://openrouter.ai', '"http://openrouter.ai'),
            remote.replace('api_key_env = "OPENROUTER_API_KEY"\n', ""),
            remote.replace('protocol = "openai"', 'protocol = "carrier-pigeon"'),
            remote.replace('model = "some/model"', 'model = " "'),
            remote.replace("max_requests = 5", "max_requests = 0"),
        ):
            with self.assertRaises(ValueError, msg=broken):
                self.load(broken)

    def test_no_key_value_can_be_stored_in_the_configuration(self):
        with self.assertRaises(ValueError):
            self.load(self.REMOTE + 'api_key = "sk-oops"\n')


if __name__ == "__main__":
    unittest.main()
