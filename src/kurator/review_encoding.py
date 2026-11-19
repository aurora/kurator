"""Review pages for the text encoding of a content (ADR-0022): the card beside a text, the check before a
change, and the change itself.

A mixin for the review server. The domain logic is in `reencode` and `textcodec`; everything shown is escaped.
Helper names start with `_enc_` because mixins share one namespace.
"""

from html import escape as e

from .annotations import detached_of, remove_detached
from .preview import decode_text
from .reencode import choose_encoding, clear_choice, current, preview_change
from .textcodec import build_rules, check_encoding, other_encodings
from .webbase import BadRequest, safe_back, with_done

COMMON = ("cp437", "cp850", "cp1252", "latin-1", "utf-8")
SAMPLE_CHARS = 700
BASIS_WORDS = {"choice": "your choice", "default": "the default"}


class EncodingPages:
    """Needs `layout`, `workspace`, `config`, `read_blob` and `_hash` from the server class."""

    def _enc_known(self, conn) -> list[str]:
        used = [r["encoding"] for r in conn.execute("SELECT DISTINCT encoding FROM blob WHERE encoding IS NOT NULL ORDER BY encoding")]
        return list(dict.fromkeys([*used, *COMMON]))

    def enc_card(self, conn, digest: str, back: str) -> str:
        encoding, basis = current(conn, digest)
        words = BASIS_WORDS.get(basis, basis)
        others = other_encodings(conn, digest, build_rules(self.config.encoding_rules), encoding) if basis != "choice" else []
        conflict = (
            f'<p class="muted">Rules give {e(", ".join(others))} for other places of this file. The first place decides.</p>'
            if others else ""
        )
        options = "".join(f'<option value="{e(name)}">' for name in self._enc_known(conn))
        reset = (
            f'<form class="inline" method="post" action="/encoding-reset"><input type="hidden" name="h" value="{digest}">'
            f'<input type="hidden" name="back" value="{e(back)}"><button title="Go back to what the rules and the default say">Use the rules</button></form>'
            if basis == "choice" else ""
        )
        return (
            '<div class="enc-card card">'
            f'<p><strong>Read as {e(encoding)}</strong> <span class="muted">by {e(words)}</span></p>{conflict}'
            '<form class="inline" method="get" action="/encoding">'
            f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="back" value="{e(back)}">'
            f'<input name="encoding" list="enc-list" size="12" placeholder="encoding" required>'
            f'<datalist id="enc-list">{options}</datalist> <button>Check another encoding</button></form> {reset}</div>'
        )

    def enc_detached(self, conn, digest: str, back: str) -> str:
        rows = detached_of(conn, digest)
        if not rows:
            return ""
        items = "".join(
            f'<li><span class="chip">{e(r["meaning"])}</span> <span class="mono">{e(r["text"])}</span> '
            f'<span class="muted">read as {e(r["encoding"])}</span>'
            f'<form class="inline" method="post" action="/unannotate-detached"><input type="hidden" name="h" value="{digest}">'
            f'<input type="hidden" name="id" value="{r["id"]}"><input type="hidden" name="back" value="{e(back)}">'
            '<button title="Forget this marking">Remove</button></form></li>'
            for r in rows
        )
        return (
            '<div class="card"><p><strong>Markings that were not found again</strong></p>'
            '<p class="muted">They were made under another encoding and are not used. Mark the evidence again, or remove them.</p>'
            f'<ul class="notes">{items}</ul></div>'
        )

    def page_encoding(self, conn, query) -> str:
        digest = self._hash(query)
        try:
            candidate = check_encoding(query.get("encoding", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        back = safe_back(query.get("back") or f"/blob?h={digest}")
        data = self.read_blob(digest)
        now, basis = current(conn, digest)
        moved, detached = preview_change(conn, self.workspace, digest, candidate)
        before = decode_text(data, now)[:SAMPLE_CHARS]
        after = decode_text(data, candidate)[:SAMPLE_CHARS]
        notes = ""
        if moved or detached:
            notes = f'<p>{moved} marking(s) would be found again, {detached} would be detached.</p>'
        same = '<p class="muted">This is the encoding already in use.</p>' if candidate == now else ""
        fields = (
            f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="encoding" value="{e(candidate)}">'
            f'<input type="hidden" name="back" value="{e(back)}">'
        )
        return self.layout("Encoding", (
            f"<h1>Read as {e(candidate)}?</h1>{same}"
            f'<div class="card"><p class="muted">Now: {e(now)} ({e(BASIS_WORDS.get(basis, basis))}). Only the reading changes, never the file.</p>'
            f'<div class="cols"><div><p><strong>{e(now)}</strong></p><pre class="file">{e(before)}</pre></div>'
            f'<div><p><strong>{e(candidate)}</strong></p><pre class="file">{e(after)}</pre></div></div>{notes}'
            f'<p><form class="inline" method="post" action="/encoding-set">{fields}'
            '<button data-key="y">Read it as this<kbd>y</kbd></button></form> '
            f'<a data-key="c" href="{e(back)}">Cancel<kbd>c</kbd></a></p></div>'
        ))

    def action_encoding_set(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            choose_encoding(conn, self.workspace, self.config, digest, form.get("encoding", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return with_done(form.get("back") or f"/blob?h={digest}", digest)

    def action_encoding_reset(self, conn, form) -> str:
        digest = self._hash(form)
        clear_choice(conn, self.workspace, self.config, digest)
        return with_done(form.get("back") or f"/blob?h={digest}", digest)

    def action_unannotate_detached(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            remove_detached(conn, digest, int(form.get("id", "")))
        except ValueError as error:
            raise BadRequest("Invalid marking.") from error
        return with_done(form.get("back") or f"/blob?h={digest}", digest)
