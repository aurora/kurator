"""Talks to an AI provider with the OpenAI-style chat completions protocol (ADR-0015).

Standard library only. The key comes from the environment variable named in the settings and appears
nowhere else: not in an error message, a log or a file.
"""

import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping

from .aisettings import Provider

TIMEOUT_SECONDS = 60
MAX_ANSWER_BYTES = 1_000_000


class AiError(Exception):
    """Anything that goes wrong on the way to an answer. The message never contains the key."""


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


def complete(
    provider: Provider, system: str, user: str, *, env: Mapping[str, str] = os.environ, timeout: float = TIMEOUT_SECONDS
) -> str:
    """One question, one answer. Raises AiError and sends nothing if the key is missing."""
    key = _key(provider, env)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(_request(provider, system, user, key), timeout=timeout) as response:
            raw = response.read(MAX_ANSWER_BYTES + 1)
    except AiError:
        raise
    except urllib.error.HTTPError as error:
        detail = _scrub(error.read(200).decode("utf-8", "replace"), key)
        raise AiError(f"The provider answered HTTP {error.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise AiError(f"No answer from the provider: {_scrub(str(getattr(error, 'reason', error)), key)}") from None
    if len(raw) > MAX_ANSWER_BYTES:
        raise AiError("The provider's answer is larger than Kurator accepts.")
    return _text_of(raw)
