"""Review pages for rules from annotations (ADR-0012): make a rule, check its hits, confirm in bulk.

A mixin for the review server. The domain logic is in `rules`, and everything shown is escaped.
"""

from collections import defaultdict
from html import escape as e
from urllib.parse import urlencode

from .annotations import MEANINGS
from .classify import apply_annotation_authorship, rebuild_family_group, text_authorship
from .dating import marked_year
from .rules import (
    ANY_NUMBER, clear_exceptions, confirm_hits, create_rule, delete_rule, exception_count, find_conflicts,
    get_rule, list_rules, normalise_pattern, pattern_from_text, reject_hits, scan_hits, text_of,
)
from .webbase import BadRequest, hashes_of, parse_id

SAMPLE_HITS = 15
SHOWN_HITS = 200


class RulePages:
    """Needs `layout`, `workspace` and `config` from the server class."""

    def _load_text(self, digest: str) -> str | None:
        return text_of(self.workspace, digest)

    def _hits(self, conn, rules) -> dict:
        return scan_hits(conn, rules, self._load_text)

    def _value_of(self, meaning: str, text: str) -> str:
        if meaning == "year":
            return str(marked_year(text))
        return str(text_authorship(text, self.config))

    def _names(self, conn, digests: list[str]) -> dict[str, str]:
        names = {}
        for digest in digests:
            row = conn.execute("SELECT logical_path FROM location WHERE hash=? ORDER BY logical_path LIMIT 1", (digest,)).fetchone()
            names[digest] = row["logical_path"] if row else digest[:12]
        return names

    def _hit_rows(self, conn, hits, checkbox: bool) -> str:
        names = self._names(conn, [h.digest for h in hits])
        rows = []
        for hit in hits:
            box = f'<td><input type="checkbox" name="h" value="{hit.digest}" checked></td>' if checkbox else ""
            rows.append(
                f'<tr>{box}<td class="mono"><a href="/blob?h={hit.digest}">{e(names[hit.digest])}</a></td>'
                f'<td class="mono">{e(hit.before)}<mark class="note note-{hit.meaning}">{e(hit.matched)}</mark>{e(hit.after)}</td></tr>'
            )
        return "".join(rows)

    # ---- Pages ----

    def page_rule_new(self, conn, query) -> str:
        note = conn.execute("SELECT * FROM annotation WHERE id=?", (parse_id(query, "a"),)).fetchone()
        if note is None:
            raise BadRequest("Unknown marking.")
        meaning = query.get("meaning") if query.get("meaning") in MEANINGS else note["meaning"]
        any_number = query.get("n") == "1"
        pattern = query["pattern"] if "pattern" in query else pattern_from_text(note["text"], any_number)
        problem, preview = "", ""
        try:
            pattern = normalise_pattern(pattern, meaning)
        except ValueError as error:
            problem = f'<div class="flash">{e(str(error))}</div>'
        if not problem:
            fake = [{"id": 0, "pattern": pattern, "meaning": meaning}]
            hits = self._hits(conn, fake).get(0, [])
            sample = self._hit_rows(conn, hits[:SAMPLE_HITS], checkbox=False)
            more = f'<p class="muted">… and {len(hits) - SAMPLE_HITS} more</p>' if len(hits) > SAMPLE_HITS else ""
            preview = (
                f'<h2>{len(hits)} contents match</h2><p class="muted">Contents already marked here, and the one you '
                f'marked, are not counted.</p>'
                + (f'<div class="tablewrap"><table><tr><th>File</th><th>Match</th></tr>{sample}</table></div>{more}' if hits else "")
            )
        base = {"a": note["id"], "n": "0" if any_number else "1"}
        toggle = (
            f'<a href="/rule-new?{e(urlencode({"a": note["id"], "n": base["n"]}))}">'
            f'{"Use the exact text" if any_number else "Match any number"}</a>'
        )
        options = "".join(f'<option value="{m}"{" selected" if m == meaning else ""}>{m}</option>' for m in MEANINGS)
        body = (
            f'<p><a href="/blob?h={note["hash"]}">Back to the file</a></p><h1>New rule</h1>'
            f'<p class="muted">Based on your marking: <span class="mono">{e(note["text"])}</span> ({e(note["meaning"])}). '
            f'In the pattern, <span class="mono">{e(ANY_NUMBER)}</span> matches any number and spaces match any blanks. '
            f'Hits are only suggestions until you confirm them. {toggle}</p>{problem}'
            f'<form class="card rule-form" method="post" action="/rule-create">'
            f'<input type="hidden" name="a" value="{note["id"]}">'
            f'<label>Pattern <input class="mono" name="pattern" value="{e(pattern)}" size="50"></label> '
            f'<label>Meaning <select name="meaning">{options}</select></label> '
            f'<button formmethod="get" formaction="/rule-new">Update preview</button> '
            f'<button class="own big"{" disabled" if problem else ""}>Save rule</button></form>{preview}'
        )
        return self.layout("New rule", body)

    def page_rules(self, conn, query) -> str:
        rules = list_rules(conn)
        hits = self._hits(conn, rules)
        rows = "".join(
            f'<tr><td class="mono"><a href="/rule?id={r["id"]}">{e(r["pattern"])}</a></td><td>{e(r["meaning"])}</td>'
            f'<td class="num">{len(hits.get(r["id"], []))}</td><td class="num">{exception_count(conn, r["id"])}</td></tr>'
            for r in rules
        )
        table = (
            f'<div class="tablewrap"><table><tr><th>Pattern</th><th>Meaning</th><th>Open hits</th><th>Rejected</th></tr>{rows}</table></div>'
            if rules else
            '<p class="muted">No rules yet. Mark evidence in a file, then choose "Make rule" next to the marking.</p>'
        )
        return self.layout("Rules", f'<h1>Rules</h1>{table}{self._conflicts(conn, rules, hits)}')

    def _conflicts(self, conn, rules, hits) -> str:
        found = find_conflicts(hits, self._value_of)
        if not found:
            return ""
        patterns = {r["id"]: r["pattern"] for r in rules}
        names = self._names(conn, [digest for digest, _ in found])
        items = "".join(
            f'<tr><td class="mono"><a href="/blob?h={digest}">{e(names[digest])}</a></td><td>'
            + "<br>".join(
                f'<a href="/rule?id={rule_id}" class="mono">{e(patterns[rule_id])}</a> suggests {e(value)}'
                for rule_id, value, _ in entries
            )
            + "</td></tr>"
            for digest, entries in found[:SHOWN_HITS]
        )
        return (
            f'<h2>Conflicts ({len(found)})</h2><p class="muted">Two rules suggest different values for these contents. '
            f'Neither is applied until you confirm one.</p><div class="tablewrap"><table>{items}</table></div>'
        )

    def page_rule(self, conn, query) -> str:
        try:
            rule = get_rule(conn, parse_id(query))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        hits = self._hits(conn, [rule]).get(rule["id"], [])
        shown = hits[:SHOWN_HITS]
        hidden = f'<p class="muted">Showing {SHOWN_HITS} of {len(hits)}. Confirm these, then reload for the rest.</p>' if len(hits) > SHOWN_HITS else ""
        rejected = exception_count(conn, rule["id"])
        hidden_note = f"{rejected} rejected" if rejected else ""
        identity = f'<input type="hidden" name="id" value="{rule["id"]}">'
        if shown:
            listing = (
                f'<form method="post" action="/rule-confirm">{identity}'
                f'<div class="tablewrap"><table><tr><th></th><th>File</th><th>Match</th></tr>{self._hit_rows(conn, shown, True)}</table></div>{hidden}'
                f'<p><button class="own big" formaction="/rule-confirm">Confirm selected</button> '
                f'<button formaction="/rule-reject">Reject selected</button> '
                f'<span class="muted">Confirming marks each file as {e(rule["meaning"])}.</span></p></form>'
            )
        else:
            listing = '<p class="muted">No open hits.</p>'
        restore = (
            f'<form class="inline" method="post" action="/rule-restore">{identity}<button>Restore {rejected} rejected</button></form> '
            if rejected else ""
        )
        delete = f'<form class="inline" method="post" action="/rule-delete">{identity}<button class="third_party">Delete rule</button></form>'
        return self.layout(
            "Rule",
            f'<p><a href="/rules">All rules</a></p><h1 class="mono">{e(rule["pattern"])}</h1>'
            f'<p class="muted">Meaning: {e(rule["meaning"])} · {len(hits)} open hits {e(hidden_note)}</p>{listing}<p>{restore}{delete}</p>',
        )

    # ---- Actions ----

    def action_rule_create(self, conn, form) -> str:
        try:
            rule_id = create_rule(conn, form.get("pattern", ""), form.get("meaning", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return f"/rule?id={rule_id}"

    def action_rule_confirm(self, conn, form) -> str:
        rule_id, hashes = parse_id(form), hashes_of(form)
        try:
            rule = get_rule(conn, rule_id)
            confirm_hits(conn, rule_id, hashes, self._load_text)
        except ValueError as error:
            raise BadRequest(str(error)) from error
        self._apply_annotations(conn, hashes, rule["meaning"])
        return f"/rule?id={rule_id}"

    def action_rule_reject(self, conn, form) -> str:
        rule_id = parse_id(form)
        try:
            reject_hits(conn, rule_id, hashes_of(form))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return f"/rule?id={rule_id}"

    def action_rule_restore(self, conn, form) -> str:
        rule_id = parse_id(form)
        clear_exceptions(conn, rule_id)
        return f"/rule?id={rule_id}"

    def action_rule_delete(self, conn, form) -> str:
        delete_rule(conn, parse_id(form))
        return "/rules"

    def _apply_annotations(self, conn, digests: list[str], meaning: str) -> None:
        """Brings the derived values that markings feed up to date, without a full classify run."""
        if meaning in ("owner", "author"):
            apply_annotation_authorship(conn, digests, self.config)
        elif meaning == "year":
            # One rebuild per group of lineages, however many of its versions changed.
            groups = defaultdict(list)
            for digest in digests:
                row = conn.execute(
                    "SELECT f.name, f.language FROM family f JOIN family_member m ON m.family_id=f.id WHERE m.hash=?", (digest,)
                ).fetchone()
                if row:
                    groups[(row["name"], row["language"])].append(digest)
            for members in groups.values():
                rebuild_family_group(conn, self.workspace, members[0])
