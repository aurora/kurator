"""Review pages for related lineages (ADR-0032): the open proposals with their evidence, the owner's word on
them, and a card on the lineage page.

A mixin for the review server. The domain logic is in `relations` and `relationchoices`, and everything shown is
escaped.
"""

from html import escape as e
from urllib.parse import urlencode

from .differences import between, sentence
from .relationchoices import choices, choose, clear, open_candidates
from .relations import KINDS
from .review_parts import family_url, split_pane
from .webbase import BadRequest, safe_back, valid_hash

SHOWN = 50
NOTE = (
    '<p class="muted">Your choices are stored. They do not yet change histories or exports: that follows in a '
    'later version.</p>'
)


class RelationPages:
    """Needs `layout`, `workspace` and `_hash` from the server class, and `explain_block` from `ExplainPages`.
    Helper names carry the prefix `_rel_`, because the mixins share one namespace."""

    def _rel_families(self, conn) -> dict:
        """family -> what the pages show of it."""
        return {r["id"]: r for r in conn.execute(
            """SELECT f.id, f.name, f.lineage, f.language, COUNT(*) AS versions,
                      MIN(CASE WHEN m.date_ok THEN m.best_date END) AS first,
                      MAX(CASE WHEN m.date_ok THEN m.best_date END) AS last,
                      (SELECT n.hash FROM family_member n WHERE n.family_id=f.id ORDER BY n.seq DESC LIMIT 1) AS rep,
                      MAX(b.authorship IN ('own','group','likely_own','mixed')) AS own
               FROM family f JOIN family_member m ON m.family_id=f.id JOIN blob b ON b.hash=m.hash GROUP BY f.id"""
        )}

    def _rel_name(self, family) -> str:
        lineage = f' <span class="muted">lineage {family["lineage"]}</span>' if family["lineage"] > 1 else ""
        return f'<a href="{family_url(family["rep"])}">{e(family["name"])}</a>{lineage}'

    def _rel_span(self, family) -> str:
        first, last = (family["first"] or "")[:10], (family["last"] or "")[:10]
        dates = "no date" if not first else first if first == last else f"{first} to {last}"
        count = family["versions"]
        return f'{count} version{"s" if count > 1 else ""}, {dates}'

    def _rel_buttons(self, a: str, b: str, first_name: str, second_name: str, back: str) -> str:
        def button(label: str, kind: str, parent: str = "", css: str = "") -> str:
            extra = f'<input type="hidden" name="parent" value="{parent}">' if parent else ""
            return (
                f'<form class="inline" method="post" action="/relate"><input type="hidden" name="a" value="{a}">'
                f'<input type="hidden" name="b" value="{b}"><input type="hidden" name="back" value="{e(back)}">{extra}'
                f'<button name="kind" value="{kind}">{e(label)}</button></form> '
            )

        return (
            button("Same history", "same")
            + button(f"{second_name} branched from {first_name}", "branch", a)
            + button(f"{first_name} branched from {second_name}", "branch", b)
            + button("Unrelated", "unrelated")
        )

    def _rel_pane(self, a: str, b: str) -> str:
        """The attribute that makes a card show the difference of two contents in the preview pane."""
        return f'data-preview-url="/diff-preview?a={a}&amp;b={b}"'

    def _rel_difference(self, conn, a: str, b: str, first, second, back: str, query: dict) -> str:
        """What differs between the two contents, in words, and what the AI says or can be asked about it
        (ADR-0033). A pair that differs only in its name has nothing to ask."""
        names = (first["name"], second["name"])
        found = between(conn, self.workspace, a, b, first["language"], names)
        why = "" if found.kind == "name" else self.explain_block(conn, a, b, names, back, query)
        return f'<p>{e(sentence(found, *names))}</p>{why}'

    def _rel_candidate(self, conn, candidate, families, back: str, query: dict) -> str:
        first, second = families[candidate.first_family], families[candidate.second_family]
        used = f"used by {candidate.users_first} and {candidate.users_second} programs"
        folder = ", in a common folder" if candidate.same_folder else ""
        return (
            f'<div class="card" {self._rel_pane(candidate.first, candidate.second)}>'
            f'<p><strong>{self._rel_name(first)}</strong> <span class="muted">({self._rel_span(first)})</span> '
            f'and <strong>{self._rel_name(second)}</strong> <span class="muted">({self._rel_span(second)})</span></p>'
            f'<p>Suggested: <span class="chip">{e(KINDS[candidate.kind])}</span> {candidate.similarity:.0%} similar, '
            f'{candidate.containment:.0%} of the smaller file shared, {candidate.shared} lines; {used}{folder}. '
            f'<a href="/diff?a={candidate.first}&amp;b={candidate.second}">Compare the most alike versions</a></p>'
            f'{self._rel_difference(conn, candidate.first, candidate.second, first, second, back, query)}'
            f'<p>{self._rel_buttons(candidate.first, candidate.second, first["name"], second["name"], back)}</p></div>'
        )

    def _rel_take_back(self, choice, back: str) -> str:
        return (
            f'<form class="inline" method="post" action="/relate-clear"><input type="hidden" name="a" value="{choice.first}">'
            f'<input type="hidden" name="b" value="{choice.second}"><input type="hidden" name="back" value="{e(back)}">'
            f'<button>Take back</button></form>'
        )

    def _rel_fork(self, conn, choice, back: str) -> str:
        """The version of the parent that a branch starts from, to change it."""
        versions = conn.execute(
            "SELECT hash, seq, best_date, date_ok FROM family_member WHERE family_id=? ORDER BY seq", (choice.first_family,)
        )
        options = "".join(
            f'<option value="{v["hash"]}"{" selected" if v["hash"] == choice.first else ""}>version {v["seq"]}'
            f'{", " + e(v["best_date"][:10]) if v["date_ok"] and v["best_date"] else ""}</option>'
            for v in versions
        )
        return (
            f'<form class="inline" method="post" action="/relate"><input type="hidden" name="a" value="{choice.first}">'
            f'<input type="hidden" name="b" value="{choice.second}"><input type="hidden" name="parent" value="{choice.first}">'
            f'<input type="hidden" name="back" value="{e(back)}">from <select name="fork">{options}</select> '
            f'<button name="kind" value="branch">Set</button></form> '
        )

    def _rel_choice(self, conn, choice, families, back: str, here: int | None = None) -> str:
        first, second = families[choice.first_family], families[choice.second_family]
        if choice.kind == "branch":
            if here == choice.first_family:
                text = f"{self._rel_name(second)} <strong>branched off</strong> this lineage"
            elif here == choice.second_family:
                text = f"This lineage <strong>branched from</strong> {self._rel_name(first)}"
            else:
                text = f"{self._rel_name(second)} <strong>branched from</strong> {self._rel_name(first)}"
            return f'<li>{text}, {self._rel_fork(conn, choice, back)}{self._rel_take_back(choice, back)}</li>'
        word = "same history" if choice.kind == "same" else "unrelated"
        if here is None:
            text = f"{self._rel_name(first)} and {self._rel_name(second)}: <strong>{word}</strong>"
        else:
            text = f"{self._rel_name(second if here == choice.first_family else first)}: <strong>{word}</strong>"
        return f'<li>{text} {self._rel_take_back(choice, back)}</li>'

    def _relation_card(self, conn, family, digest: str, query: dict) -> str:
        """What is said and proposed about this lineage, and a search for others."""
        here, back = family["id"], family_url(digest)
        decided = [c for c in choices(conn) if here in (c.first_family, c.second_family)]
        proposed = [c for c in open_candidates(conn) if here in (c.first_family, c.second_family)]
        families = self._rel_families(conn) if decided or proposed else {}
        listing = "".join(self._rel_choice(conn, c, families, back, here) for c in decided)
        more = f'<p class="muted">{len(proposed) - SHOWN} more proposals not shown.</p>' if len(proposed) > SHOWN else ""
        search = (
            f'<form class="filters" method="get" action="/relations"><input type="hidden" name="with" value="{digest}">'
            f'<input type="search" name="name" placeholder="Other lineage"> <button>Relate another</button></form>'
        )
        return (
            f'<h2>Related lineages</h2>{NOTE if decided or proposed else ""}'
            f'{f"<div class=card><ul class=notes>{listing}</ul></div>" if listing else ""}'
            f'{"".join(self._rel_candidate(conn, c, families, back, query) for c in proposed[:SHOWN])}{more}'
            f'{search}'
        )

    def _rel_search(self, conn, query) -> str:
        digest = valid_hash(query, "with")
        families = self._rel_families(conn)
        mine = conn.execute("SELECT family_id FROM family_member WHERE hash=?", (digest,)).fetchone()
        if mine is None:
            raise BadRequest("This content does not belong to a lineage.")
        here = families[mine["family_id"]]
        wanted = query.get("name", "").strip()
        found = [
            f for f in families.values()
            if f["name"].upper() == wanted.upper() and f["id"] != here["id"] and f["language"] == here["language"]
        ]
        again = "/relations?" + urlencode({"with": digest, "name": wanted})  # asking the AI stays on this search
        cards = "".join(
            f'<div class="card" {self._rel_pane(here["rep"], f["rep"])}><p><strong>{self._rel_name(f)}</strong> <span class="muted">({self._rel_span(f)})</span> '
            f'<a href="/diff?a={here["rep"]}&amp;b={f["rep"]}">Compare the newest versions</a></p>'
            f'{self._rel_difference(conn, here["rep"], f["rep"], here, f, again, query)}'
            f'<p>{self._rel_buttons(here["rep"], f["rep"], here["name"], f["name"], family_url(digest))}</p></div>'
            for f in sorted(found, key=lambda f: f["lineage"])
        ) or f'<p class="muted">No lineage is called {e(wanted)} in the same language.</p>'
        return self.layout("Related", f'<p><a href="{family_url(digest)}">Back to {e(here["name"])}</a></p>'
                                      f'<h1>Relate {e(here["name"])}</h1>{NOTE}{split_pane(cards)}')

    def page_relations(self, conn, query) -> str:
        if "with" in query:
            return self._rel_search(conn, query)
        families = self._rel_families(conn)
        show = query.get("show", "")
        if show == "decided":
            made = choices(conn)
            listing = "".join(self._rel_choice(conn, c, families, "/relations?show=decided") for c in made)
            body = f'<div class="card"><ul class="notes">{listing}</ul></div>' if made else '<p class="muted">Nothing decided.</p>'
            return self.layout("Related", f'<p><a href="/relations">Open proposals</a></p><h1>Decided relations</h1>{NOTE}{body}')
        kind = query.get("kind", "") if query.get("kind", "") in KINDS else ""
        proposed = open_candidates(conn)
        own = [c for c in proposed if families[c.first_family]["own"] or families[c.second_family]["own"]]
        everything = query.get("all") == "1"
        pool = proposed if everything else own
        counts = {k: sum(1 for c in pool if c.kind == k) for k in KINDS}
        shown = [c for c in pool if not kind or c.kind == kind]
        page = max(int(query.get("page", "1")) if query.get("page", "1").isdigit() else 1, 1)

        def url(**changes) -> str:
            params = {"kind": kind, "all": "1" if everything else "", **changes}
            chosen = urlencode({k: v for k, v in params.items() if v})
            return f"/relations?{chosen}" if chosen else "/relations"

        tabs = [("", "All kinds", len(pool))] + [(k, label.capitalize(), counts[k]) for k, label in KINDS.items()]
        links = "".join(
            f'<a class="{"on" if key == kind else ""}" href="{e(url(kind=key, page=""))}">{e(label)} <span class="muted">{n}</span></a>'
            for key, label, n in tabs
        )
        scope = (
            f'<a href="{e(url(all="", page=""))}">Only own code</a>' if everything
            else f'<a href="{e(url(all="1", page=""))}">Also third-party and unknown code ({len(proposed) - len(own)} more)</a>'
        )
        back = url(page=str(page) if page > 1 else "")  # as the list was opened: it finds its place by it
        cards = "".join(self._rel_candidate(conn, c, families, back, query) for c in shown[(page - 1) * SHOWN:page * SHOWN])
        pager = []
        if page > 1:
            pager.append(f'<a href="{e(url(page=str(page - 1)))}">Previous</a>')
        if page * SHOWN < len(shown):
            pager.append(f'<a href="{e(url(page=str(page + 1)))}">Next</a>')
        empty = '<p class="muted">No open proposals. <code>kurator classify</code> computes them.</p>'
        return self.layout("Related", (
            f'<h1>Related lineages</h1><p class="muted">{len(shown)} open proposals about lineages of different names '
            f'that share much code, the most alike first. <a href="/relations?show=decided">Decided: {len(choices(conn))}</a> '
            f'· {scope}</p>{NOTE}<div class="tabs">{links}</div>{split_pane((cards or empty) + "<p>" + " · ".join(pager) + "</p>")}'
        ))

    def action_relate(self, conn, form) -> str:
        a, b = valid_hash(form, "a"), valid_hash(form, "b")
        parent = valid_hash(form, "parent") if form.get("parent") else None
        fork = valid_hash(form, "fork") if form.get("fork") else None
        try:
            choose(conn, self.workspace, a, b, form.get("kind", ""), parent=parent, fork=fork)
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return safe_back(form.get("back", "/relations"))

    def action_relate_clear(self, conn, form) -> str:
        try:
            clear(conn, valid_hash(form, "a"), valid_hash(form, "b"))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return safe_back(form.get("back", "/relations"))
