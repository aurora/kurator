"""HTML fragments that several review pages share: chips, dates, the list beside the preview pane, decision forms.

Everything that comes from the archive is escaped.
"""

import sqlite3
from html import escape as e

from .timeline import YearFilter
from .webbase import LABELS


STATES = {
    "conflict": "Conflict", "likely": "Probably own", "group": "Group", "unknown": "Unknown",
    "own": "Own per notice", "third": "Third-party per notice", "decided": "Decided",
}
TODO_STATES = ("conflict", "likely", "group", "unknown")
DECISION_KEYS = {"own": "o", "group": "s", "third_party": "t"}


def chip(value: str | None) -> str:
    return f'<span class="chip {value or "unknown"}">{e(LABELS.get(value, str(value)))}</span>'


def state_chip(state: str) -> str:
    return f'<span class="chip {state}">{e(STATES[state])}</span>'


def family_state_cell(row: dict) -> str:
    """The state of a lineage and, once something is decided, as what."""
    verdict = row["verdict"]
    if verdict == "mixed":
        return '<span class="chip decided">Decided: mixed</span>'
    if verdict:
        return f'<span class="chip decided {verdict}">Decided: {e(LABELS[verdict])}</span>'
    if not row["decided"]:
        return state_chip(row["state"])
    values = ", ".join(LABELS[value] for value in row["decided_as"])
    return (
        f'{state_chip(row["state"])} <span class="muted">{row["decided"]} of {row["versions"]} decided '
        f'({e(values)})</span>'
    )


def decision_button(value: str, current: bool, attributes: str = "", big: bool = False, hint: str = "") -> str:
    """A button for one authorship value. The one that holds the current decision is filled and says so."""
    classes = " ".join(c for c in (value, "big" if big else "", "current" if current else "") if c)
    mark = ' aria-current="true"' if current else ""
    return f'<button class="{classes}"{attributes}{mark}>{e(LABELS[value])}{hint}</button>'


def date_text(value: str | None) -> str:
    return value[:10] if value else "–"


def version_date(member: sqlite3.Row) -> str:
    if not member["date_ok"]:
        return f'<span class="muted">unclear: {date_text(member["best_date"])}</span>'
    if member["date_source"] == "notice":
        title = f' title="{e(member["date_evidence"] or "")}"'
        return f'<span class="muted"{title}>~{member["best_date"][:4]} from notice</span>'
    if member["date_source"] == "marked":
        title = f' title="{e(member["date_evidence"] or "")}"'
        return f'<span class="muted"{title}>~{member["best_date"][:4]} marked by you</span>'
    return date_text(member["best_date"])


def when_links(url, chosen: YearFilter, counts: dict[str, int]) -> str:
    """Shortcuts for the two questions a year range cannot express."""
    parts = []
    for when, label in (("undated", "No date"), ("several", "Several years")):
        if when not in counts:
            continue
        state = ' class="on"' if chosen.when == when else ""
        target = url({"when": "" if chosen.when == when else when, "from": "", "to": ""})
        parts.append(f'<a{state} href="{e(target)}">{label} <span class="muted">{counts[when]}</span></a>')
    if chosen.active:
        parts.append(f'<a href="{e(url({"when": "", "from": "", "to": ""}))}">Clear dates</a>')
    return f'<span class="when">{" ".join(parts)}</span>'


def split_pane(listing: str) -> str:
    """Puts a list next to the preview pane. Without script or room, the list stays usable alone."""
    return (
        f'<div class="split"><div class="split-list">{listing}</div>'
        '<aside class="pane" id="preview-pane" aria-live="polite">'
        '<p class="muted">Select a row to preview it. Keys: j and k move through the list.</p></aside></div>'
    )


def family_url(digest: str) -> str:
    return f"/family?h={digest}"


def decide_form(digest: str, value: str, back: str, scope="family", big=False, keyed=False, current=False) -> str:
    key = f' data-key="{DECISION_KEYS[value]}"' if keyed else ""
    hint = f"<kbd>{DECISION_KEYS[value]}</kbd>" if keyed else ""
    return (
        f'<form class="inline" method="post" action="/decide">'
        f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="scope" value="{scope}">'
        f'<input type="hidden" name="value" value="{value}"><input type="hidden" name="back" value="{e(back)}">'
        f'{decision_button(value, current, key, big, hint)}</form>'
    )


def highlight(text: str, notes: list) -> str:
    """Escaped text with a <mark> around every marked range. Overlapping ranges share their segments."""
    if not notes:
        return e(text)
    cuts = sorted({0, len(text), *(n["start"] for n in notes), *(n["end"] for n in notes)})
    parts = []
    for start, end in zip(cuts, cuts[1:]):
        meanings = [n["meaning"] for n in notes if n["start"] <= start and end <= n["end"]]
        if meanings:
            classes = " ".join(f"note-{m}" for m in dict.fromkeys(meanings))
            parts.append(f'<mark class="note {classes}" title="{e(", ".join(dict.fromkeys(meanings)))}">{e(text[start:end])}</mark>')
        else:
            parts.append(e(text[start:end]))
    return "".join(parts)
