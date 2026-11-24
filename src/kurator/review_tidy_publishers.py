"""Review pages for the publishers of the tidy archive (ADR-0021): the list with the spellings, add and remove.

A mixin for the review server. The domain logic is in `publishers`, and everything shown is escaped.
"""

from html import escape as e

from .publishers import add_publisher, candidates, publisher_sources, remove_publisher
from .webbase import BadRequest

SHOWN_CANDIDATES = 100


class TidyPublisherPages:
    """Needs `layout` and `config` from the server class."""

    def page_tidy_publishers(self, conn, query) -> str:
        sources = publisher_sources(conn, self.config)
        rows = []
        for name in sorted(sources):
            parts = []
            for spelling, origin in sorted(sources[name].items()):
                remove = (
                    f' <form class="inline" method="post" action="/tidy-pub-remove"><input type="hidden" name="name" value="{e(name)}">'
                    f'<input type="hidden" name="spelling" value="{e(spelling)}"><button title="Remove this spelling">×</button></form>'
                    if origin == "catalog" else ""
                )
                parts.append(f'<span class="chip">{e(spelling)}</span><span class="muted"> {e(origin)}</span>{remove}')
            whole = (
                f'<form class="inline" method="post" action="/tidy-pub-remove"><input type="hidden" name="name" value="{e(name)}">'
                f'<button class="third_party">Remove publisher</button></form>'
                if any(o == "catalog" for o in sources[name].values()) else ""
            )
            rows.append(f'<tr><td class="mono">{e(name)}</td><td>{" ".join(parts)}</td><td>{whole}</td></tr>')
        publishers = (
            f'<div class="tablewrap"><table><thead><tr><th>Publisher</th><th>Spellings</th><th></th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            if rows else '<p class="muted">No publisher yet. Add one from the names below, or in kurator.toml under [publishers].</p>'
        )
        names = sorted(sources)
        options = "".join(f'<option value="{e(n)}">{e(n)}</option>' for n in names)
        found = candidates(conn, self.config)
        cand_rows = []
        for item in found[:SHOWN_CANDIDATES]:
            add = (
                f'<form class="inline" method="post" action="/tidy-pub-add"><input type="hidden" name="spelling" value="{e(item.text)}">'
                f'<input name="name" value="{e(item.text)}" size="22"> <button class="own">Add publisher</button></form>'
            )
            alias = (
                f' <form class="inline" method="post" action="/tidy-pub-add"><input type="hidden" name="spelling" value="{e(item.text)}">'
                f'<select name="name">{options}</select> <button>Add as spelling</button></form>' if names else ""
            )
            cand_rows.append(
                f'<tr><td class="mono">{e(item.text)}</td><td class="num">{item.contents}</td>'
                f'<td class="muted mono">{e(item.example)}</td><td>{add}{alias}</td></tr>'
            )
        candidate_table = (
            '<div class="tablewrap"><table><thead><tr><th>Name in your markings</th><th>Contents</th><th>As written</th>'
            f'<th></th></tr></thead><tbody>{"".join(cand_rows)}</tbody></table></div>'
            + (f'<p class="muted">Showing {SHOWN_CANDIDATES} of {len(found)}.</p>' if len(found) > SHOWN_CANDIDATES else "")
            if cand_rows else '<p class="muted">No candidates. Names come from your owner, author and origin markings.</p>'
        )
        return self.layout("Tidy publishers", (
            '<p><a href="/tidy">Tidy</a></p><h1>Publishers</h1><p class="muted">A package whose markings or credit document '
            'mention a spelling of a publisher goes to <code>Third-party/&lt;publisher&gt;/...</code>. Entries from kurator.toml '
            f'cannot be changed here.</p>{publishers}<h2>Candidates</h2><p class="muted">The names that your markings use '
            f'most. Years, copyright signs and words such as "by" are left out, and so are your own names.</p>{candidate_table}'
        ))

    def action_tidy_pub_add(self, conn, form) -> str:
        try:
            add_publisher(conn, form.get("name", ""), form.get("spelling", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return "/tidy-publishers"

    def action_tidy_pub_remove(self, conn, form) -> str:
        remove_publisher(conn, form.get("name", ""), form.get("spelling") or None)
        return "/tidy-publishers"
