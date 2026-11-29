"""Simple analysis of Pascal source: declaration and USES dependencies."""

import re
from dataclasses import dataclass

_NOISE = re.compile(r"\{.*?\}|\(\*.*?\*\)|'[^'\n]*'", re.S)
_DECL = re.compile(r"^\s*(unit|program|library)\s+([A-Za-z_]\w*)", re.I)
_USES = re.compile(r"\buses\b([^;]*);", re.I)
_BODY = re.compile(r"\bbegin\b", re.I)
_END = re.compile(r"\bend\s*[.;]", re.I)
_SECTION = re.compile(r"\b(procedure|function|var|const|type|uses)\b", re.I)


@dataclass
class PascalInfo:
    decl_kind: str | None
    decl_name: str | None
    uses: list[str]


def strip_noise(text: str) -> str:
    return _NOISE.sub(" ", text)


def looks_like_pascal(text: str) -> bool:
    code = strip_noise(text)
    if _DECL.match(code):
        return True
    return bool(_BODY.search(code) and _END.search(code) and _SECTION.search(code))


def parse_pascal(text: str) -> PascalInfo:
    code = strip_noise(text)
    decl = _DECL.match(code)
    uses: list[str] = []
    for clause in _USES.findall(code):
        for item in clause.split(","):
            unit = item.strip().split(" ")[0].upper()
            if re.fullmatch(r"[A-Z_]\w*", unit) and unit not in uses:
                uses.append(unit)
    return PascalInfo(
        decl.group(1).lower() if decl else None,
        decl.group(2).upper() if decl else None,
        uses,
    )


_DIRECTIVE = re.compile(r"(?:\{|\(\*)\$(I|INCLUDE|L|LINK)[ \t]+([^\s}*]+)", re.I)


def directives(text: str) -> tuple[list[str], list[str]]:
    """The files that `{$I name}` includes and `{$L name}` links. Switches such as `{$I+}` are not files."""
    includes, objects = [], []
    for kind, name in _DIRECTIVE.findall(text):
        name = name.strip("'\"")
        target = includes if kind.upper() in ("I", "INCLUDE") else objects
        if name and name not in target:
            target.append(name)
    return includes, objects


# Quoted texts and comments, in the order they open: a brace inside a text opens no comment.
_TEXT_OR_COMMENT = re.compile(r"'[^'\n]*'|\{.*?\}|\(\*.*?\*\)", re.S)
_ANY_DIRECTIVE = re.compile(r"\{\$[^}]*\}|\(\*\$.*?\*\)")
_HEADER = re.compile(r"^\s*(?:procedure|function|constructor|destructor)\s+([A-Za-z_][\w.]*)", re.I)
_WORD = re.compile(r"[A-Za-z_]\w*")


def _blank(text: str, quoted_too: bool) -> str:
    def replace(match: re.Match) -> str:
        found = match.group(0)
        if found.startswith("'"):
            return "''" if quoted_too else found
        if found.startswith(("{$", "(*$")):  # a compiler directive changes what is built
            return found
        return "\n" * found.count("\n") or " "

    return _TEXT_OR_COMMENT.sub(replace, text)


def without_comments(text: str) -> str:
    """The code without its comments. Compiler directives stay, and the lines keep their numbers."""
    return _blank(text, quoted_too=False)


def without_comments_and_texts(text: str) -> str:
    """As `without_comments`, with every quoted text emptied as well."""
    return _blank(text, quoted_too=True)


@dataclass
class _Routine:
    name: str
    start: int  # the line of its header
    blocks: int = 0  # open begin, case and asm blocks
    records: int = 0  # open record or object types declared inside it
    started: bool = False
    inline: bool = False  # machine code in place of a body


def routines(text: str) -> tuple[dict[str, list[str]], list[str]]:
    """(name of each routine with a body -> its lines without comments, the lines outside all routines). A simple
    reading that follows the blocks: nested routines have their own lines, headers in a unit's interface or in an
    object type have no body, and forward and external declarations count as outside. An `inline` routine ends
    with its machine code."""
    lines = without_comments(text).split("\n")
    bare = without_comments_and_texts(text).split("\n")
    # a unit's interface comes first; `implementation` is a reserved word and ends it
    reading = not any(word.lower() == "implementation" for word in _WORD.findall("\n".join(bare)))
    owners: list[str | None] = [None] * len(lines)
    open_routines: list[_Routine] = []
    types = 0  # open record or object types outside routines
    for number, line in enumerate(bare):
        line = _ANY_DIRECTIVE.sub(" ", line)  # a header may follow one on its line
        words = [word.lower() for word in _WORD.findall(line)]
        if not reading:
            reading = "implementation" in words
            continue
        header = _HEADER.match(line)
        if header and not types:
            open_routines.append(_Routine(header.group(1).upper(), number))
        current = open_routines[-1] if open_routines else None
        if current:
            owners[number] = current.name
        if current and not current.started and ("forward" in words or "external" in words):
            for earlier in range(current.start, number + 1):
                owners[earlier] = None
            open_routines.pop()
            continue
        if current and not current.started and "inline" in words:
            current.inline = True
        if current and current.inline:
            if re.search(r"\)\s*;", line):  # the end of the machine code
                open_routines.pop()
            continue
        for word in words:
            current = open_routines[-1] if open_routines else None
            if word in ("record", "object"):
                if current:
                    current.records += 1
                else:
                    types += 1
            elif word == "end":
                if current and current.records:
                    current.records -= 1
                elif current and current.blocks:
                    current.blocks -= 1
                    if not current.blocks:
                        open_routines.pop()
                elif types:
                    types -= 1
            elif word in ("begin", "case", "asm") and current and not current.records:
                current.blocks += 1
                current.started = True
    found: dict[str, list[str]] = {}
    rest = []
    for line, owner in zip(lines, owners):
        (rest if owner is None else found.setdefault(owner, [])).append(line)
    return found, rest
