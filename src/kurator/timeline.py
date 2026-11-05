"""Year filter and year bar for the lists in the review UI."""

import re
from dataclasses import dataclass
from html import escape as e
from typing import Callable

_YEAR = re.compile(r"\d{4}")
_BAR_STEPS = 10


@dataclass(frozen=True)
class YearFilter:
    first: int | None = None
    last: int | None = None
    when: str = ""                  # "", "undated" or "several"

    @classmethod
    def parse(cls, query: dict) -> "YearFilter":
        def year(name):
            value = query.get(name, "")
            return int(value) if _YEAR.fullmatch(value) else None

        first, last = year("from"), year("to")
        if first is not None and last is not None and first > last:
            first, last = last, first
        when = query.get("when", "")
        return cls(first, last, when if when in ("undated", "several") else "")

    @property
    def active(self) -> bool:
        return self.first is not None or self.last is not None or bool(self.when)

    def params(self) -> dict[str, str]:
        """Query parameters that keep this filter in a link."""
        values = {"from": self.first, "to": self.last, "when": self.when}
        return {key: str(value) for key, value in values.items() if value}

    def overlaps(self, first_year: int | None, last_year: int | None) -> bool:
        if self.first is None and self.last is None:
            return True
        if first_year is None:
            return False
        return (self.last is None or first_year <= self.last) and (self.first is None or last_year >= self.first)

    def matches(self, first_year: int | None, last_year: int | None, undated: int) -> bool:
        if self.when == "undated" and not undated:
            return False
        if self.when == "several" and (first_year is None or first_year == last_year):
            return False
        return self.overlaps(first_year, last_year)


def year_of(date: str | None) -> int | None:
    return int(date[:4]) if date else None


def period_text(first: int | None, last: int | None, estimated: bool) -> str:
    """Compact period such as 1995–97. A tilde marks years that are partly estimates."""
    if first is None:
        return "–"
    mark = "~" if estimated else ""
    if first == last:
        return f"{mark}{first}"
    end = f"{last % 100:02d}" if first // 100 == last // 100 else str(last)
    return f"{mark}{first}–{end}"


def year_fields(years: list[int], chosen: YearFilter) -> str:
    """From and to selects, for use inside a filter form."""
    def select(name, label, value):
        options = "".join(
            f'<option value="{year}"{" selected" if year == value else ""}>{year}</option>' for year in years
        )
        return f'<select name="{name}" aria-label="{label} year"><option value="">{label}</option>{options}</select>'

    when = f'<input type="hidden" name="when" value="{e(chosen.when)}">' if chosen.when else ""
    return select("from", "From", chosen.first) + select("to", "To", chosen.last) + when


def year_bar(link: Callable[[int], str], counts: dict[int, int], chosen: YearFilter) -> str:
    """One column per year, gaps included, so that distances between years stay honest.

    Bar heights use CSS classes because the content security policy forbids inline styles.
    """
    if not counts:
        return ""
    peak = max(counts.values())
    columns = []
    for year in range(min(counts), max(counts) + 1):
        count = counts.get(year, 0)
        height = 0 if not count else max(1, round(count * _BAR_STEPS / peak))
        selected = chosen.first is not None and chosen.first == chosen.last == year
        label = f"{year}: {count}"
        state = " year-on" if selected else ""
        columns.append(
            f'<a class="year{state}" href="{e(link(year))}" title="{label}" aria-label="{label}">'
            f'<span class="year-track"><span class="year-mark h{height} "></span></span>'
            f'<span class="year-label">{year % 100:02d}</span></a>'
        )
    return f'<nav class="years" aria-label="Filter by year">{"".join(columns)}</nav>'
