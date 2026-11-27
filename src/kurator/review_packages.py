"""Review pages for package credit (ADR-0017): the documents, the list per document, confirm and remove.

A mixin for the review server. The domain logic is in `packages`, and everything shown is escaped.
"""

from collections import defaultdict
from html import escape as e
from urllib.parse import urlencode

from .packages import clear_exceptions, confirm_offer, find_offers, reject_contents
from .webbase import LABELS, BadRequest, hashes_of

SHOWN_ITEMS = 1000
SHOWN_CONFLICTS = 200


class PackagePages:
    """Needs `layout`, `config` and `_hash` from the server class. Helper names carry the prefix `_pkg_`, because the mixins share one namespace."""

    def _pkg_credit_texts(self, conn, doc_hash: str) -> list[str]:
        rows = conn.execute(
            "SELECT text FROM annotation WHERE hash=? AND meaning IN ('owner','author') ORDER BY start", (doc_hash,)
        )
        return [" ".join(row["text"].split()) for row in rows]

    def _pkg_chip(self, value: str) -> str:
        return f'<span class="chip {value}">{e(LABELS[value])}</span>'

    def _pkg_exceptions(self, conn, doc_hash: str) -> int:
        return conn.execute("SELECT COUNT(*) FROM package_exception WHERE doc_hash=?", (doc_hash,)).fetchone()[0]

    def page_packages(self, conn, query) -> str:
        found = find_offers(conn, self.config)
        rows = []
        for offer in found.offers:
            kinds = defaultdict(int)
            for item in offer.items:
                kinds[item.kind or "unknown"] += 1
            summary = ", ".join(f"{count} {kind}" for kind, count in sorted(kinds.items(), key=lambda p: -p[1])[:4])
            quotes = "<br>".join(e(t) for t in self._pkg_credit_texts(conn, offer.doc_hash))
            rows.append(
                f'<tr><td class="mono"><a href="/package?h={offer.doc_hash}">{e(offer.name)}</a></td>'
                f'<td class="mono">{quotes}</td><td>{self._pkg_chip(offer.value)}</td>'
                f'<td class="num">{len(offer.items)}</td><td class="muted">{e(summary)}</td>'
                f'<td class="num">{self._pkg_exceptions(conn, offer.doc_hash) or ""}</td></tr>'
            )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Document</th><th>It says</th><th>Suggests</th>'
            f'<th>Contents</th><th>Kinds</th><th>Removed</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            if rows else
            '<p class="muted">No credit document with a marking yet. Mark who wrote the package in a file such as '
            'FILE_ID.DIZ, a NFO or a README, or accept an AI suggestion for one. Then it lists the files around it.</p>'
        )
        return self.layout("Packages", f'<h1>Packages</h1>{table}{self._pkg_conflicts(found.conflicts)}')

    def _pkg_conflicts(self, conflicts) -> str:
        if not conflicts:
            return ""
        rows = "".join(
            f'<tr><td class="mono"><a href="/blob?h={c.hash}">{e(c.name)}</a></td><td>'
            + "<br>".join(f'<a href="/blob?h={doc}" class="mono">{e(name)}</a> suggests {e(LABELS[value])}' for doc, name, value in c.entries)
            + "</td></tr>"
            for c in conflicts[:SHOWN_CONFLICTS]
        )
        return (
            f'<h2>Conflicts ({len(conflicts)})</h2><p class="muted">Credit documents that reach these contents disagree, '
            f'or one names you and others. None of these contents is offered until the documents agree, or you decide '
            f'the content yourself.</p>'
            f'<div class="tablewrap"><table>{rows}</table></div>'
        )

    def _pkg_flash(self, query) -> str:
        try:
            decided, skipped = int(query.get("decided", "")), int(query.get("skipped", "0"))
        except ValueError:
            return ""
        more = f", {skipped} skipped (not in the list)" if skipped else ""
        return f'<div class="flash">{decided} decided{more}.</div>'

    def page_package(self, conn, query) -> str:
        doc = self._hash(query)
        offer = next((o for o in find_offers(conn, self.config).offers if o.doc_hash == doc), None)
        flash = self._pkg_flash(query) if "decided" in query else ""
        if offer is None:
            return self.layout(
                "Package",
                f'<p><a href="/packages">All packages</a></p>{flash}<p class="muted">Nothing left to confirm for this document.</p>',
            )
        by_kind = defaultdict(list)
        for item in offer.items[:SHOWN_ITEMS]:
            by_kind[item.kind or "unknown"].append(item)
        sections = []
        for kind, items in sorted(by_kind.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            rows = "".join(
                f'<tr><td><input type="checkbox" name="h" value="{item.hash}" checked></td>'
                f'<td class="mono"><a href="/blob?h={item.hash}">{e(item.name)}</a></td>'
                f'<td class="mono muted">{e(self._pkg_where(conn, item.hash))}</td></tr>'
                for item in items
            )
            sections.append(
                f'<h2>{e(kind)} ({len(items)})</h2><div class="tablewrap"><table>{rows}</table></div>'
            )
        cut = (
            f'<p class="muted">Showing {SHOWN_ITEMS} of {len(offer.items)}. Confirm these, then reload for the rest.</p>'
            if len(offer.items) > SHOWN_ITEMS else ""
        )
        removed = self._pkg_exceptions(conn, doc)
        restore = (
            f'<form class="inline" method="post" action="/package-restore"><input type="hidden" name="doc" value="{doc}">'
            f'<button>Restore {removed} removed</button></form>' if removed else ""
        )
        credit = "<br>".join(e(t) for t in self._pkg_credit_texts(conn, doc))
        return self.layout("Package", (
            f'<p><a href="/packages">All packages</a> · <a href="/blob?h={doc}">The document</a></p>'
            f'<h1>{e(offer.name)} {self._pkg_chip(offer.value)}</h1>{flash}'
            f'<p class="mono">{credit}</p>'
            f'<p class="muted">{len(offer.items)} contents lie in the same archive or folder. Confirming decides each checked '
            f'content as {e(LABELS[offer.value])}, with a note that names this document. A package can mix its own files '
            f'with someone else\'s, so look at the list first.</p>'
            f'<form method="post" action="/package-confirm"><input type="hidden" name="doc" value="{doc}">{"".join(sections)}{cut}'
            f'<p><button class="own big" formaction="/package-confirm">Confirm checked</button> '
            f'<button formaction="/package-reject">Remove checked</button></p></form><p>{restore}</p>'
        ))

    def _pkg_where(self, conn, digest: str) -> str:
        row = conn.execute("SELECT MIN(logical_path) AS path FROM location WHERE hash=?", (digest,)).fetchone()
        return row["path"] or ""

    # ---- Actions ----

    def action_package_confirm(self, conn, form) -> str:
        doc, hashes = self._hash(form, "doc"), hashes_of(form)
        try:
            decided, skipped = confirm_offer(conn, self.config, doc, hashes)
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return f"/package?{urlencode({'h': doc, 'decided': decided, 'skipped': skipped})}"

    def action_package_reject(self, conn, form) -> str:
        doc = self._hash(form, "doc")
        reject_contents(conn, doc, hashes_of(form))
        return f"/package?h={doc}"

    def action_package_restore(self, conn, form) -> str:
        doc = self._hash(form, "doc")
        clear_exceptions(conn, doc)
        return f"/package?h={doc}"
