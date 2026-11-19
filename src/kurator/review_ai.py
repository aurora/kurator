"""Review pages for AI suggestions (ADR-0015, ADR-0016): the card beside a text, accept or dismiss, the list.

A mixin for the review server. The domain logic is in `aisuggest`, and everything shown is escaped.
"""

from html import escape as e

from urllib.parse import urlencode

from .aiclient import complete
from .aigate import HEAD_CHARS
from .aisuggest import (
    PROMPT_VERSION, accept_suggestion, ask_about, derive_value, dismiss_suggestion, open_suggestions, quotes_of,
    status_counts,
)
from .preview import decode_text
from .textcodec import Texts, encoding_of
from .webbase import LABELS, BadRequest, parse_id, with_done

QUOTE_SHOWN = 160
ASKED_WORDS = {
    "none": "asked, the model found no credit", "unverified": "asked, the quotes did not match the file",
    "dismissed": "suggestion dismissed", "accepted": "suggestion accepted",
}


def _flat(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= QUOTE_SHOWN else f"{flat[:QUOTE_SHOWN]}…"


class AiPages:
    """Needs `layout`, `workspace`, `config`, `read_blob`, `_hash` and `_apply_annotations` from the server class."""

    def ai_marks(self, row) -> list[dict]:
        """The quotes as ranges, so the text can show where the model found them."""
        return [{"start": q.start, "end": q.end, "meaning": "ai"} for q in quotes_of(row)]

    def _value_chip(self, row) -> str:
        value = derive_value([q.text for q in quotes_of(row)], self.config)
        return f'<span class="chip {value}">{e(LABELS[value])}</span>'

    def ai_card(self, row, back: str) -> str:
        quotes = "".join(f'<li class="mono">{e(_flat(q.text))}</li>' for q in quotes_of(row))
        fields = (
            f'<input type="hidden" name="h" value="{row["hash"]}"><input type="hidden" name="model" value="{e(row["model"])}">'
            f'<input type="hidden" name="version" value="{row["prompt_version"]}"><input type="hidden" name="back" value="{back}">'
        )
        return (
            '<div class="ai-card card">'
            f'<p><strong>AI suggestion</strong> {self._value_chip(row)} <span class="muted">{e(row["model"])}</span></p>'
            f'<p class="muted">{e(row["reason"])}</p><ul class="ai-quotes">{quotes}</ul>'
            f'<form class="inline" method="post" action="/ai-accept">{fields}'
            '<button class="own" title="Mark the quotes as author evidence. The file stays undecided.">Accept</button></form> '
            f'<form class="inline" method="post" action="/ai-dismiss">{fields}<button>Dismiss</button></form></div>'
        )

    def ai_ask_line(self, conn, digest: str, text: str) -> str:
        """The button to ask about this file, or a note that it was asked. Nothing if no provider is set."""
        provider = self.config.ai.chosen()
        if provider is None:
            return ""
        before = conn.execute(
            "SELECT status FROM ai_suggestion WHERE hash=? AND model=? AND prompt_version=?",
            (digest, provider.model, PROMPT_VERSION),
        ).fetchone()
        if before:
            return f'<p class="muted ai-line">AI: {e(ASKED_WORDS.get(before["status"], before["status"]))}.</p>'
        host = provider.base_url.split("/")[2]
        confirm = f"Send the first {min(len(text), HEAD_CHARS)} characters of this file to {host}?"
        return (
            f'<div class="ai-line"><form class="inline" method="post" action="/ai-ask" data-ask data-confirm="{e(confirm)}">'
            f'<input type="hidden" name="h" value="{digest}"><button title="{e(confirm)}">Ask AI about this file</button></form> '
            '<span class="muted" data-ask-note></span></div>'
        )

    def page_ai(self, conn, query) -> str:
        counts = status_counts(conn)
        summary = " · ".join(
            f"{counts[status]} {label}" for status, label in (
                ("open", "open"), ("accepted", "accepted"), ("dismissed", "dismissed"),
                ("unverified", "with unverified quotes"), ("none", "found nothing"),
            )
        )
        rows = []
        for row in open_suggestions(conn):
            name = conn.execute("SELECT MIN(name) AS name FROM location WHERE hash=?", (row["hash"],)).fetchone()["name"]
            quotes = "<br>".join(e(_flat(q.text)) for q in quotes_of(row))
            rows.append(
                f'<tr><td class="mono"><a href="/blob?h={row["hash"]}">{e(name or row["hash"][:12])}</a></td>'
                f'<td>{self._value_chip(row)}</td><td class="mono">{quotes}</td>'
                f'<td class="muted">{e(row["reason"])}</td><td class="muted">{e(row["model"])}</td></tr>'
            )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>File</th><th>Suggests</th><th>Quotes</th><th>Reason</th>'
            f'<th>Model</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            if rows else '<p class="muted">No open suggestions. Ask with <code>kurator ai suggest</code>.</p>'
        )
        return self.layout("AI suggestions", f'<h1>AI suggestions</h1><p class="muted">{e(summary)}</p>{table}')

    def _suggestion_target(self, form) -> tuple[str, str, int]:
        return self._hash(form), form.get("model", ""), parse_id(form, "version")

    def action_ai_accept(self, conn, form) -> str:
        digest, model, version = self._suggestion_target(form)
        try:
            accept_suggestion(conn, digest, model, version, decode_text(self.read_blob(digest), encoding_of(conn, digest)))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        self._apply_annotations(conn, [digest], "author")
        return with_done(form.get("back", "/"), digest)

    def action_ai_dismiss(self, conn, form) -> str:
        digest, model, version = self._suggestion_target(form)
        try:
            dismiss_suggestion(conn, digest, model, version)
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return with_done(form.get("back", "/"), digest)

    def action_ai_ask(self, conn, form) -> str:
        digest, provider = self._hash(form), self.config.ai.chosen()
        if provider is None:
            raise BadRequest("No AI provider is set in kurator.toml.")
        message = ask_about(
            conn, self.config, digest, lambda system, user: complete(provider, system, user), provider.model,
            Texts(conn, self.workspace).load,
        )
        return "/blob?" + urlencode({"h": digest, "aimsg": message})
