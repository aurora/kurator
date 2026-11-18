"""Review pages for the tidy archive (ADR-0020): the path rules, the list of hits per rule, confirm and remove.

A mixin for the review server. The domain logic is in `tidy`, and everything shown is escaped.
"""

from collections import Counter, defaultdict
from html import escape as e
from urllib.parse import urlencode

from .tidy import (
    clear_exceptions, compile_rules, confirm_hits, exception_count, find_hits, placed_count, reject_hits, undo_rule,
)
from .tidylibraries import (
    clear_library_exceptions, confirm_library, find_libraries, get_library, library_counts, reject_library, undo_library,
)
from .publishers import add_publisher, candidates, effective_publishers, publisher_sources, remove_publisher
from .tidynames import clear_name, names_of, set_name
from .tidypackages import (
    clear_package_exceptions, confirm_package, find_packages, get_package, package_counts, reject_package, undo_package,
)
from .webbase import BadRequest, hashes_of, parse_id

SHOWN_ITEMS = 1000
SHOWN_PACKAGES = 300
SHOWN_CANDIDATES = 100


class TidyPages:
    """Needs `layout` and `config` from the server class. Helper names carry the prefix `_tidy_`, because the
    mixins share one namespace."""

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

    # ---- Actions ----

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

    # ---- Proposals by package ----

    def _tidy_package(self, values: dict, conn):
        source, label = values.get("s", ""), values.get("p", "")
        if not source or not label:
            raise BadRequest("Name the package.")
        return source, label, get_package(conn, self.config, source, label)

    @staticmethod
    def _tidy_pkg_url(source: str, label: str, **extra) -> str:
        return "/tidy-package?" + urlencode({"s": source, "p": label, **extra})

    def page_tidy_packages(self, conn, query) -> str:
        packages = find_packages(conn, self.config)
        proposed = [p for p in packages if p.category]
        rows = []
        for package in proposed[:SHOWN_PACKAGES]:
            kinds = ", ".join(f"{n} {k}" for k, n in Counter(i.kind or "unknown" for i in package.items).most_common(3))
            rows.append(
                f'<tr><td class="mono"><a href="{e(self._tidy_pkg_url(package.source, package.label))}">{e(package.label)}</a>'
                f'<br><span class="muted">{e(package.reason)}</span></td>'
                f'<td class="mono">{e(package.category)}</td><td class="num">{len(package.items)}</td>'
                f'<td class="muted">{e(kinds)}</td></tr>'
            )
        more = f'<p class="muted">Showing {SHOWN_PACKAGES} of {len(proposed)}.</p>' if len(proposed) > SHOWN_PACKAGES else ""
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Package and why</th><th>Proposed folder</th><th>Contents</th>'
            f'<th>Kinds</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>{more}'
            if rows else '<p class="muted">No package has a proposal yet. Settle authorship first (credit documents, AI suggestions, '
                         'your own decisions), and mark who published what, then proposals appear here.</p>'
        )
        waiting = [p for p in packages if not p.category]
        return self.layout("Tidy proposals", (
            f'<p><a href="/tidy">Tidy</a></p><h1>Proposals by package</h1>'
            f'<p class="muted">{len(proposed)} packages have a proposal. {len(waiting)} have none ('
            f'{sum(len(p.items) for p in waiting)} contents): mixed, or the authorship of their code is unknown.</p>{table}'
        ))

    def page_tidy_package(self, conn, query) -> str:
        source, label, package = self._tidy_package(query, conn)
        back = '<p><a href="/tidy-packages">All proposals</a></p>'
        flash = self._tidy_flash(query)
        if package is None:
            return self.layout("Tidy package", f'{back}{flash}<p class="muted">Nothing left to place for this package.</p>')
        by_kind = defaultdict(list)
        for item in package.items[:SHOWN_ITEMS]:
            by_kind[item.kind or "unknown"].append(item)
        sections = []
        for kind, items in sorted(by_kind.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            rows = "".join(
                f'<tr><td><input type="checkbox" name="h" value="{item.hash}" checked></td>'
                f'<td class="mono"><a href="/blob?h={item.hash}">{e(item.rel)}</a></td>'
                f'<td class="muted">{e(item.authorship or "unknown")}</td>'
                f'<td class="mono muted">{e(package.category + "/" + item.rel) if package.category else ""}</td></tr>'
                for item in items
            )
            sections.append(f'<h2>{e(kind)} ({len(items)})</h2><div class="tablewrap"><table>{rows}</table></div>')
        placed, removed = package_counts(conn, source, label)
        hidden = f'<input type="hidden" name="s" value="{e(source)}"><input type="hidden" name="p" value="{e(label)}">'
        if package.category:
            verdict = (f'<p>Proposed folder <strong class="mono">{e(package.category)}</strong>'
                       f'{f", publisher {e(package.publisher)}" if package.publisher else ""}. {e(package.reason)}.</p>')
            listing = (
                f'<form method="post" action="/tidy-pkg-confirm">{hidden}{"".join(sections)}'
                f'<p><button class="own big" formaction="/tidy-pkg-confirm">Confirm checked</button> '
                f'<button formaction="/tidy-pkg-reject">Remove checked</button></p></form>'
            )
        else:
            verdict = '<p class="muted">No proposal: the package is mixed, or the authorship of its code is not known yet.</p>'
            listing = "".join(sections)
        extras = ""
        key = f"{source}:{label}"
        chosen_name = names_of(conn, "package").get(key)
        chosen_publisher = names_of(conn, "publisher").get(key)
        rename = (
            f'<form class="inline" method="post" action="/tidy-pkg-rename">{hidden}'
            f'<label>Folder name <input name="name" value="{e(chosen_name or package.name)}" size="30"></label> <button>Rename</button></form>'
            + (f' <form class="inline" method="post" action="/tidy-pkg-name-reset">{hidden}<button>Use the name from the path</button></form>' if chosen_name else "")
            + '<p class="muted">Renaming changes the folder of the contents that are not placed yet. Take back what is placed and confirm again to move it.</p>'
        )
        if package.key == "third_party":
            rename += (
                f'<form class="inline" method="post" action="/tidy-pkg-publisher">{hidden}'
                f'<label>Publisher <input name="name" value="{e(chosen_publisher or package.publisher or "")}" size="30"></label> '
                f'<button>Set publisher</button></form>'
                + (f' <form class="inline" method="post" action="/tidy-pkg-publisher-reset">{hidden}<button>Use the markings</button></form>' if chosen_publisher else "")
            )
        if removed:
            extras += f'<form class="inline" method="post" action="/tidy-pkg-restore">{hidden}<button>Restore {removed} removed</button></form> '
        if placed:
            extras += f'<form class="inline" method="post" action="/tidy-pkg-undo">{hidden}<button class="third_party">Take back {placed} placed</button></form>'
        return self.layout("Tidy package", (
            f'{back}<h1 class="mono">{e(package.label)}</h1>{verdict}{flash}<div class="card">{rename}</div>{listing}<p>{extras}</p>'
        ))

    def action_tidy_pkg_confirm(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        try:
            placed, skipped = confirm_package(conn, self.config, source, label, hashes_of(form))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return self._tidy_pkg_url(source, label, placed=placed, skipped=skipped)

    def action_tidy_pkg_reject(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        reject_package(conn, source, label, hashes_of(form))
        return self._tidy_pkg_url(source, label)

    def action_tidy_pkg_restore(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        clear_package_exceptions(conn, source, label)
        return self._tidy_pkg_url(source, label)

    def action_tidy_pkg_undo(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        return self._tidy_pkg_url(source, label, took_back=undo_package(conn, source, label))

    # ---- Libraries ----

    def page_tidy_libraries(self, conn, query) -> str:
        libraries = find_libraries(conn, self.config)
        rows = "".join(
            f'<tr><td class="mono"><a href="{e(self._tidy_lib_url(lib.name))}">{e(lib.name)}</a></td>'
            f'<td class="num">{lib.users}</td><td class="num">{len(lib.versions)}</td><td class="mono">{e(lib.category)}</td></tr>'
            for lib in libraries
        )
        table = (
            '<div class="tablewrap"><table><thead><tr><th>Unit</th><th>Used by programs</th><th>Versions</th>'
            f'<th>Proposed folder</th></tr></thead><tbody>{rows}</tbody></table></div>'
            if rows else '<p class="muted">No library yet. A unit becomes one when several programs use it and it has own versions.</p>'
        )
        return self.layout("Tidy libraries", (
            f'<p><a href="/tidy">Tidy</a></p><h1>Libraries</h1><p class="muted">Own units that '
            f'{self.config.library_min_programs} or more programs use. Each version lies in a numbered folder, '
            f'and no project takes them along.</p>{table}'
        ))

    @staticmethod
    def _tidy_lib_url(name: str, **extra) -> str:
        return "/tidy-library?" + urlencode({"n": name, **extra})

    def _tidy_library(self, values: dict, conn):
        name = values.get("n", "")
        if not name:
            raise BadRequest("Name the library.")
        return name, get_library(conn, self.config, name)

    def page_tidy_library(self, conn, query) -> str:
        name, library = self._tidy_library(query, conn)
        back, flash = '<p><a href="/tidy-libraries">All libraries</a></p>', self._tidy_flash(query)
        if library is None:
            return self.layout("Tidy library", f'{back}{flash}<p class="muted">Nothing left to place for this library.</p>')
        rows = "".join(
            f'<tr><td><input type="checkbox" name="h" value="{v.hash}" checked></td><td class="mono">{e(v.label)}</td>'
            f'<td class="mono"><a href="/blob?h={v.hash}">{e(v.path)}</a></td><td class="muted">{e(v.authorship or "unknown")}</td>'
            f'<td class="muted">{e((v.date or "")[:10])}</td><td class="mono muted">{e(library.category + "/" + v.rel)}</td></tr>'
            for v in library.versions[:SHOWN_ITEMS]
        )
        placed, removed = library_counts(conn, library.name)
        hidden = f'<input type="hidden" name="n" value="{e(library.name)}">'
        extras = ""
        chosen = names_of(conn, "library").get(library.name)
        rename = (
            f'<form class="inline" method="post" action="/tidy-lib-rename">{hidden}'
            f'<label>Folder name <input name="name" value="{e(chosen or library.name)}" size="30"></label> <button>Rename</button></form>'
            + (f' <form class="inline" method="post" action="/tidy-lib-name-reset">{hidden}<button>Use the unit name</button></form>' if chosen else "")
        )
        if removed:
            extras += f'<form class="inline" method="post" action="/tidy-lib-restore">{hidden}<button>Restore {removed} removed</button></form> '
        if placed:
            extras += f'<form class="inline" method="post" action="/tidy-lib-undo">{hidden}<button class="third_party">Take back {placed} placed</button></form>'
        return self.layout("Tidy library", (
            f'{back}<h1 class="mono">{e(library.name)}</h1>'
            f'<p>Used by {library.users} programs. Proposed folder <strong class="mono">{e(library.category)}</strong>. The number '
            f'is the place of a version in its lineage. Versions of a second lineage lie in <code>variant-N</code> folders.</p>{flash}'
            f'<div class="card">{rename}</div>'
            f'<form method="post" action="/tidy-lib-confirm">{hidden}<div class="tablewrap"><table><thead><tr><th></th><th>Folder</th>'
            f'<th>First place</th><th>Authorship</th><th>Date</th><th>Goes to</th></tr></thead><tbody>{rows}</tbody></table></div>'
            f'<p><button class="own big" formaction="/tidy-lib-confirm">Confirm checked</button> '
            f'<button formaction="/tidy-lib-reject">Remove checked</button></p></form><p>{extras}</p>'
        ))

    def action_tidy_lib_confirm(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        try:
            placed, skipped = confirm_library(conn, self.config, name, hashes_of(form))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return self._tidy_lib_url(name, placed=placed, skipped=skipped)

    def action_tidy_lib_reject(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        reject_library(conn, name, hashes_of(form))
        return self._tidy_lib_url(name)

    def action_tidy_lib_restore(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        clear_library_exceptions(conn, name)
        return self._tidy_lib_url(name)

    def action_tidy_lib_undo(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        return self._tidy_lib_url(name, took_back=undo_library(conn, name))

    # ---- Names and publishers (ADR-0021) ----

    def _tidy_set(self, conn, form, kind: str, key: str, back: str) -> str:
        try:
            set_name(conn, kind, key, form.get("name", ""))
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return back

    def action_tidy_pkg_rename(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        return self._tidy_set(conn, form, "package", f"{source}:{label}", self._tidy_pkg_url(source, label))

    def action_tidy_pkg_name_reset(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        clear_name(conn, "package", f"{source}:{label}")
        return self._tidy_pkg_url(source, label)

    def action_tidy_pkg_publisher(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        return self._tidy_set(conn, form, "publisher", f"{source}:{label}", self._tidy_pkg_url(source, label))

    def action_tidy_pkg_publisher_reset(self, conn, form) -> str:
        source, label, _ = self._tidy_package(form, conn)
        clear_name(conn, "publisher", f"{source}:{label}")
        return self._tidy_pkg_url(source, label)

    def action_tidy_lib_rename(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        return self._tidy_set(conn, form, "library", name.upper(), self._tidy_lib_url(name))

    def action_tidy_lib_name_reset(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        clear_name(conn, "library", name.upper())
        return self._tidy_lib_url(name)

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
