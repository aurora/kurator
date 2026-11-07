"""Talks to an AI provider with the OpenAI-style chat completions protocol (ADR-0015).

Standard library only. The key comes from the environment variable named in the settings and appears
nowhere else: not in an error message, a log or a file.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping

from .aisettings import Provider

TIMEOUT_SECONDS = 60
MAX_ANSWER_BYTES = 1_000_000
RETRY_STATUSES = (429, 500, 502, 503, 504)
MAX_RETRIES = 3
MAX_WAIT_SECONDS = 60


class AiError(Exception):
    """Anything that goes wrong on the way to an answer. The message never contains the key."""


class AiQuotaError(AiError):
    """The provider's quota is used up. Asking again soon does not help, so a run stops."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AiError(f"The provider answered with a redirect ({code}). Kurator does not follow redirects.")


def _key(provider: Provider, env: Mapping[str, str]) -> str | None:
    if provider.api_key_env is None:
        return None
    key = env.get(provider.api_key_env, "")
    if not key:
        raise AiError(f"The environment variable {provider.api_key_env} is not set.")
    return key


def _scrub(text: str, key: str | None) -> str:
    return text.replace(key, "***") if key else text


def _request(provider: Provider, system: str, user: str, key: str | None) -> urllib.request.Request:
    body = {
        "model": provider.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
    }
    if provider.json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json", "User-Agent": "kurator"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = provider.base_url.rstrip("/") + "/chat/completions"
    return urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")


def _text_of(raw: bytes) -> str:
    try:
        content = json.loads(raw)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise AiError("The provider's answer has no text in the expected place.") from error
    if not isinstance(content, str) or not content.strip():
        raise AiError("The provider's answer is empty.")
    return content


class Pacer:
    """Keeps a minimum pause between requests, for providers with a low rate limit."""

    def __init__(self, min_interval: float, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.min_interval, self._sleep, self._clock = min_interval, sleep, clock
        self._last: float | None = None

    def wait(self) -> None:
        if self.min_interval > 0 and self._last is not None:
            remaining = self.min_interval - (self._clock() - self._last)
            if remaining > 0:
                self._sleep(remaining)
        self._last = self._clock()


def _describe(error: urllib.error.HTTPError, key: str | None) -> tuple[str, bool, float | None]:
    """The provider's message on one line, whether it says a quota is used up for the day, and the seconds
    it asks us to wait. Providers differ, so this looks for the signs that Google and OpenAI send."""
    body = _scrub(error.read(4000).decode("utf-8", "replace"), key)
    message = " ".join(body.split())
    try:
        data = json.loads(body)
        problem = (data[0] if isinstance(data, list) and data else data)["error"]
        message = " ".join(str(problem.get("message", problem) if isinstance(problem, dict) else problem).split())
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    exhausted = bool(re.search(r"PerDay|insufficient_quota|daily", body, re.I))
    delay = re.search(r'"retryDelay"\s*:\s*"([\d.]+)s"', body)
    return message[:300], exhausted, float(delay.group(1)) if delay else None


def _pause_before_retry(error: urllib.error.HTTPError, attempt: int, asked: float | None) -> float:
    """Retry-After if the provider sends seconds, else the delay in its message, else 1, 2, 4. Max a minute."""
    try:
        wanted = float(error.headers.get("Retry-After", ""))
    except ValueError:
        wanted = asked if asked is not None else 2 ** attempt
    return min(max(wanted, 0), MAX_WAIT_SECONDS)


def complete(
    provider: Provider, system: str, user: str, *, env: Mapping[str, str] = os.environ,
    timeout: float = TIMEOUT_SECONDS, pacer: Pacer | None = None, sleep: Callable[[float], None] = time.sleep,
) -> str:
    """One question, one answer. Raises AiError and sends nothing if the key is missing.

    A busy provider (429 or a server error) is asked again up to three times."""
    key = _key(provider, env)
    opener = urllib.request.build_opener(_NoRedirect)
    for attempt in range(MAX_RETRIES + 1):
        if pacer:
            pacer.wait()
        try:
            with opener.open(_request(provider, system, user, key), timeout=timeout) as response:
                raw = response.read(MAX_ANSWER_BYTES + 1)
            break
        except AiError:
            raise
        except urllib.error.HTTPError as error:
            message, exhausted, asked = _describe(error, key)
            error.close()
            if error.code == 429 and (exhausted or (asked is not None and asked > MAX_WAIT_SECONDS)):
                raise AiQuotaError(f"The provider's quota is used up: {message}") from None
            if error.code in RETRY_STATUSES and attempt < MAX_RETRIES:
                sleep(_pause_before_retry(error, attempt, asked))
                continue
            raise AiError(f"The provider answered HTTP {error.code}: {message}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise AiError(f"No answer from the provider: {_scrub(str(getattr(error, 'reason', error)), key)}") from None
    if len(raw) > MAX_ANSWER_BYTES:
        raise AiError("The provider's answer is larger than Kurator accepts.")
    return _text_of(raw)
