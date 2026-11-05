"""Pieces shared by the review pages."""

import re

HASH = re.compile(r"[0-9a-f]{64}")


class BadRequest(Exception):
    pass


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
