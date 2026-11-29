"""Review pages for one content: the file page, the preview pane, the text with its markings, and the comparison of two.

A mixin for the review server. All content from the archive is escaped.
"""

import difflib
from html import escape as e
from urllib.parse import quote

from .aisuggest import suggestion_for
from .annotations import MEANINGS, add_annotation, annotations_of, remove_annotation
from .preview import (
    ansi_mode, decode_text, hex_dump, is_previewable_image, looks_like_text, render_ansi, render_textmode,
)
from .review_parts import date_text, family_url, highlight
from .review_queries import family_of
from .textcodec import encoding_of
from .webbase import BadRequest, with_done

DIFF_MAX_LINES = 8000


class BlobPages:
    """Needs `layout`, `read_blob`, `is_sensitive`, `_hash` and `_apply_annotations` from the server class, and the cards of the
    other page mixins (`names_card`, `enc_card`, `enc_detached`, `ai_card`, `ai_ask_line`, `ai_marks`)."""

    def _file_view(self, conn, digest: str, open_paths_up_to: int) -> tuple[str, str, str]:
        """Shared parts of the file page and the preview pane: name, heading details and content."""
        blob = conn.execute("SELECT * FROM blob WHERE hash=?", (digest,)).fetchone()
        if blob is None:
            raise BadRequest("Unknown content.")
        locations = conn.execute(
            "SELECT source, logical_path, default_path, mtime, damage FROM location WHERE hash=? ORDER BY logical_path", (digest,)
        ).fetchall()
        names = [l["logical_path"].rsplit("/", 1)[-1] for l in locations] or [digest[:12]]
        name = names[0]
        data = self.read_blob(digest)
        damage = next((l["damage"] for l in locations if l["damage"]), None)
        warn = f'<div class="flash">Damaged file ({e(damage)}): the content is incomplete or partly wrong.</div>' if damage else ""
        sensitive = any(self.is_sensitive(l["logical_path"]) or self.is_sensitive(l["default_path"] or "") for l in locations)
        flag = ' <span class="chip conflict">sensitive</span>' if sensitive else ""
        paths = "".join(
            f'<li>{date_text(l["mtime"])} {e(l["source"])}:{e(l["logical_path"])}</li>' for l in locations[:200]
        )
        more = f'<li class="muted">… and {len(locations) - 200} more</li>' if len(locations) > 200 else ""
        marks = conn.execute("SELECT DISTINCT text, owner FROM mark WHERE hash=? ORDER BY line_no LIMIT 20", (digest,)).fetchall()
        mark_html = ""
        if marks:
            items = "".join(f'<li class="{m["owner"]}">{e(m["text"])}</li>' for m in marks)
            mark_html = f'<h2>Evidence</h2><div class="card"><ul class="marks">{items}</ul></div>'
        heading = (
            f'{warn}<h1>{e(name)}{flag}</h1>'
            f'<p class="muted">{blob["size"]} Bytes · {e(blob["kind"] or "–")} · {e(blob["description"] or "")}</p>'
        )
        details = (
            f'<div class="card"><details{" open" if len(locations) <= open_paths_up_to else ""}><summary>{len(locations)} locations</summary>'
            f'<ul class="paths">{paths}{more}</ul></details></div>{mark_html}{self.names_card(conn, digest, quote(f"/blob?h={digest}", safe="/?="))}<h2>Content</h2>{self._preview(conn, digest, names, data, blob["kind"])}'
        )
        return name, heading, details

    def page_blob(self, conn, query) -> str:
        digest = self._hash(query)
        name, heading, details = self._file_view(conn, digest, open_paths_up_to=6)
        family = family_of(conn, digest)
        crumbs = f'<a href="{family_url(digest)}">Lineage {e(family["name"])}</a> · ' if family else ""
        message = f'<div class="flash">{e(query["aimsg"][:300])}</div>' if "aimsg" in query else ""
        return self.layout(name, f'<p>{crumbs}<span class="mono muted">{digest[:16]}</span></p>{message}{heading}{details}')

    def page_preview(self, conn, query) -> str:
        """HTML fragment for the preview pane. All archive content in it is escaped."""
        digest = self._hash(query)
        _, heading, details = self._file_view(conn, digest, open_paths_up_to=3)
        return f'<p class="pane-open"><a href="/blob?h={digest}">Open full page</a></p>{heading}{details}'

    def _preview(self, conn, digest: str, names: list[str], data: bytes, kind: str | None) -> str:
        if is_previewable_image(data, names):
            return f'<img class="preview" src="/raw?h={digest}" alt="Preview of {e(names[0])}">'
        # Source code can contain escape codes as data, and must stay readable as code.
        # One content can have several names, and any of them can reveal the format.
        modes = [ansi_mode(data, name) for name in dict.fromkeys(names)] if kind != "source" else []
        mode = next(filter(None, modes), None)
        if mode == "ansi":
            return f'<pre class="ansi">{render_ansi(data)}</pre>'
        if mode == "textmode":
            return f'<pre class="ansi">{render_textmode(data)}</pre>'
        if looks_like_text(data):
            cut = '<p class="muted">Truncated to 1 MB.</p>' if len(data) > 1_000_000 else ""
            return f'{cut}{self._text_view(conn, digest, decode_text(data, encoding_of(conn, digest)))}'
        return f'<p class="muted">No preview for this format. Start of the file:</p><pre class="file">{e(hex_dump(data))}</pre>'

    def _text_view(self, conn, digest: str, text: str) -> str:
        """The text with the owner's markings highlighted, and the form to add or remove markings."""
        notes = annotations_of(conn, digest)
        suggestion = suggestion_for(conn, digest)
        marked = [*notes, *(self.ai_marks(suggestion) if suggestion else [])]
        options = "".join(f'<option value="{m}">{m}</option>' for m in MEANINGS)
        back = quote(f"/blob?h={digest}", safe="/?=")
        listed = "".join(
            f'<li><span class="chip">{e(n["meaning"])}</span> <span class="mono">{e(n["text"])}</span>'
            f'<form class="inline" method="post" action="/unannotate">'
            f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="id" value="{n["id"]}">'
            f'<input type="hidden" name="back" value="{back}"><button title="Remove this marking">Remove</button></form>'
            f' <a href="/rule-new?a={n["id"]}" title="Look for the same evidence in other files">Make rule</a></li>'
            for n in notes
        )
        return (
            '<div class="mark-tools">'
            + self.enc_card(conn, digest, back)
            + (self.ai_card(suggestion, back) if suggestion else self.ai_ask_line(conn, digest, text))
            +
            f'<form class="mark-form card" method="post" action="/annotate">'
            f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="start"><input type="hidden" name="end">'
            f'<input type="hidden" name="back" value="{back}">'
            '<p class="muted" data-selected>Select text below to mark evidence, such as a notice or a name. Key <kbd>a</kbd> jumps here.</p>'
            f'<select name="meaning">{options}</select> <button disabled>Mark selection</button></form>'
            + (f'<ul class="notes">{listed}</ul>' if listed else "")
            + self.enc_detached(conn, digest, back)
            + f'</div><pre class="file" data-hash="{digest}">{highlight(text, marked)}</pre>'
        )

    def page_diff(self, conn, query) -> str:
        first, second = self._hash(query, "a"), self._hash(query, "b")
        family = family_of(conn, second)
        back = f'<p><a href="{family_url(second)}">Back to lineage</a></p>' if family else ""
        head = f'{back}<h1>Comparison{(" of " + e(family["name"])) if family else ""}</h1>'
        return self.layout("Comparison", head + self._diff(conn, first, second))

    def page_diff_preview(self, conn, query) -> str:
        """HTML fragment for the preview pane: how two contents differ. All archive content in it is escaped."""
        first, second = self._hash(query, "a"), self._hash(query, "b")
        names = []
        for digest in (first, second):
            family = family_of(conn, digest)
            names.append(e(family["name"]) if family else digest[:12])
        return (
            f'<p class="pane-open"><a href="/diff?a={first}&amp;b={second}">Open full page</a></p>'
            f'<h1>{names[0]} and {names[1]}</h1><p class="muted"><span class="del-mark">− only in {names[0]}</span> '
            f'<span class="add-mark">+ only in {names[1]}</span></p>{self._diff(conn, first, second)}'
        )

    def _diff(self, conn, first: str, second: str) -> str:
        """The changed lines from the first content to the second, with a few lines around them."""
        a_lines = decode_text(self.read_blob(first), encoding_of(conn, first)).split("\n")
        b_lines = decode_text(self.read_blob(second), encoding_of(conn, second)).split("\n")
        if len(a_lines) + len(b_lines) > DIFF_MAX_LINES:
            return '<p class="muted">These files are too large to compare.</p>'
        rows = []
        added = removed = 0
        for line in difflib.unified_diff(a_lines, b_lines, f"{first[:12]}", f"{second[:12]}", lineterm="", n=3):
            if line.startswith(("+++", "---")):
                continue
            kind = "hunk" if line.startswith("@@") else "add" if line[:1] == "+" else "del" if line[:1] == "-" else ""
            added += kind == "add"
            removed += kind == "del"
            rows.append(f'<span class="{kind}">{e(line) or " "}</span>')
        summary = f'<p class="muted">+{added} / −{removed} lines</p>'
        content = f'<pre class="diff">{"".join(rows)}</pre>' if rows else '<p class="muted">No differences in the text.</p>'
        return summary + content

    def action_annotate(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            start, end = int(form.get("start", "")), int(form.get("end", ""))
            meaning = form.get("meaning", "")
            encoding = encoding_of(conn, digest)
            add_annotation(conn, digest, decode_text(self.read_blob(digest), encoding), start, end, meaning, encoding)
        except ValueError as error:
            raise BadRequest(str(error)) from error
        self._apply_annotations(conn, [digest], meaning)
        return with_done(form.get("back", "/"), digest)

    def action_unannotate(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            found = conn.execute("SELECT meaning FROM annotation WHERE id=? AND hash=?", (int(form.get("id", "")), digest)).fetchone()
            remove_annotation(conn, digest, int(form.get("id", "")))
        except ValueError as error:
            raise BadRequest("Invalid marking.") from error
        if found:
            self._apply_annotations(conn, [digest], found["meaning"])
        return with_done(form.get("back", "/"), digest)
