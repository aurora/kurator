"""Estimates a year from notices and dates in the head of a text file.

This is a fallback for files without a usable timestamp. A notice year often just means "not
earlier than this", so callers must keep the result marked as an estimate (see ADR-0010).
"""

import re
from datetime import datetime

HEADER_CHARACTERS = 4096
_NOTICE = re.compile(r"\(c\)|©|\bcopyright\b|\b(?:coded|written|programmed|programmiert|geschrieben)\b", re.I)
_NOTICE_REACH = 45
_YEAR = re.compile(r"(?<![\w.])(19[7-9]\d|20\d\d|[7-9]\d)(?![\w%]|\.\d)")
_DATE = re.compile(r"(?<![\w.])(\d{1,2})([./-])(\d{1,2})\2(19[7-9]\d|20\d\d|[7-9]\d)(?![\w.]*\d)")


def _full_year(text: str) -> int:
    year = int(text)
    return year + 1900 if year < 100 else year


def _valid_date(first: str, second: str) -> bool:
    day, month = int(first), int(second)
    return (1 <= day <= 31 and 1 <= month <= 12) or (1 <= month <= 31 and 1 <= day <= 12)


def _years_in_line(line: str) -> list[int]:
    years = []
    for match in _NOTICE.finditer(line):
        reach = line[match.end():match.end() + _NOTICE_REACH]
        years += [_full_year(found) for found in _YEAR.findall(reach)]
    for first, _, second, year in _DATE.findall(line):
        if _valid_date(first, second):
            years.append(_full_year(year))
    return years


def estimate_year(text: str) -> tuple[int, str] | None:
    """Returns the latest plausible year and the line it came from."""
    this_year = datetime.now().year
    best = None
    for line in text[:HEADER_CHARACTERS].splitlines():
        for year in _years_in_line(line):
            if year <= this_year and (best is None or year > best[0]):
                best = (year, " ".join(line.split())[:160])
    return best


def marked_year(text: str) -> int | None:
    """The latest plausible year in a text that a human marked as a year. No notice keyword is needed."""
    years = [_full_year(found) for found in _YEAR.findall(text)]
    years += [_full_year(year) for first, _, second, year in _DATE.findall(text) if _valid_date(first, second)]
    this_year = datetime.now().year
    return max((year for year in years if year <= this_year), default=None)
