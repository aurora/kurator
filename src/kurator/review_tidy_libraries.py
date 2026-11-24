"""Review pages for libraries in the tidy archive (ADR-0020): the list, one library, confirm, and the name the owner
chooses for it (ADR-0021).

A mixin for the review server. The domain logic is in `tidylibraries` and `tidynames`, and everything shown is escaped.
"""

from html import escape as e
from urllib.parse import urlencode

from .review_tidy import SHOWN_ITEMS
from .tidylibraries import (
    clear_library_exceptions, confirm_library, find_libraries, get_library, library_counts, reject_library, undo_library,
)
from .tidynames import clear_name, names_of
from .webbase import BadRequest, hashes_of


class TidyLibraryPages:
    """Needs `layout`, `config`, `_tidy_flash` and `_tidy_set` (from `TidyPages`) from the server class."""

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

    def action_tidy_lib_rename(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        return self._tidy_set(conn, form, "library", name.upper(), self._tidy_lib_url(name))

    def action_tidy_lib_name_reset(self, conn, form) -> str:
        name, _ = self._tidy_library(form, conn)
        clear_name(conn, "library", name.upper())
        return self._tidy_lib_url(name)
