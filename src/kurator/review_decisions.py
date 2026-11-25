"""Review pages and actions for decisions: the question before a decision against the proposal (ADR-0013), and the
actions that decide, date, split and merge lineages.

A mixin for the review server.
"""

from html import escape as e
from urllib.parse import urlencode

from .classify import rebuild_family_group
from .decisions import (
    AUTHORSHIP_VALUES, clear_decision, contradicted, decide, has_evidence, set_version_date, unproven_decisions,
)
from .review_parts import family_url
from .review_queries import family_of, members_of
from .webbase import LABELS, BadRequest, safe_back, with_done


class DecisionPages:
    """Needs `layout`, `config`, `workspace` and `_hash` from the server class."""

    def page_decide_check(self, conn, query) -> str:
        """The question before a decision against the proposal is saved (ADR-0013)."""
        value = query.get("value", "")
        if value not in AUTHORSHIP_VALUES:
            raise BadRequest("Unknown classification.")
        hashes = self._decision_targets(conn, query)
        differing = self._differing(conn, hashes, value)
        if not differing:
            raise BadRequest("This decision needs no evidence.")
        proposals = sorted({LABELS[conn.execute("SELECT proposal FROM blob WHERE hash=?", (d,)).fetchone()["proposal"]] for d in differing})
        back = safe_back(query.get("back", "/"))
        hidden = "".join(
            f'<input type="hidden" name="{k}" value="{e(query.get(k, ""))}">' for k in ("h", "scope", "value", "note")
        )
        return self.layout("Decision", (
            "<h1>This differs from the proposal</h1>"
            f'<div class="card"><p>You chose <strong>{e(LABELS[value])}</strong>. The tool proposed '
            f'<strong>{e(" and ".join(proposals))}</strong> for {len(differing)} of {len(hashes)} '
            f'{"content" if len(hashes) == 1 else "contents"}.</p>'
            "<p class=\"muted\">Mark the notice or name that convinced you, and rules can find the same evidence "
            "in other files.</p>"
            f'<p><a class="button" data-key="m" href="/blob?h={differing[0]}">Mark evidence<kbd>m</kbd></a> '
            f'<form class="inline" method="post" action="/decide">{hidden}'
            f'<input type="hidden" name="back" value="{e(back)}"><input type="hidden" name="confirmed" value="1">'
            '<button data-key="d">Decide without evidence<kbd>d</kbd></button></form> '
            f'<a data-key="c" href="{e(back)}">Cancel<kbd>c</kbd></a></p></div>'
        ))

    def page_unproven(self, conn, query) -> str:
        """Decisions against the proposal that carry no marked evidence."""
        found = unproven_decisions(conn)
        rows = "".join(
            f'<tr><td class="mono"><a href="/blob?h={d["hash"]}">{e(d["path"] or d["hash"][:12])}</a></td>'
            f'<td>{e(LABELS[d["authorship"]])}</td><td class="muted">{e(LABELS[d["proposal"]])}</td>'
            f'<td class="muted">{e(d["note"] or "")}</td><td class="muted">{e(d["decided_at"][:10])}</td></tr>'
            for d in found
        )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Content</th><th>You decided</th><th>Proposed</th><th>Note</th>'
            f'<th>Date</th></tr></thead><tbody>{rows}</tbody></table></div>'
            if found else '<p class="muted">Every decision against a proposal has marked evidence.</p>'
        )
        return self.layout("Without evidence", (
            f'<h1>Decisions without evidence</h1><p class="muted">{len(found)} decisions differ from the proposal and '
            'no notice or name is marked in the content. Open one and mark what convinced you, and rules can find the same '
            f'evidence elsewhere.</p>{table}'
        ))

    def _decision_targets(self, conn, values: dict) -> list[str]:
        digest = self._hash(values)
        if values.get("scope") != "family":
            return [digest]
        family = family_of(conn, digest)
        if family is None:
            raise BadRequest("This content does not belong to a lineage.")
        return [m["hash"] for m in members_of(conn, family["id"])]

    def _differing(self, conn, hashes: list[str], value: str) -> list[str]:
        """The contents this decision would overrule, if no evidence explains it yet (ADR-0013)."""
        if not self.config.require_evidence or has_evidence(conn, hashes):
            return []
        return contradicted(conn, hashes, value)

    def action_decide(self, conn, form) -> str:
        digest = self._hash(form)
        value = form.get("value", "")
        hashes = self._decision_targets(conn, form)
        if value == "clear":
            clear_decision(conn, hashes)
            return family_url(digest)
        if value not in AUTHORSHIP_VALUES:
            raise BadRequest("Unknown classification.")
        if not form.get("confirmed") and self._differing(conn, hashes, value):
            keep = {k: form.get(k, "") for k in ("h", "scope", "value", "note", "back")}
            return f"/decide-check?{urlencode(keep)}"
        decide(conn, hashes, value, form.get("note", "").strip() or None)
        back = form.get("back", "/")
        return with_done(back, digest)

    def action_date(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            set_version_date(conn, digest, form.get("date", "").strip())
        except ValueError as error:
            raise BadRequest(str(error)) from error
        rebuild_family_group(conn, self.workspace, digest)
        return family_url(digest)

    def action_split(self, conn, form) -> str:
        digest = self._hash(form)
        conn.execute("INSERT OR REPLACE INTO lineage_pin VALUES (?,?)", (digest, f"split-{digest[:16]}"))
        rebuild_family_group(conn, self.workspace, digest)
        return family_url(digest)

    def action_merge(self, conn, form) -> str:
        first, second = self._hash(form, "a"), self._hash(form, "b")
        families = [family_of(conn, first), family_of(conn, second)]
        if None in families or (families[0]["name"], families[0]["language"]) != (families[1]["name"], families[1]["language"]):
            raise BadRequest("Only lineages with the same name can be merged.")
        label = f"merge-{first[:16]}"
        for family in families:
            for member in members_of(conn, family["id"]):
                conn.execute("INSERT OR REPLACE INTO lineage_pin VALUES (?,?)", (member["hash"], label))
        rebuild_family_group(conn, self.workspace, first)
        return family_url(first)
