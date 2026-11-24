"""Review pages for proposals by package in the tidy archive (ADR-0020): the list, one package, confirm, and the
names and publisher the owner chooses for it (ADR-0021).

A mixin for the review server. The domain logic is in `tidypackages` and `tidynames`, and everything shown is escaped.
"""

from collections import Counter, defaultdict
from html import escape as e
from urllib.parse import urlencode

from .review_tidy import SHOWN_ITEMS
from .tidynames import clear_name, names_of
from .tidypackages import (
    clear_package_exceptions, confirm_package, find_packages, get_package, package_counts, reject_package, undo_package,
)
from .webbase import BadRequest, hashes_of

SHOWN_PACKAGES = 300


class TidyPackagePages:
    """Needs `layout`, `config`, `_tidy_flash` and `_tidy_set` (from `TidyPages`) from the server class."""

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
