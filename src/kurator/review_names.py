"""Review pages for the encoding of the names inside an archive (ADR-0023): the card, the check before a change,
and the change itself.

A mixin for the review server. The domain logic is in `names` and `namecodec`; everything shown is escaped.
Helper names start with `_names_` because mixins share one namespace.
"""

from html import escape as e

from .names import archive_encoding, choose_names, clear_names_choice, preview_names
from .namecodec import check_names_encoding
from .webbase import BadRequest, safe_back, with_done

COMMON = ("auto", "cp437", "cp850", "cp1252", "latin-1", "utf-8")
SAMPLE_NAMES = 12
BASIS_WORDS = {"choice": "your choice", "default": "the default"}


class NamePages:
    """Needs `layout`, `config` and `_hash` from the server class."""

    def _names_known(self, conn) -> list[str]:
        used = [r["encoding"] for r in conn.execute("SELECT DISTINCT encoding FROM names_choice ORDER BY encoding")]
        return list(dict.fromkeys([*COMMON, *used]))

    def names_card(self, conn, digest: str, back: str) -> str:
        """The card on the page of an archive that holds names stored as bytes. Empty for any other content."""
        count = conn.execute(
            "SELECT COUNT(*) FROM archive_member WHERE container=? AND raw IS NOT NULL", (digest,)
        ).fetchone()[0]
        if not count:
            return ""
        encoding, basis = archive_encoding(conn, self.config, digest)
        words = BASIS_WORDS.get(basis, basis)
        options = "".join(f'<option value="{e(name)}">' for name in self._names_known(conn))
        reset = (
            f'<form class="inline" method="post" action="/names-reset"><input type="hidden" name="h" value="{digest}">'
            f'<input type="hidden" name="back" value="{e(back)}"><button title="Go back to what the rules and the default say">Use the rules</button></form>'
            if basis == "choice" else ""
        )
        return (
            '<div class="enc-card card">'
            f'<p><strong>Names read as {e(encoding)}</strong> <span class="muted">by {e(words)} · {count} name(s) stored as bytes</span></p>'
            '<form class="inline" method="get" action="/names">'
            f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="back" value="{e(back)}">'
            '<input name="encoding" list="names-list" size="12" placeholder="encoding" required>'
            f'<datalist id="names-list">{options}</datalist> <button>Check another encoding</button></form> {reset}</div>'
        )

    def page_names(self, conn, query) -> str:
        digest = self._hash(query)
        try:
            candidate = check_names_encoding(query.get("encoding", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        back = safe_back(query.get("back") or f"/blob?h={digest}")
        now, basis = archive_encoding(conn, self.config, digest)
        changes = preview_names(conn, self.config, digest, candidate, SAMPLE_NAMES)
        same = '<p class="muted">This is the encoding already in use.</p>' if candidate == now else ""
        rows = "".join(
            f'<tr><td class="mono">{e(before)}</td><td class="mono">{e(after)}</td></tr>' for before, after in changes
        ) or '<tr><td colspan="2" class="muted">No name would change.</td></tr>'
        fields = (
            f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="encoding" value="{e(candidate)}">'
            f'<input type="hidden" name="back" value="{e(back)}">'
        )
        return self.layout("Names", (
            f"<h1>Read names as {e(candidate)}?</h1>{same}"
            f'<div class="card"><p class="muted">Now: {e(now)} ({e(BASIS_WORDS.get(basis, basis))}). Only the reading changes, '
            'never the archive. Decisions and markings stay with their contents. Rules typed against paths are listed after the change '
            'if they no longer match. Sensitive patterns still see the paths under the default reading.</p>'
            f'<table><thead><tr><th>{e(now)}</th><th>{e(candidate)}</th></tr></thead><tbody>{rows}</tbody></table>'
            f'<p><form class="inline" method="post" action="/names-set">{fields}'
            '<button data-key="y">Read names as this<kbd>y</kbd></button></form> '
            f'<a data-key="c" href="{e(back)}">Cancel<kbd>c</kbd></a></p></div>'
        ))

    def action_names_set(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            choose_names(conn, self.workspace, self.config, digest, form.get("encoding", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return with_done(form.get("back") or f"/blob?h={digest}", digest)

    def action_names_reset(self, conn, form) -> str:
        digest = self._hash(form)
        clear_names_choice(conn, self.workspace, self.config, digest)
        return with_done(form.get("back") or f"/blob?h={digest}", digest)
