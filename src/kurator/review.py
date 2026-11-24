"""Local review UI: confirm authorship, order versions and view files.

It runs on 127.0.0.1 only and shows content from old archives, which is treated as untrusted:
everything is escaped, and scripts come from this package only.
"""

import difflib
import json
import sqlite3
import threading
import traceback
from collections import Counter
from html import escape as e
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from .annotations import MEANINGS, add_annotation, annotations_of, remove_annotation
from .classify import apply_annotation_authorship, rebuild_family_group
from .config import Config
from .db import connect
from .decisions import AUTHORSHIP_VALUES, clear_decision, contradicted, decide, has_evidence, set_version_date
from .preview import (
    ansi_mode, decode_text, hex_dump, image_type, is_previewable_image, is_pcx, looks_like_text, pcx_to_png,
    render_ansi, render_textmode,
)
from .aisuggest import suggestion_for
from .review_ai import AiPages
from .review_encoding import EncodingPages
from .review_names import NamePages
from .review_packages import PackagePages
from .review_tidy import TidyPages
from .review_rules import RulePages
from .scan import blob_path
from .textcodec import encoding_of
from .webbase import HASH as _HASH, LABELS, BadRequest, safe_back as _safe_back, with_done as _with_done
from .timeline import YearFilter, period_text, year_bar, year_fields, year_of

HOST = "127.0.0.1"
PAGE_SIZE = 100
DIFF_MAX_LINES = 8000
STATIC = Path(__file__).parent / "static"
STATIC_TYPES = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}

STATES = {
    "conflict": "Conflict", "likely": "Probably own", "group": "Group", "unknown": "Unknown",
    "own": "Own per notice", "third": "Third-party per notice", "decided": "Decided",
}
TODO_STATES = ("conflict", "likely", "group", "unknown")
DECISION_KEYS = {"own": "o", "group": "s", "third_party": "t"}


def family_rows(conn: sqlite3.Connection, usage: Counter) -> list[dict]:
    rows = conn.execute(
        """SELECT f.id, f.name, f.lineage, f.language, COUNT(*) AS versions,
                  (SELECT n.hash FROM family_member n WHERE n.family_id=f.id ORDER BY n.seq DESC LIMIT 1) AS rep,
                  MIN(CASE WHEN m.date_ok THEN m.best_date END) AS first_date,
                  MAX(CASE WHEN m.date_ok THEN m.best_date END) AS last_date,
                  SUM(m.date_ok=0) AS undated,
                  SUM(m.date_source IN ('notice','marked')) AS estimated,
                  SUM(d.hash IS NOT NULL) AS decided,
                  SUM(d.hash IS NULL AND b.proposal IS 'own') AS own,
                  SUM(d.hash IS NULL AND b.proposal IS 'likely_own') AS likely,
                  SUM(d.hash IS NULL AND b.proposal IS 'group') AS grp,
                  SUM(d.hash IS NULL AND b.proposal IS 'third_party') AS third,
                  GROUP_CONCAT(DISTINCT d.authorship) AS decisions
           FROM family f JOIN family_member m ON m.family_id=f.id JOIN blob b ON b.hash=m.hash
           LEFT JOIN decision d ON d.hash=m.hash
           GROUP BY f.id"""
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["state"] = _family_state(item)
        item["first_year"] = year_of(item["first_date"])
        item["last_year"] = year_of(item["last_date"])
        item["users"] = usage.get(item["name"], 0)
        # USES names only the unit, so its uses count for the largest lineage alone.
        users = item["users"] if item["lineage"] == 1 else 0
        item["importance"] = users * 3 + item["versions"] * 2
        result.append(item)
    result.sort(key=lambda r: (r["state"] != "conflict", -r["importance"], r["name"], r["lineage"]))
    return result


def _family_state(row: dict) -> str:
    if row["decided"] == row["versions"]:
        return "decided"
    mine = row["own"] + row["likely"] + row["grp"]
    if row["third"] and mine:
        return "conflict"
    if row["own"]:
        return "own"
    if row["likely"]:
        return "likely"
    if row["grp"]:
        return "group"
    if row["third"]:
        return "third"
    return "unknown"


def unit_usage(conn: sqlite3.Connection) -> Counter:
    usage = Counter()
    for row in conn.execute("SELECT uses FROM pascal_module"):
        usage.update(json.loads(row["uses"]))
    return usage


def _family_of(conn: sqlite3.Connection, digest: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT f.* FROM family f JOIN family_member m ON m.family_id=f.id WHERE m.hash=?", (digest,)
    ).fetchone()


def _members(conn: sqlite3.Connection, family_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT m.hash, m.seq, m.best_date, m.date_ok, m.date_source, b.size, b.proposal, b.authorship,
                  d.authorship AS decision, d.note, v.date AS fixed_date, COALESCE((SELECT a.text FROM annotation a WHERE a.hash=m.hash AND a.meaning='year' ORDER BY a.start LIMIT 1),
                           t.evidence) AS date_evidence,
                  (SELECT COUNT(*) FROM location l WHERE l.hash=m.hash) AS locations
           FROM family_member m JOIN blob b ON b.hash=m.hash
           LEFT JOIN decision d ON d.hash=m.hash LEFT JOIN version_date v ON v.hash=m.hash
           LEFT JOIN text_year t ON t.hash=m.hash
           WHERE m.family_id=? ORDER BY m.seq""",
        (family_id,),
    ).fetchall()


def chip(value: str | None) -> str:
    return f'<span class="chip {value or "unknown"}">{e(LABELS.get(value, str(value)))}</span>'


def state_chip(state: str) -> str:
    return f'<span class="chip {state}">{e(STATES[state])}</span>'


def date_text(value: str | None) -> str:
    return value[:10] if value else "–"


def _version_date(member: sqlite3.Row) -> str:
    if not member["date_ok"]:
        return f'<span class="muted">unclear: {date_text(member["best_date"])}</span>'
    if member["date_source"] == "notice":
        title = f' title="{e(member["date_evidence"] or "")}"'
        return f'<span class="muted"{title}>~{member["best_date"][:4]} from notice</span>'
    if member["date_source"] == "marked":
        title = f' title="{e(member["date_evidence"] or "")}"'
        return f'<span class="muted"{title}>~{member["best_date"][:4]} marked by you</span>'
    return date_text(member["best_date"])


def _when_links(url, chosen: YearFilter, counts: dict[str, int]) -> str:
    """Shortcuts for the two questions a year range cannot express."""
    parts = []
    for when, label in (("undated", "No date"), ("several", "Several years")):
        if when not in counts:
            continue
        state = ' class="on"' if chosen.when == when else ""
        target = url({"when": "" if chosen.when == when else when, "from": "", "to": ""})
        parts.append(f'<a{state} href="{e(target)}">{label} <span class="muted">{counts[when]}</span></a>')
    if chosen.active:
        parts.append(f'<a href="{e(url({"when": "", "from": "", "to": ""}))}">Clear dates</a>')
    return f'<span class="when">{" ".join(parts)}</span>'


def _split(listing: str) -> str:
    """Puts a list next to the preview pane. Without script or room, the list stays usable alone."""
    return (
        f'<div class="split"><div class="split-list">{listing}</div>'
        '<aside class="pane" id="preview-pane" aria-live="polite">'
        '<p class="muted">Select a row to preview it. Keys: j and k move through the list.</p></aside></div>'
    )


def family_url(digest: str) -> str:
    return f"/family?h={digest}"


def _decide_form(digest: str, value: str, back: str, scope="family", big=False, keyed=False) -> str:
    key = f' data-key="{DECISION_KEYS[value]}"' if keyed else ""
    hint = f"<kbd>{DECISION_KEYS[value]}</kbd>" if keyed else ""
    size = " big" if big else ""
    return (
        f'<form class="inline" method="post" action="/decide">'
        f'<input type="hidden" name="h" value="{digest}"><input type="hidden" name="scope" value="{scope}">'
        f'<input type="hidden" name="value" value="{value}"><input type="hidden" name="back" value="{e(back)}">'
        f'<button class="{value}{size}"{key}>{e(LABELS[value])}{hint}</button></form>'
    )


class App(RulePages, AiPages, PackagePages, TidyPages, EncodingPages, NamePages):
    def __init__(self, workspace: Path, config: Config):
        self.workspace = workspace
        self.config = config
        self.sensitive = config.sensitive_regexes()
        self.write_lock = threading.Lock()
        conn = connect(workspace)
        try:
            self.usage = unit_usage(conn)
        finally:
            conn.close()

    def is_sensitive(self, path: str) -> bool:
        return any(regex.search(path) for regex in self.sensitive)

    def read_blob(self, digest: str) -> bytes:
        return blob_path(self.workspace, digest).read_bytes()

    # ---- Pages ----

    def page_queue(self, conn, query) -> str:
        tab = query.get("tab", "todo")
        needle = query.get("q", "").strip().upper()
        chosen = YearFilter.parse(query)

        def url(changes: dict) -> str:
            params = {"tab": tab, "q": query.get("q", ""), **chosen.params(), **changes}
            return "/?" + urlencode({key: value for key, value in params.items() if value})

        rows = family_rows(conn, self.usage)
        done = sum(1 for r in rows if r["state"] == "decided")
        named = [r for r in rows if needle in r["name"]] if needle else rows
        dated = [r for r in named if chosen.matches(r["first_year"], r["last_year"], r["undated"])]
        counts = Counter(r["state"] for r in dated)
        todo = sum(counts[s] for s in TODO_STATES)
        tabs = [("todo", "To review", todo)] + [(s, STATES[s], counts[s]) for s in STATES] + [("all", "All", len(dated))]
        links = "".join(
            f'<a class="{"on" if key == tab else ""}" href="{e(url({"tab": key, "page": ""}))}">{e(label)} '
            f'<span class="muted">{count}</span></a>'
            for key, label, count in tabs
        )

        def in_tab(row):
            return tab == "all" or (row["state"] in TODO_STATES if tab == "todo" else row["state"] == tab)

        shown = [r for r in dated if in_tab(r)]
        # The bar shows the current tab and name search, and stays complete while a year is chosen.
        per_year = Counter()
        for row in named:
            if in_tab(row) and row["first_year"]:
                per_year.update(range(row["first_year"], row["last_year"] + 1))
        when_counts = {
            "undated": sum(1 for r in named if in_tab(r) and r["undated"]),
            "several": sum(1 for r in named if in_tab(r) and r["first_year"] and r["first_year"] != r["last_year"]),
        }
        page = max(int(query.get("page", "1")) if query.get("page", "1").isdigit() else 1, 1)
        total = len(shown)
        visible = shown[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
        back = url({"page": page})
        body = ['<h1>Source lineage review</h1>']
        body.append(
            f'<p class="muted">{done} of {len(rows)} lineages fully decided. '
            f'Sorted by importance: conflicts first, then by usage and number of versions.</p>'
            f'<progress class="progress" value="{done}" max="{max(len(rows), 1)}"></progress>'
        )
        body.append(self._flash(conn, query))
        body.append(f'<div class="tabs">{links}</div>')
        body.append(
            f'<form class="filters" method="get" action="/"><input type="hidden" name="tab" value="{e(tab)}">'
            f'<input type="search" name="q" placeholder="Name contains…" value="{e(query.get("q", ""))}">'
            f'{year_fields(sorted(per_year), chosen)}'
            f'<button>Filter</button> <span class="muted">{total} matches</span> {_when_links(url, chosen, when_counts)}</form>'
        )
        body.append(year_bar(lambda year: url({"from": year, "to": year, "when": "", "page": ""}), per_year, chosen))
        lines = []
        for row in visible:
            buttons = "".join(_decide_form(row["rep"], v, back) + " " for v in AUTHORSHIP_VALUES)
            lineage = f' <span class="muted">lineage {row["lineage"]}</span>' if row["lineage"] > 1 else ""
            lines.append(
                f'<tr data-preview="{row["rep"]}"><td><a href="{family_url(row["rep"])}">{e(row["name"])}</a>{lineage}</td>'
                f'<td class="wide-only">{e(row["language"] or "–")}</td><td>{state_chip(row["state"])}</td>'
                f'<td class="num">{row["versions"]}</td><td class="num">{row["users"] or "–"}</td>'
                f'<td class="mono nowrap">{period_text(row["first_year"], row["last_year"], row["estimated"] > 0)}</td>'
                f'<td class="acts">{buttons}</td></tr>'
            )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Name</th><th class="wide-only">Language</th><th>State</th>'
            '<th class="num">Versions</th><th class="num">Uses</th><th>Period</th><th>Classify whole lineage</th>'
            f'</tr></thead><tbody>{"".join(lines) or "<tr><td colspan=7 class=muted>Nothing here.</td></tr>"}</tbody></table></div>'
        )
        pages = []
        if page > 1:
            pages.append(f'<a href="{e(url({"page": page - 1}))}">Previous</a>')
        if page * PAGE_SIZE < total:
            pages.append(f'<a href="{e(url({"page": page + 1}))}">Next</a>')
        pager = f'<p>{" · ".join(pages)}</p>' if pages else ""
        body.append(_split(table + pager))
        return self.layout("Review", "".join(body))

    def _flash(self, conn, query) -> str:
        digest = query.get("done", "")
        if not _HASH.fullmatch(digest):
            return ""
        family = _family_of(conn, digest)
        if family is None:
            return ""
        return (
            f'<div class="flash">{e(family["name"])} classified. '
            f'<a href="{family_url(digest)}">View or change</a></div>'
        )

    def page_family(self, conn, query) -> str:
        digest = self._hash(query)
        family = _family_of(conn, digest)
        if family is None:
            raise BadRequest("This content does not belong to a lineage.")
        members = _members(conn, family["id"])
        rep = members[-1]["hash"]
        rows = family_rows(conn, self.usage)
        this = next(r for r in rows if r["id"] == family["id"])
        queue = [r for r in rows if r["state"] in TODO_STATES and r["id"] != family["id"]]
        position = rows.index(this)
        later = [r for r in rows[position + 1:] if r["state"] in TODO_STATES]
        next_family = later[0] if later else queue[0] if queue else None
        next_url = family_url(next_family["rep"]) if next_family else "/"
        next_link = (
            f'<a data-key="n" href="{next_url}">Next open lineage ({e(next_family["name"])})<kbd>n</kbd></a>'
            if next_family else '<a href="/">Back to overview</a>'
        )
        title = family["name"] + (f' · lineage {family["lineage"]}' if family["lineage"] > 1 else "")
        body = [self._flash(conn, query)]
        body.append(
            f'<h1>{e(title)}</h1><p>{state_chip(this["state"])} <span class="muted">'
            f'{e(family["language"] or "–")}, {len(members)} versions, '
            f'{period_text(this["first_year"], this["last_year"], this["estimated"] > 0)}, used by {this["users"]} source files</span></p>'
        )
        decided = {m["decision"] for m in members}
        note = next((m["note"] for m in members if m["note"]), "")
        buttons = "".join(
            f'<button class="{v} big" name="value" value="{v}" data-key="{DECISION_KEYS[v]}">{e(LABELS[v])}<kbd>{DECISION_KEYS[v]}</kbd></button>'
            for v in AUTHORSHIP_VALUES
        )
        undo = (
            '<button name="value" value="clear">Undo decision</button>'
            if decided - {None} else ""
        )
        body.append(
            f'<div class="card"><form class="decide" method="post" action="/decide">'
            f'<input type="hidden" name="h" value="{rep}"><input type="hidden" name="scope" value="family">'
            f'<input type="hidden" name="back" value="{e(next_url)}">{buttons}'
            f'<input type="text" name="note" placeholder="Note, e.g. co-author" value="{e(note or "")}">{undo}'
            f'<span>{next_link}</span></form></div>'
        )
        body.append(_split(
            self._versions_table(members, family_url(rep))
            + f'<div class="grid2">{self._evidence(conn, members)}{self._dependencies(conn, family, members)}</div>'
            + self._other_lineages(conn, family, rep)
        ))
        return self.layout(title, "".join(body))

    def _versions_table(self, members, back) -> str:
        lines = []
        for index, member in enumerate(members):
            digest = member["hash"]
            previous = members[index - 1]["hash"] if index else None
            delta = ""
            if previous:
                change = member["size"] - members[index - 1]["size"]
                delta = f' <span class="muted">({change:+d})</span>'
                diff = f'<a href="/diff?a={previous}&amp;b={digest}">Compare</a> · '
            else:
                diff = ""
            date_cell = _version_date(member)
            fixed = (member["fixed_date"] or "")[:10]
            date_form = (
                f'<form class="inline" method="post" action="/date"><input type="hidden" name="h" value="{digest}">'
                f'<input type="hidden" name="back" value="{e(back)}"><input type="date" name="date" value="{fixed}">'
                f' <button>Set</button></form>'
            )
            verdict = chip(member["decision"]) + " ✓" if member["decision"] else chip(member["proposal"])
            override = "".join(_decide_form(digest, v, back, scope="version") + " " for v in AUTHORSHIP_VALUES)
            clear = (
                f'<form class="inline" method="post" action="/decide"><input type="hidden" name="h" value="{digest}">'
                f'<input type="hidden" name="scope" value="version"><input type="hidden" name="value" value="clear">'
                f'<input type="hidden" name="back" value="{e(back)}"><button>Undo</button></form>'
                if member["decision"] else ""
            )
            split = ""
            if len(members) > 1:
                split = (
                    f'<form class="inline" method="post" action="/split"><input type="hidden" name="h" value="{digest}">'
                    f'<button title="This version does not belong to this lineage">Split off</button></form>'
                )
            newest = " data-default" if index == len(members) - 1 else ""
            lines.append(
                f'<tr data-preview="{digest}"{newest}><td class="num">{member["seq"]}</td><td class="mono">{date_cell}</td>'
                f'<td class="num">{member["size"]}{delta}</td><td>{verdict}</td><td class="num">{member["locations"]}</td>'
                f'<td class="acts">{diff}<a href="/blob?h={digest}">View</a>'
                f'<details class="edit"><summary>Edit this version</summary><div class="stack">'
                f'<div>{override}{clear}</div><div>Date: {date_form}</div><div>{split}</div></div></details></td></tr>'
            )
        return (
            '<h2>Versions, oldest first</h2><div class="tablewrap"><table><thead><tr><th class="num">#</th><th>Date</th>'
            '<th class="num">Bytes</th><th>Classification</th><th class="num">Locations</th><th>Actions</th></tr></thead>'
            f'<tbody>{"".join(lines)}</tbody></table></div>'
        )

    def _evidence(self, conn, members) -> str:
        counts = Counter()
        marks = "SELECT DISTINCT text, owner FROM mark WHERE hash=?"
        for member in members:
            for row in conn.execute(marks, (member["hash"],)):
                counts[(row["owner"], row["text"])] += 1
        order = {"other": 0, "group": 1, "own": 2}
        items = sorted(counts.items(), key=lambda kv: (order[kv[0][0]], -kv[1]))[:40]
        listing = "".join(
            f'<li class="{owner}">{e(text)} <span class="muted">({count}×)</span></li>' for (owner, text), count in items
        )
        content = f'<ul class="marks">{listing}</ul>' if listing else '<p class="muted">No authorship notices found.</p>'
        return f'<div><h2>Evidence in the source</h2><div class="card">{content}</div></div>'

    def _dependencies(self, conn, family, members) -> str:
        latest = conn.execute("SELECT uses FROM pascal_module WHERE hash=?", (members[-1]["hash"],)).fetchone()
        uses = json.loads(latest["uses"]) if latest else []
        known = {}
        for unit in uses:
            row = conn.execute(
                """SELECT m.hash FROM family f JOIN family_member m ON m.family_id=f.id
                   WHERE f.name=? ORDER BY f.lineage, m.seq DESC LIMIT 1""",
                (unit,),
            ).fetchone()
            known[unit] = row["hash"] if row else None
        links = ", ".join(
            f'<a href="{family_url(h)}">{e(u)}</a>' if h else f'<span class="muted">{e(u)}</span>' for u, h in known.items()
        ) or '<span class="muted">none</span>'
        pattern = f'%"{family["name"]}"%'
        users = conn.execute(
            """SELECT COALESCE(p.decl_name, '?') AS name, MIN(p.hash) AS hash, COUNT(*) AS n FROM pascal_module p
               WHERE p.uses LIKE ? GROUP BY p.decl_name ORDER BY n DESC LIMIT 30""",
            (pattern,),
        ).fetchall()
        used_by = ", ".join(
            f'<a href="/blob?h={u["hash"]}">{e(u["name"])}</a>' for u in users
        ) or '<span class="muted">nothing</span>'
        return (
            f'<div><h2>Dependencies</h2><div class="card"><p><strong>Uses:</strong> {links}</p>'
            f'<p><strong>Used by:</strong> {used_by}</p></div></div>'
        )

    def _other_lineages(self, conn, family, rep) -> str:
        others = conn.execute(
            """SELECT f.lineage, COUNT(*) AS n, MAX(m.seq), m.hash FROM family f JOIN family_member m ON m.family_id=f.id
               WHERE f.name=? AND f.language IS ? AND f.id<>? GROUP BY f.id ORDER BY f.lineage""",
            (family["name"], family["language"], family["id"]),
        ).fetchall()
        if not others:
            return ""
        lines = "".join(
            f'<tr><td><a href="{family_url(o["hash"])}">Lineage {o["lineage"]}</a></td><td class="num">{o["n"]}</td>'
            f'<td class="acts"><a href="/diff?a={o["hash"]}&amp;b={rep}">Compare</a> '
            f'<form class="inline" method="post" action="/merge"><input type="hidden" name="a" value="{rep}">'
            f'<input type="hidden" name="b" value="{o["hash"]}"><button>Merge</button></form></td></tr>'
            for o in others
        )
        return (
            '<h2>Same name, different lineage</h2><div class="tablewrap"><table><thead><tr><th>Lineage</th>'
            f'<th class="num">Versions</th><th>Actions</th></tr></thead><tbody>{lines}</tbody></table></div>'
        )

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
        family = _family_of(conn, digest)
        crumbs = f'<a href="{family_url(digest)}">Lineage {e(family["name"])}</a> · ' if family else ""
        message = f'<div class="flash">{e(query["aimsg"][:300])}</div>' if "aimsg" in query else ""
        return self.layout(name, f'<p>{crumbs}<span class="mono muted">{digest[:16]}</span></p>{message}{heading}{details}')

    def page_preview(self, conn, query) -> str:
        """HTML fragment for the preview pane. All archive content in it is escaped."""
        digest = self._hash(query)
        _, heading, details = self._file_view(conn, digest, open_paths_up_to=3)
        return f'<p class="pane-open"><a href="/blob?h={digest}">Open full page</a></p>{heading}{details}'

    def _preview(self, conn, digest: str, names: list[str], data: bytes, kind: str | None) -> str:
        if is_previewable_image(data):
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
            + f'</div><pre class="file" data-hash="{digest}">{_highlight(text, marked)}</pre>'
        )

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
        back = _safe_back(query.get("back", "/"))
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

    def page_diff(self, conn, query) -> str:
        first, second = self._hash(query, "a"), self._hash(query, "b")
        family = _family_of(conn, second)
        a_lines = decode_text(self.read_blob(first), encoding_of(conn, first)).split("\n")
        b_lines = decode_text(self.read_blob(second), encoding_of(conn, second)).split("\n")
        back = f'<p><a href="{family_url(second)}">Back to lineage</a></p>' if family else ""
        head = f'{back}<h1>Comparison{(" of " + e(family["name"])) if family else ""}</h1>'
        if len(a_lines) + len(b_lines) > DIFF_MAX_LINES:
            return self.layout("Comparison", head + '<p class="muted">These files are too large to compare.</p>')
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
        return self.layout("Comparison", head + summary + content)

    def page_browse(self, conn, query) -> str:
        needle = query.get("q", "").strip()
        kind = query.get("kind", "")
        chosen = YearFilter.parse(query)
        if chosen.when == "several":
            chosen = YearFilter(chosen.first, chosen.last)

        def url(changes: dict) -> str:
            params = {"q": needle, "kind": kind, **chosen.params(), **changes}
            return "/browse?" + urlencode({key: value for key, value in params.items() if value})

        base, base_params = ["1=1"], []
        if needle:
            base.append("l.logical_path LIKE ? ESCAPE '\\'")
            base_params.append("%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if kind:
            base.append("b.kind=?")
            base_params.append(kind)
        scope = " AND ".join(base)
        per_year = {
            int(r["y"]): r["n"]
            for r in conn.execute(
                f"""SELECT substr(l.mtime,1,4) AS y, COUNT(DISTINCT l.hash) AS n FROM location l JOIN blob b ON b.hash=l.hash
                    WHERE {scope} AND l.date_ok=1 GROUP BY y""",
                base_params,
            )
        }
        undated_count = conn.execute(
            f"""SELECT COUNT(*) FROM (SELECT l.hash FROM location l JOIN blob b ON b.hash=l.hash WHERE {scope}
                GROUP BY l.hash HAVING SUM(l.date_ok)=0)""",
            base_params,
        ).fetchone()[0]
        kinds = [r["kind"] for r in conn.execute("SELECT DISTINCT kind FROM blob WHERE kind IS NOT NULL ORDER BY kind")]
        options = "".join(
            f'<option value="{e(k)}"{" selected" if k == kind else ""}>{e(k)}</option>' for k in kinds
        )
        form = (
            f'<h1>Browse files</h1><form class="filters" method="get" action="/browse">'
            f'<input type="search" name="q" placeholder="Name or path contains…" value="{e(needle)}">'
            f'<select name="kind"><option value="">All kinds</option>{options}</select>{year_fields(sorted(per_year), chosen)}'
            f'<button>Search</button> {_when_links(url, chosen, {"undated": undated_count})}</form>'
            + year_bar(lambda year: url({"from": year, "to": year, "when": ""}), per_year, chosen)
        )
        if not needle and not kind and not chosen.active:
            return self.layout("Files", form + '<p class="muted">Enter a search term, choose a kind or pick a year.</p>')
        conditions, params = list(base), list(base_params)
        if chosen.first is not None:
            conditions.append("l.date_ok=1 AND substr(l.mtime,1,4)>=?")
            params.append(str(chosen.first))
        if chosen.last is not None:
            conditions.append("l.date_ok=1 AND substr(l.mtime,1,4)<=?")
            params.append(str(chosen.last))
        having = "HAVING SUM(l.date_ok)=0" if chosen.when == "undated" else ""
        rows = conn.execute(
            f"""SELECT b.hash, b.size, b.kind, MIN(l.logical_path) AS path, COUNT(*) AS n, MIN(l.mtime) AS mtime
                FROM location l JOIN blob b ON b.hash=l.hash WHERE {' AND '.join(conditions)}
                GROUP BY b.hash {having} ORDER BY path LIMIT 300""",
            params,
        ).fetchall()
        lines = "".join(
            f'<tr data-preview="{r["hash"]}"><td class="mono"><a href="/blob?h={r["hash"]}">{e(r["path"])}</a></td><td>{e(r["kind"] or "–")}</td>'
            f'<td class="num">{r["size"]}</td><td class="num">{r["n"]}</td></tr>'
            for r in rows
        )
        limit = '<p class="muted">Showing the first 300 matches only.</p>' if len(rows) == 300 else ""
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Location</th><th>Kind</th><th class="num">Bytes</th>'
            f'<th class="num">Locations</th></tr></thead><tbody>{lines or "<tr><td colspan=4 class=muted>No matches.</td></tr>"}</tbody></table></div>'
        )
        return self.layout("Files", form + limit + _split(table))

    def page_damaged(self, conn, query) -> str:
        rows = conn.execute(
            """SELECT d.*, (SELECT MIN(l.logical_path) FROM location l WHERE l.hash=d.container) AS archive,
                      m.hash AS member FROM damaged_member d
               LEFT JOIN archive_member m ON m.container=d.container AND m.path=d.path ORDER BY archive, d.path"""
        ).fetchall()
        lines = "".join(
            f'<tr{chr(32) + "data-preview=" + chr(34) + r["member"] + chr(34) if r["member"] else ""}><td class="mono">{e(r["archive"] or "–")}</td><td class="mono">'
            + (f'<a href="/blob?h={r["member"]}">{e(r["path"])}</a>' if r["member"] else e(r["path"]))
            + f'</td><td>{e(r["damage"])}</td><td class="num">{r["expected_size"] if r["expected_size"] is not None else "–"}</td>'
            f'<td class="num">{r["recovered_size"]}</td></tr>'
            for r in rows
        )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Archive</th><th>File</th><th>Damage</th><th class="num">Expected</th>'
            f'<th class="num">Present</th></tr></thead><tbody>{lines or "<tr><td colspan=5 class=muted>None.</td></tr>"}</tbody></table></div>'
        )
        intro = '<h1>Damaged files</h1><p class="muted">These do not count as versions. The bytes shown exist but are not necessarily correct.</p>'
        return self.layout("Damaged", intro + _split(table))

    def layout(self, title: str, body: str) -> str:
        return (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{e(title)} · Kurator</title><link rel="stylesheet" href="/static/app.css">'
            '<script src="/static/app.js" defer></script></head><body>'
            '<header class="top"><strong>Kurator</strong><nav><a href="/">Review</a>'
            '<a href="/browse">Files</a><a href="/rules">Rules</a><a href="/ai">AI</a><a href="/packages">Packages</a><a href="/tidy">Tidy</a><a href="/damaged">Damaged</a></nav></header>'
            f'<main>{body}</main></body></html>'
        )

    # ---- Actions ----

    def _decision_targets(self, conn, values: dict) -> list[str]:
        digest = self._hash(values)
        if values.get("scope") != "family":
            return [digest]
        family = _family_of(conn, digest)
        if family is None:
            raise BadRequest("This content does not belong to a lineage.")
        return [m["hash"] for m in _members(conn, family["id"])]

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
        return _with_done(back, digest)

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
        families = [_family_of(conn, first), _family_of(conn, second)]
        if None in families or (families[0]["name"], families[0]["language"]) != (families[1]["name"], families[1]["language"]):
            raise BadRequest("Only lineages with the same name can be merged.")
        label = f"merge-{first[:16]}"
        for family in families:
            for member in _members(conn, family["id"]):
                conn.execute("INSERT OR REPLACE INTO lineage_pin VALUES (?,?)", (member["hash"], label))
        rebuild_family_group(conn, self.workspace, first)
        return family_url(first)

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
        return _with_done(form.get("back", "/"), digest)

    def action_unannotate(self, conn, form) -> str:
        digest = self._hash(form)
        try:
            found = conn.execute("SELECT meaning FROM annotation WHERE id=? AND hash=?", (int(form.get("id", "")), digest)).fetchone()
            remove_annotation(conn, digest, int(form.get("id", "")))
        except ValueError as error:
            raise BadRequest("Invalid marking.") from error
        if found:
            self._apply_annotations(conn, [digest], found["meaning"])
        return _with_done(form.get("back", "/"), digest)

    @staticmethod
    def _hash(values: dict, key: str = "h") -> str:
        digest = values.get(key, "")
        if not _HASH.fullmatch(digest):
            raise BadRequest("Invalid hash.")
        return digest


def _highlight(text: str, notes: list) -> str:
    """Escaped text with a <mark> around every marked range. Overlapping ranges share their segments."""
    if not notes:
        return e(text)
    cuts = sorted({0, len(text), *(n["start"] for n in notes), *(n["end"] for n in notes)})
    parts = []
    for start, end in zip(cuts, cuts[1:]):
        meanings = [n["meaning"] for n in notes if n["start"] <= start and end <= n["end"]]
        if meanings:
            classes = " ".join(f"note-{m}" for m in dict.fromkeys(meanings))
            parts.append(f'<mark class="note {classes}" title="{e(", ".join(dict.fromkeys(meanings)))}">{e(text[start:end])}</mark>')
        else:
            parts.append(e(text[start:end]))
    return "".join(parts)


def make_handler(app: App, port_holder: list[int]):
    pages = {
        "/": app.page_queue, "/family": app.page_family, "/blob": app.page_blob, "/preview": app.page_preview, "/diff": app.page_diff,
        "/browse": app.page_browse, "/damaged": app.page_damaged,
        "/decide-check": app.page_decide_check, "/encoding": app.page_encoding, "/names": app.page_names, "/ai": app.page_ai, "/packages": app.page_packages, "/tidy": app.page_tidy, "/tidy-publishers": app.page_tidy_publishers, "/tidy-libraries": app.page_tidy_libraries, "/tidy-library": app.page_tidy_library, "/tidy-packages": app.page_tidy_packages, "/tidy-package": app.page_tidy_package, "/tidy-rule": app.page_tidy_rule, "/package": app.page_package, "/rules": app.page_rules, "/rule": app.page_rule, "/rule-new": app.page_rule_new,
    }
    actions = {
        "/tidy-pkg-rename": app.action_tidy_pkg_rename, "/tidy-pkg-name-reset": app.action_tidy_pkg_name_reset, "/tidy-pkg-publisher": app.action_tidy_pkg_publisher, "/tidy-pkg-publisher-reset": app.action_tidy_pkg_publisher_reset, "/tidy-lib-rename": app.action_tidy_lib_rename, "/tidy-lib-name-reset": app.action_tidy_lib_name_reset, "/tidy-pub-add": app.action_tidy_pub_add, "/tidy-pub-remove": app.action_tidy_pub_remove, "/tidy-lib-confirm": app.action_tidy_lib_confirm, "/tidy-lib-reject": app.action_tidy_lib_reject, "/tidy-lib-restore": app.action_tidy_lib_restore, "/tidy-lib-undo": app.action_tidy_lib_undo, "/tidy-pkg-confirm": app.action_tidy_pkg_confirm, "/tidy-pkg-reject": app.action_tidy_pkg_reject, "/tidy-pkg-restore": app.action_tidy_pkg_restore, "/tidy-pkg-undo": app.action_tidy_pkg_undo, "/tidy-confirm": app.action_tidy_confirm, "/tidy-reject": app.action_tidy_reject, "/tidy-restore": app.action_tidy_restore, "/tidy-undo": app.action_tidy_undo, "/package-confirm": app.action_package_confirm, "/package-reject": app.action_package_reject, "/package-restore": app.action_package_restore, "/ai-ask": app.action_ai_ask, "/ai-accept": app.action_ai_accept, "/ai-dismiss": app.action_ai_dismiss, "/decide": app.action_decide, "/date": app.action_date, "/split": app.action_split, "/merge": app.action_merge,
        "/annotate": app.action_annotate, "/unannotate": app.action_unannotate,
        "/names-set": app.action_names_set, "/names-reset": app.action_names_reset, "/encoding-set": app.action_encoding_set, "/encoding-reset": app.action_encoding_reset, "/unannotate-detached": app.action_unannotate_detached,
        "/rule-create": app.action_rule_create, "/rule-confirm": app.action_rule_confirm, "/rule-reject": app.action_rule_reject,
        "/rule-restore": app.action_rule_restore, "/rule-delete": app.action_rule_delete,
    }

    class Handler(BaseHTTPRequestHandler):
        server_version = "kurator"
        sys_version = ""

        def log_message(self, *_):
            pass

        def _allowed_host(self) -> bool:
            # Protects against DNS rebinding: a foreign website must not get here through its name.
            allowed = {f"127.0.0.1:{port_holder[0]}", f"localhost:{port_holder[0]}"}
            return self.headers.get("Host", "") in allowed

        def _same_origin(self) -> bool:
            # Browsers set Sec-Fetch-Site themselves, so a foreign website cannot forge it.
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if fetch_site is not None:
                return fetch_site == "same-origin"
            return self.headers.get("Origin", "") == f"http://{self.headers.get('Host', '')}"

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            # Not no-referrer: with that, browsers send only "Origin: null" for forms.
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _error(self, status: int, message: str) -> None:
            page = app.layout("Error", f'<h1>{status}</h1><p>{e(message)}</p>').encode()
            self._send(status, page, "text/html; charset=utf-8")

        def do_GET(self):
            if not self._allowed_host():
                return self._send(403, b"Forbidden", "text/plain")
            parts = urlsplit(self.path)
            if parts.path.startswith("/static/"):
                name = parts.path.removeprefix("/static/")
                if name not in STATIC_TYPES:
                    return self._error(404, "Not found.")
                return self._send(200, (STATIC / name).read_bytes(), STATIC_TYPES[name])
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            conn = connect(app.workspace)
            try:
                if parts.path == "/raw":
                    return self._raw(query)
                page = pages.get(parts.path)
                if page is None:
                    return self._error(404, "Not found.")
                self._send(200, page(conn, query).encode("utf-8"), "text/html; charset=utf-8")
            except BadRequest as error:
                self._error(400, str(error))
            except Exception:
                traceback.print_exc()
                self._error(500, "Internal error. See the server console for details.")
            finally:
                conn.close()

        def _raw(self, query) -> None:
            """Serves recognised images only, never files the browser could execute."""
            digest = App._hash(query)
            path = blob_path(app.workspace, digest)
            if not path.exists():
                return self._error(404, "Not found.")
            data = path.read_bytes()
            if is_pcx(data):
                png = pcx_to_png(data)
                if png is None:
                    return self._error(415, "This PCX variant is not supported.")
                return self._send(200, png, "image/png")
            kind = image_type(data)
            if kind is None:
                return self._error(415, "Not a displayable image.")
            self._send(200, data, kind)

        def do_POST(self):
            if not self._allowed_host() or not self._same_origin():
                return self._send(403, b"Forbidden", "text/plain")
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 100_000:
                return self._send(413, b"Too large", "text/plain")
            raw = self.rfile.read(length).decode("utf-8", "replace")
            fields = parse_qs(raw, keep_blank_values=True)
            form = {k: v[0] for k, v in fields.items()}
            form["_all"] = fields  # repeated fields, such as the checked rows of a list
            action = actions.get(urlsplit(self.path).path)
            if action is None:
                return self._error(404, "Not found.")
            with app.write_lock:
                conn = connect(app.workspace)
                try:
                    target = action(conn, form)
                    conn.commit()
                except BadRequest as error:
                    conn.rollback()
                    return self._error(400, str(error))
                except Exception:
                    conn.rollback()
                    traceback.print_exc()
                    return self._error(500, "Internal error. Nothing was saved.")
                finally:
                    conn.close()
            self._send(303, b"", "text/plain", {"Location": quote(target, safe="/?&=%+:")})

    return Handler


def create_server(workspace: Path, config: Config, port: int) -> ThreadingHTTPServer:
    holder = [port]
    server = ThreadingHTTPServer((HOST, port), make_handler(App(workspace, config), holder))
    server.daemon_threads = True
    holder[0] = server.server_address[1]
    return server
