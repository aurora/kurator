"""Logical paths. A place inside an archive is written `container!/inner`, as `classify` builds it. A name may
contain `!` itself (a file called `!FONTS.RAR`), so only `!/` separates an archive from what it holds."""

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
