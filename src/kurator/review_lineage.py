"""Review pages for lineages: the queue of lineages to review and the page of one lineage with its versions.

A mixin for the review server. Helper names start with `_lineage_` where they are not shared.
"""

import json
from collections import Counter
from html import escape as e
from urllib.parse import urlencode

from .annotations import annotations_of
from .decisions import AUTHORSHIP_VALUES
from .review_parts import (
    DECISION_KEYS, STATES, TODO_STATES, chip, decide_form, decision_button, family_state_cell, family_url, split_pane,
    version_date,
    when_links,
)
from .review_queries import family_of, family_rows, members_of
from .timeline import YearFilter, period_text, year_bar, year_fields
from .webbase import HASH, LABELS, BadRequest

PAGE_SIZE = 100
MARKED_SHOWN = 40


class LineagePages:
    """Needs `layout`, `usage` and `_hash` from the server class, and `_project_card` from `ProjectPages`
    and `_relation_card` from `RelationPages`."""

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
            '<p class="muted"><a href="/unproven">Decisions without evidence</a> · <a href="/browse?marked=1">Files with a marking</a></p>'
        )
        body.append(self._flash(conn, query))
        body.append(f'<div class="tabs">{links}</div>')
        body.append(
            f'<form class="filters" method="get" action="/"><input type="hidden" name="tab" value="{e(tab)}">'
            f'<input type="search" name="q" placeholder="Name contains…" value="{e(query.get("q", ""))}">'
            f'{year_fields(sorted(per_year), chosen)}'
            f'<button>Filter</button> <span class="muted">{total} matches</span> {when_links(url, chosen, when_counts)}</form>'
        )
        body.append(year_bar(lambda year: url({"from": year, "to": year, "when": "", "page": ""}), per_year, chosen))
        lines = []
        for row in visible:
            buttons = "".join(
                decide_form(row["rep"], v, back, current=row["verdict"] == v) + " " for v in AUTHORSHIP_VALUES
            )
            lineage = f' <span class="muted">lineage {row["lineage"]}</span>' if row["lineage"] > 1 else ""
            lines.append(
                f'<tr data-preview="{row["rep"]}"><td><a href="{family_url(row["rep"])}">{e(row["name"])}</a>{lineage}</td>'
                f'<td class="wide-only">{e(row["language"] or "–")}</td><td>{family_state_cell(row)}</td>'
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
        body.append(split_pane(table + pager))
        return self.layout("Review", "".join(body))

    def _flash(self, conn, query) -> str:
        digest = query.get("done", "")
        if not HASH.fullmatch(digest):
            return ""
        family = family_of(conn, digest)
        if family is None:
            return ""
        return (
            f'<div class="flash">{e(family["name"])} classified. '
            f'<a href="{family_url(digest)}">View or change</a></div>'
        )

    def page_family(self, conn, query) -> str:
        digest = self._hash(query)
        family = family_of(conn, digest)
        if family is None:
            raise BadRequest("This content does not belong to a lineage.")
        members = members_of(conn, family["id"])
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
            f'<h1>{e(title)}</h1><p>{family_state_cell(this)} <span class="muted">'
            f'{e(family["language"] or "–")}, {len(members)} versions, '
            f'{period_text(this["first_year"], this["last_year"], this["estimated"] > 0)}, used by {this["users"]} source files</span></p>'
        )
        decided = {m["decision"] for m in members}
        note = next((m["note"] for m in members if m["note"]), "")
        buttons = "".join(
            decision_button(
                v, this["verdict"] == v, f' name="value" value="{v}" data-key="{DECISION_KEYS[v]}"', True,
                f"<kbd>{DECISION_KEYS[v]}</kbd>",
            )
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
        body.append(self._project_card(conn, family, rep))
        body.append(split_pane(
            self._versions_table(members, family_url(rep))
            + f'<div class="grid2">{self._evidence(conn, members)}{self._dependencies(conn, family, members)}</div>'
            + self._other_lineages(conn, family, rep)
            + self._relation_card(conn, family, rep, query)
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
            date_cell = version_date(member)
            fixed = (member["fixed_date"] or "")[:10]
            date_form = (
                f'<form class="inline" method="post" action="/date"><input type="hidden" name="h" value="{digest}">'
                f'<input type="hidden" name="back" value="{e(back)}"><input type="date" name="date" value="{fixed}">'
                f' <button>Set</button></form>'
            )
            verdict = chip(member["decision"]) + " ✓" if member["decision"] else chip(member["proposal"])
            override = "".join(
                decide_form(digest, v, back, scope="version", current=member["decision"] == v) + " "
                for v in AUTHORSHIP_VALUES
            )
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
        return f'<div><h2>Evidence in the source</h2><div class="card">{content}</div>{self._marked_evidence(conn, members)}</div>'

    def _marked_evidence(self, conn, members) -> str:
        """What the owner marked in the versions of this lineage. The same marking in several versions is one line."""
        groups: dict[tuple[str, str], list[tuple[int, str]]] = {}
        for member in members:
            for note in annotations_of(conn, member["hash"]):
                groups.setdefault((note["meaning"], note["text"]), []).append((member["seq"], member["hash"]))
        if not groups:
            return '<h2>Marked by you</h2><div class="card"><p class="muted">Nothing marked in these versions.</p></div>'
        listing = "".join(
            f'<li><span class="chip">{e(meaning)}</span> <span class="mono">{e(text)}</span> '
            + ", ".join(f'<a href="/blob?h={digest}">{seq}</a>' for seq, digest in places) + "</li>"
            for (meaning, text), places in list(groups.items())[:MARKED_SHOWN]
        )
        more = f'<p class="muted">{len(groups) - MARKED_SHOWN} more not shown.</p>' if len(groups) > MARKED_SHOWN else ""
        return (
            '<h2>Marked by you</h2><div class="card"><ul class="marks">' + listing + '</ul>'
            f'<p class="muted">The numbers are the versions that hold the marking.</p>{more}</div>'
        )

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
