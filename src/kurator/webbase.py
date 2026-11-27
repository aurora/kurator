"""Pieces shared by the review pages."""

import re

HASH = re.compile(r"[0-9a-f]{64}")
LABELS = {
    "own": "Own", "group": "Shared", "likely_own": "Probably own", "third_party": "Third-party",
    "mixed": "Mixed names", None: "Unknown",
}


class BadRequest(Exception):
    pass


def valid_hash(values: dict, key: str = "h") -> str:
    digest = values.get(key, "")
    if not HASH.fullmatch(digest):
        raise BadRequest("Invalid hash.")
    return digest


def parse_id(values: dict, key: str = "id") -> int:
    try:
        return int(values.get(key, ""))
    except ValueError as error:
        raise BadRequest("Invalid number.") from error


def hashes_of(form: dict) -> list[str]:
    """All values of the repeated field "h", each checked. The server hands them over as form["_all"]."""
    chosen = form.get("_all", {}).get("h", [])
    if not chosen or len(chosen) > 1000 or not all(HASH.fullmatch(h) for h in chosen):
        raise BadRequest("Choose at least one content.")
    return list(dict.fromkeys(chosen))


def safe_back(back: str) -> str:
    """Only targets inside this UI, never a foreign address."""
    return back if back.startswith("/") and not back.startswith("//") and "\\" not in back else "/"


def with_done(back: str, digest: str) -> str:
    back = safe_back(back)
    separator = "&" if "?" in back else "?"
    return f"{back}{separator}done={digest}"
