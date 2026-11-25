"""Review pages that list files: the search over all places, and the damaged files.

A mixin for the review server. Everything shown is escaped.
"""

from html import escape as e
from urllib.parse import urlencode

from .review_parts import split_pane, when_links
from .timeline import YearFilter, year_bar, year_fields


class BrowsePages:
    """Needs `layout` from the server class."""

    def page_browse(self, conn, query) -> str:
        needle = query.get("q", "").strip()
        kind = query.get("kind", "")
        marked = bool(query.get("marked"))
        chosen = YearFilter.parse(query)
        if chosen.when == "several":
            chosen = YearFilter(chosen.first, chosen.last)

        def url(changes: dict) -> str:
            params = {"q": needle, "kind": kind, "marked": "1" if marked else "", **chosen.params(), **changes}
            return "/browse?" + urlencode({key: value for key, value in params.items() if value})

        base, base_params = ["1=1"], []
        if needle:
            base.append("l.logical_path LIKE ? ESCAPE '\\'")
            base_params.append("%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if kind:
            base.append("b.kind=?")
            base_params.append(kind)
        if marked:
            base.append("EXISTS (SELECT 1 FROM annotation a WHERE a.hash=b.hash)")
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
            f'<label class="muted"><input type="checkbox" name="marked" value="1"{" checked" if marked else ""}> Marked by you only</label> '
            f'<button>Search</button> {when_links(url, chosen, {"undated": undated_count})}</form>'
            + year_bar(lambda year: url({"from": year, "to": year, "when": ""}), per_year, chosen)
        )
        if not needle and not kind and not marked and not chosen.active:
            return self.layout("Files", form + '<p class="muted">Enter a search term, choose a kind, tick "Marked by you only" or pick a year.</p>')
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
        return self.layout("Files", form + limit + split_pane(table))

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
        return self.layout("Damaged", intro + split_pane(table))
