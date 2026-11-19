"""Logical paths. A place inside an archive is written `container!/inner`, as `classify` builds it. A name may
contain `!` itself (a file called `!FONTS.RAR`), so only `!/` separates an archive from what it holds."""

import re

SEPARATOR = "!/"


def split_place(path: str) -> tuple[str | None, str]:
    """(the innermost archive or None for a loose file, the path inside it)."""
    if SEPARATOR in path:
        container, inner = path.rsplit(SEPARATOR, 1)
        return container, inner
    return None, path


def containers_of(path: str) -> list[str]:
    """The archive and every archive that holds it, outermost first: `A.RAR!/B.ZIP!/x` gives `A.RAR`, `A.RAR!/B.ZIP`."""
    found, start = [], 0
    while (index := path.find(SEPARATOR, start)) >= 0:
        found.append(path[:index])
        start = index + len(SEPARATOR)
    return found


def folder_of(inner: str) -> str:
    return inner.rsplit("/", 1)[0] if "/" in inner else ""


def glob_regex(pattern: str) -> re.Pattern:
    """`**` matches anything, `*` and `?` stay inside one folder or archive. Case does not matter."""
    out, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("(?:[^/!]|!(?!/))*")  # a name may hold "!", but not the "!/" that opens an archive
            index += 1
        elif pattern[index] == "?":
            out.append("(?:[^/!]|!(?!/))")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(out), re.I)
