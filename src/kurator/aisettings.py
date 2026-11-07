"""The `[ai]` section of kurator.toml (ADR-0015): which provider to use, and the limits of a run.

A provider holds the *name* of the environment variable with the key, never the key itself.
"""

from dataclasses import dataclass, field
from urllib.parse import urlsplit

PROTOCOLS = ("openai",)
LOOPBACK = ("localhost", "127.0.0.1", "::1")
_PROVIDER_KEYS = {"protocol", "base_url", "model", "api_key_env", "json_mode", "min_interval_seconds"}
_AI_KEYS = {"provider", "providers", "max_requests", "max_characters"}


@dataclass
class Provider:
    name: str
    protocol: str
    base_url: str
    model: str
    api_key_env: str | None = None
    json_mode: bool = True  # ask for a JSON answer; switch off for a provider that rejects it
    min_interval_seconds: float = 0  # pause between requests, for providers with a low rate limit


@dataclass
class AiSettings:
    provider: str | None = None
    providers: dict[str, Provider] = field(default_factory=dict)
    max_requests: int = 200
    max_characters: int = 400_000

    def chosen(self) -> Provider | None:
        return self.providers.get(self.provider) if self.provider else None


def _provider(name: str, table: dict) -> Provider:
    unknown = sorted(set(table) - _PROVIDER_KEYS)
    if unknown:
        raise ValueError(
            f"[ai.providers.{name}]: unknown setting {', '.join(unknown)}. "
            "Keys are never stored here: name the environment variable in api_key_env."
        )
    protocol = str(table.get("protocol", "")).strip()
    if protocol not in PROTOCOLS:
        raise ValueError(f"[ai.providers.{name}]: protocol must be one of {', '.join(PROTOCOLS)}")
    model = str(table.get("model", "")).strip()
    if not model:
        raise ValueError(f"[ai.providers.{name}]: model is missing")
    base_url = str(table.get("base_url", "")).strip()
    parts = urlsplit(base_url)
    local = parts.hostname in LOOPBACK
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError(f"[ai.providers.{name}]: base_url must use https, except for this machine")
    if not parts.hostname:
        raise ValueError(f"[ai.providers.{name}]: base_url has no host")
    api_key_env = str(table.get("api_key_env", "")).strip() or None
    if api_key_env is None and not local:
        raise ValueError(f"[ai.providers.{name}]: api_key_env is missing (the name of the environment variable)")
    pause = table.get("min_interval_seconds", 0)
    if isinstance(pause, bool) or not isinstance(pause, (int, float)) or pause < 0:
        raise ValueError(f"[ai.providers.{name}]: min_interval_seconds must be a number of at least 0")
    return Provider(name, protocol, base_url, model, api_key_env, bool(table.get("json_mode", True)), pause)


def build_ai_settings(table: dict) -> AiSettings:
    """Raises ValueError for a mistake. A missing section means no AI."""
    unknown = sorted(set(table) - _AI_KEYS)
    if unknown:
        raise ValueError(f"[ai]: unknown setting {', '.join(unknown)}")
    defaults = AiSettings()
    providers = {name: _provider(name, values) for name, values in table.get("providers", {}).items()}
    chosen = table.get("provider")
    if chosen is not None and chosen not in providers:
        raise ValueError(f"[ai]: provider {chosen!r} has no section [ai.providers.{chosen}]")
    limits = {}
    for key in ("max_requests", "max_characters"):
        value = table.get(key, getattr(defaults, key))
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(f"[ai]: {key} must be a whole number of at least 1")
        limits[key] = value
    return AiSettings(chosen, providers, **limits)
