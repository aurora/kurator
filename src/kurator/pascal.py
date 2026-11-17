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
