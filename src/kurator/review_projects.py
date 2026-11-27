"""Review card for a program lineage: the name of its project, or that it is not exported (ADR-0030).

A mixin for the review server. The domain logic is in `projectnames`, and everything shown is escaped.
"""

from html import escape as e

from .projectnames import choice_of, clear_project_choice, exclude_project, program_lineages, set_project_name
from .review_parts import family_url
from .webbase import BadRequest


class ProjectPages:
    """Needs `_hash` from the server class."""

    def _project_card(self, conn, family, digest: str) -> str:
        """Empty unless this is the lineage of a program."""
        if not program_lineages(conn, [family["id"]]):
            return ""
        choice = choice_of(conn, family["id"])
        if choice.conflict:
            state = (
                f'The versions carry <strong>different choices</strong>: {e(", ".join(choice.conflict))}. '
                f'Not exported until you choose again.'
            )
        elif choice.excluded:
            state = "<strong>Not exported as a project.</strong>"
        elif choice.name:
            state = f"Named by you: <strong>{e(choice.name)}</strong>. Lineages with one name are one project."
        else:
            state = f"Exported under its lineage name, <strong>{e(family['name'])}</strong>."
        clear = (
            '<button name="what" value="clear">Take back</button>'
            if choice.name or choice.excluded or choice.conflict else ""
        )
        return (
            f'<div class="card"><p>Project: {state}</p>'
            f'<form class="decide" method="post" action="/project"><input type="hidden" name="h" value="{digest}">'
            f'<input type="text" name="name" maxlength="80" placeholder="Project name" value="{e(choice.name or "")}">'
            f'<button name="what" value="name">Set name</button>'
            f'<button name="what" value="exclude">Do not export</button>{clear}</form></div>'
        )

    def action_project(self, conn, form) -> str:
        digest = self._hash(form)
        what = form.get("what", "")
        try:
            if what == "name":
                set_project_name(conn, digest, form.get("name", ""))
            elif what == "exclude":
                exclude_project(conn, digest)
            elif what == "clear":
                clear_project_choice(conn, digest)
            else:
                raise BadRequest("Unknown choice.")
        except ValueError as error:
            raise BadRequest(str(error)) from error
        return family_url(digest)
