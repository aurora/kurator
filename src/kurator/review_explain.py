"""Review pages for the AI reading of a pair (ADR-0033): the button on a card, the reading, dismissing it.

A mixin for the review server. The domain logic is in `aiexplain` and the gate in `aigate`, and everything shown
is escaped.
"""

from html import escape as e
from urllib.parse import urlencode, urlsplit

from .aiclient import complete
from .aiexplain import PROMPT_VERSION, ask_pair, dismiss_reading, expected_cost, points_of, readings_for, user_text
from .aigate import gate_pair
from .textcodec import Texts
from .webbase import BadRequest, parse_id, safe_back, valid_hash

SHORT = {
    "none": "AI: asked, the model named no change.",
    "unverified": "AI: asked, the quotes did not match the lines.",
    "dismissed": "AI: reading dismissed.",
}


class ExplainPages:
    """Needs `workspace` and `config` from the server class. Helper names carry the prefix `_why_`."""

    def explain_block(self, conn, first: str, second: str, names: tuple[str, str], back: str, query: dict) -> str:
        """What a card says about the AI: stored readings, and the button or why there is none. `names` are what
        the card calls the first and the second content; they are not sent."""
        provider = self.config.ai.chosen()
        rows = readings_for(conn, first, second)
        parts = [self._why_reading(row, {first: names[0], second: names[1]}, back) if row["status"] == "open"
                 else f'<p class="muted">{SHORT.get(row["status"], "")}</p>' for row in rows]
        if query.get("aipair") == f"{first}.{second}" and query.get("aimsg"):
            parts.append(f'<div class="flash">{e(query["aimsg"])}</div>')
        asked = provider and any(r["model"] == provider.model and r["prompt_version"] == PROMPT_VERSION for r in rows)
        if provider and not asked:
            parts.append(self._why_button(conn, provider, first, second, back))
        return "".join(parts)

    def _why_button(self, conn, provider, first: str, second: str, back: str) -> str:
        pair, reason = gate_pair(conn, self.config, first, second, Texts(conn, self.workspace).load)
        if pair is None:
            return f'<p class="muted">AI: not sent, {e(reason)}.</p>'
        host = urlsplit(provider.base_url).netloc
        cost = expected_cost(provider, user_text(pair))
        confirm = f"Send {len(pair.text)} characters of the differences between these two files to {host}? {cost}".strip()
        return (
            f'<div class="ai-line"><form class="inline" method="post" action="/ai-explain" data-ask data-confirm="{e(confirm)}">'
            f'<input type="hidden" name="a" value="{first}"><input type="hidden" name="b" value="{second}">'
            f'<input type="hidden" name="back" value="{e(back)}"><button title="{e(confirm)}">Ask AI what changed</button></form> '
            '<span class="muted" data-ask-note></span></div>'
        )

    def _why_reading(self, row, names: dict, back: str) -> str:
        sides = {"first": names[row["first"]], "second": names[row["second"]]}
        points = "".join(
            f'<li><p>{e(p.says)}</p><p class="muted">in {e(sides[p.side])}: <code>{e(p.quote)}</code></p></li>'
            for p in points_of(row)
        )
        return (
            f'<div class="ai-card card"><p><strong>AI reading</strong> <span class="muted">{e(row["model"])}. The '
            f'sentences are the model\'s; only the quotes are checked. “First” is {e(sides["first"])}, “second” is '
            f'{e(sides["second"])}.</span></p><ul class="ai-points">{points}</ul>'
            f'<form class="inline" method="post" action="/ai-explain-dismiss"><input type="hidden" name="a" value="{row["first"]}">'
            f'<input type="hidden" name="b" value="{row["second"]}"><input type="hidden" name="model" value="{e(row["model"])}">'
            f'<input type="hidden" name="version" value="{row["prompt_version"]}"><input type="hidden" name="back" value="{e(back)}">'
            '<button>Dismiss</button></form></div>'
        )

    def action_ai_explain(self, conn, form) -> str:
        first, second = valid_hash(form, "a"), valid_hash(form, "b")
        provider = self.config.ai.chosen()
        if provider is None:
            raise BadRequest("No AI provider is set in kurator.toml.")
        message = ask_pair(
            conn, self.config, first, second, lambda system, user: complete(provider, system, user), provider.model,
            Texts(conn, self.workspace).load,
        )
        back = safe_back(form.get("back", "/relations"))
        if not message:
            return back
        return f'{back}{"&" if "?" in back else "?"}{urlencode({"aimsg": message, "aipair": f"{first}.{second}"})}'

    def action_ai_explain_dismiss(self, conn, form) -> str:
        first, second = valid_hash(form, "a"), valid_hash(form, "b")
        try:
            dismiss_reading(conn, first, second, form.get("model", ""), parse_id(form, "version"))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return safe_back(form.get("back", "/relations"))
