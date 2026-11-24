"""Review pages for the tidy archive (ADR-0020): the list of path rules, the hits per rule, confirm and remove.

A mixin for the review server. The domain logic is in `tidy`, and everything shown is escaped. The pages for
packages, libraries and publishers are mixins of their own (`review_tidy_packages`, `review_tidy_libraries`,
`review_tidy_publishers`) and use the helpers here.
"""

from collections import Counter, defaultdict
from html import escape as e
from urllib.parse import urlencode

from .tidy import (
    clear_exceptions, compile_rules, confirm_hits, exception_count, find_hits, placed_count, reject_hits, undo_rule,
)
from .publishers import effective_publishers
from .tidylibraries import find_libraries
from .tidynames import set_name
from .tidypackages import find_packages
from .webbase import BadRequest, hashes_of, parse_id

SHOWN_ITEMS = 1000


class TidyPages:
    """Needs `layout` and `config` from the server class. Helper names carry the prefix `_tidy_`, because the
    mixins share one namespace. `_tidy_flash` and `_tidy_set` are shared with the other tidy mixins."""

    def _tidy_rule(self, values: dict):
        """(number, the rule, all rules). The form carries the pattern too, so a changed rules list is noticed."""
        rules = compile_rules(self.config.tidy_rules)
        number = parse_id(values, "n")
        if not 1 <= number <= len(rules):
            raise BadRequest("There is no such rule.")
        if "pattern" in values and values["pattern"] != rules[number - 1].pattern:
            raise BadRequest("The rules changed. Reload the page.")
        return number, rules[number - 1], rules

    def page_tidy(self, conn, query) -> str:
        rules = compile_rules(self.config.tidy_rules)
        hits = find_hits(conn, rules)
        rows = []
        for number, (rule, found) in enumerate(zip(rules, hits), 1):
            kinds = ", ".join(f"{n} {k}" for k, n in Counter(h.kind or "unknown" for h in found).most_common(3))
            rows.append(
                f'<tr><td class="num">{number}</td><td class="mono"><a href="/tidy-rule?n={number}">{e(rule.pattern)}</a></td>'
                f'<td class="mono">{e(rule.category)}</td><td class="num">{len(found)}</td>'
                f'<td class="num">{placed_count(conn, rule)}</td><td class="num">{exception_count(conn, rule) or ""}</td>'
                f'<td class="muted">{e(kinds)}</td></tr>'
            )
        total = conn.execute("SELECT COUNT(*) FROM placement").fetchone()[0]
        proposed = [p for p in find_packages(conn, self.config) if p.category]
        libraries = find_libraries(conn, self.config)
        by_library = (
            f'<p><a href="/tidy-libraries">Libraries</a>: {len(libraries)} units that several programs use, with '
            f'{sum(len(l.versions) for l in libraries)} versions. They are kept apart from the projects.</p>'
        )
        by_publisher = (
            f'<p><a href="/tidy-publishers">Publishers</a>: {len(effective_publishers(conn, self.config))} names, and the names '
            f'in your markings that could become one.</p>'
        )
        by_package = (
            f'<p><a href="/tidy-packages">Proposals by package</a>: {len(proposed)} packages with {sum(len(p.items) for p in proposed)} '
            f'contents. They follow what the catalog knows: kind, authorship and the publisher.</p>'
        )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>#</th><th>Pattern</th><th>Goes to</th><th>Open</th><th>Placed</th>'
            f'<th>Removed</th><th>Kinds</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            if rows else
            '<p class="muted">No rules yet. Add <code>[[tidy.rules]]</code> with a pattern and a category to kurator.toml '
            '(see kurator.example.toml), for example everything below one folder as one product.</p>'
        )
        return self.layout(
            "Tidy", f'<h1>Tidy archive</h1><p class="muted">{total} contents are placed. '
            f'<code>kurator tidy build --out DIR</code> writes the tree.</p>{by_library}{by_package}{by_publisher}<h2>Rules by path</h2>{table}',
        )

    def _tidy_flash(self, query) -> str:
        try:
            if "took_back" in query:
                return f'<div class="flash">Took back {int(query["took_back"])} placements.</div>'
            placed, skipped = int(query.get("placed", "")), int(query.get("skipped", "0"))
        except ValueError:
            return ""
        more = f", {skipped} skipped (not in the list)" if skipped else ""
        return f'<div class="flash">{placed} placed{more}.</div>'

    def page_tidy_rule(self, conn, query) -> str:
        number, rule, rules = self._tidy_rule(query)
        found = find_hits(conn, rules)[number - 1]
        by_kind = defaultdict(list)
        for hit in found[:SHOWN_ITEMS]:
            by_kind[hit.kind or "unknown"].append(hit)
        sections = []
        for kind, hits in sorted(by_kind.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            rows = "".join(
                f'<tr><td><input type="checkbox" name="h" value="{hit.hash}" checked></td>'
                f'<td class="mono"><a href="/blob?h={hit.hash}">{e(hit.path)}</a></td>'
                f'<td class="mono muted">{e(rule.category + "/" + hit.rel)}</td></tr>'
                for hit in hits
            )
            sections.append(f'<h2>{e(kind)} ({len(hits)})</h2><div class="tablewrap"><table>{rows}</table></div>')
        placed, removed = placed_count(conn, rule), exception_count(conn, rule)
        hidden = f'<input type="hidden" name="n" value="{number}"><input type="hidden" name="pattern" value="{e(rule.pattern)}">'
        cut = (
            f'<p class="muted">Showing {SHOWN_ITEMS} of {len(found)}. Confirm these, then reload for the rest.</p>'
            if len(found) > SHOWN_ITEMS else ""
        )
        listing = (
            f'<form method="post" action="/tidy-confirm">{hidden}{"".join(sections)}{cut}'
            f'<p><button class="own big" formaction="/tidy-confirm">Confirm checked</button> '
            f'<button formaction="/tidy-reject">Remove checked</button></p></form>'
            if found else '<p class="muted">No open hits.</p>'
        )
        extras = ""
        if removed:
            extras += f'<form class="inline" method="post" action="/tidy-restore">{hidden}<button>Restore {removed} removed</button></form> '
        if placed:
            extras += f'<form class="inline" method="post" action="/tidy-undo">{hidden}<button class="third_party">Take back {placed} placed</button></form>'
        return self.layout("Tidy rule", (
            f'<p><a href="/tidy">All rules</a></p><h1 class="mono">{e(rule.pattern)}</h1>'
            f'<p>Goes to <strong class="mono">{e(rule.category)}</strong>. {len(found)} open, {placed} placed, {removed} removed. '
            f'Confirming places each checked content there, at the path shown. The first rule that matches a content wins.</p>'
            f'{self._tidy_flash(query)}{listing}<p>{extras}</p>'
        ))

    def action_tidy_confirm(self, conn, form) -> str:
        number, rule, rules = self._tidy_rule(form)
        placed, skipped = confirm_hits(conn, rule, hashes_of(form), rules)
        return f"/tidy-rule?{urlencode({'n': number, 'placed': placed, 'skipped': skipped})}"

    def action_tidy_reject(self, conn, form) -> str:
        number, rule, _ = self._tidy_rule(form)
        reject_hits(conn, rule, hashes_of(form))
        return f"/tidy-rule?n={number}"

    def action_tidy_restore(self, conn, form) -> str:
        number, rule, _ = self._tidy_rule(form)
        clear_exceptions(conn, rule)
        return f"/tidy-rule?n={number}"

    def action_tidy_undo(self, conn, form) -> str:
        number, rule, _ = self._tidy_rule(form)
        return f"/tidy-rule?{urlencode({'n': number, 'took_back': undo_rule(conn, rule)})}"

    def _tidy_set(self, conn, form, kind: str, key: str, back: str) -> str:
        try:
            set_name(conn, kind, key, form.get("name", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return back
