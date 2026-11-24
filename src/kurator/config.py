"""Archive-specific settings from kurator.toml."""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .aisettings import AiSettings, build_ai_settings
from .filetypes import FileTypes
from .namecodec import AUTO, check_names_encoding
from .textcodec import DEFAULT_ENCODING, check_encoding


DEFAULT_CREDIT_FILES = (
    "FILE_ID.DIZ", "DESC.SDI", "*.NFO", "README", "README.TXT", "README.1ST", "READ.ME", "INFO", "INFO.TXT",
)


# Units that come with the compiler, so a `uses` of them needs no file in the archive (Borland Pascal 7).
DEFAULT_STANDARD_UNITS = (
    "SYSTEM", "CRT", "DOS", "GRAPH", "OVERLAY", "PRINTER", "STRINGS", "OBJECTS", "MEMORY", "DRIVERS", "VIEWS",
    "MENUS", "DIALOGS", "APP", "STDDLG", "MSGBOX", "COLORSEL", "HISTLIST", "VALIDATE", "EDITORS", "HELPFILE",
    "WINCRT", "WINDOS", "WINPRN", "GRAPH3", "TURBO3",
)


# Where a package goes when its contents decide it (ADR-0020). {package}, {publisher} and {library} are filled in.
DEFAULT_TIDY_CATEGORIES = {
    "own_projects": "Own/Projects/{package}",
    "own_libraries": "Own/Libraries/{library}",
    "third_party": "Third-party/{publisher}/{package}",
    "music": "Music/{package}",
    "graphics": "Graphics/{package}",
    "documents": "Documents/{package}",
}


@dataclass
class Config:
    names: list[str] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    sensitive_patterns: list[str] = field(default_factory=list)
    max_depth: int = 10
    max_archive_bytes: int = 4_000_000_000
    tool_timeout_seconds: int = 300
    require_evidence: bool = True
    types: FileTypes = field(default_factory=FileTypes)
    ai: AiSettings = field(default_factory=AiSettings)
    credit_files: list[str] = field(default_factory=lambda: list(DEFAULT_CREDIT_FILES))  # ADR-0017
    standard_units: list[str] = field(default_factory=lambda: list(DEFAULT_STANDARD_UNITS))
    library_min_programs: int = 2  # a unit that this many programs use is proposed as a library; 0 turns it off
    tidy_categories: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_TIDY_CATEGORIES))
    publishers: dict[str, list[str]] = field(default_factory=dict)  # canonical name -> spellings (ADR-0020)
    tidy_rules: list[dict] = field(default_factory=list)  # [[tidy.rules]]: pattern and category (ADR-0020)
    export_author: str | None = None  # "Name <address>" for generated git commits (ADR-0018)
    encoding_default: str = DEFAULT_ENCODING  # [encoding] default (ADR-0022)
    encoding_rules: list[dict] = field(default_factory=list)  # [[encoding.rules]]: pattern, encoding, optional source
    names_default: str = AUTO  # [names] default: how names inside archives are read (ADR-0023)
    names_rules: list[dict] = field(default_factory=list)  # [[names.rules]]: pattern, encoding, optional source

    def is_sensitive(self, *paths: str | None) -> bool:
        """True if any of the paths matches a sensitive pattern. Pass the path in use and the path under the
        default decoding of names, so a change of encoding cannot take a content out of a sensitive area."""
        regexes = self.sensitive_regexes()
        return any(regex.search(path) for path in paths if path for regex in regexes)

    def sensitive_regexes(self) -> list[re.Pattern]:
        return [re.compile(p, re.I) for p in self.sensitive_patterns]


def _credit_files(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError("[packages] credit_files must be a list of file names or patterns")
    return [v.strip() for v in value]


def _names_list(value, label: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"{label} must be a list of names")
    return [v.strip() for v in value]


def _category_path(text: str, label: str) -> str:
    parts = re.split(r"[\\/]+", text.strip())
    if not text.strip() or text.strip().startswith(("/", "\\")) or re.match(r"[A-Za-z]:", text.strip()) or ".." in parts:
        raise ValueError(f"{label} must be a relative folder inside the archive")
    return "/".join(p for p in parts if p)


def _library_min(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("[tidy] library_min_programs must be a whole number, 0 or more")
    return value


def _tidy_categories(value) -> dict[str, str]:
    """The folder templates for packages. A key that is not set keeps its default."""
    if not isinstance(value, dict):
        raise ValueError("[tidy.categories] must be a table")
    unknown = sorted(set(value) - set(DEFAULT_TIDY_CATEGORIES))
    if unknown:
        raise ValueError(f"[tidy.categories]: unknown key {', '.join(unknown)}. Known: {', '.join(DEFAULT_TIDY_CATEGORIES)}")
    chosen = dict(DEFAULT_TIDY_CATEGORIES)
    for key, template in value.items():
        if not isinstance(template, str):
            raise ValueError(f"[tidy.categories] {key} must be text")
        left = re.sub(r"\{(package|publisher|library)\}", "", template)
        if "{" in left or "}" in left:
            raise ValueError(f"[tidy.categories] {key}: only {{package}}, {{publisher}} and {{library}} can be used")
        chosen[key] = _category_path(template, f"[tidy.categories] {key}")
    return chosen


def _publishers(value) -> dict[str, list[str]]:
    """A publisher's name and the spellings that belong to it."""
    if not isinstance(value, dict):
        raise ValueError("[publishers] must be a table of names with lists of spellings")
    found = {}
    for name, spellings in value.items():
        if not name.strip() or not isinstance(spellings, list) or not all(isinstance(s, str) and len(s.strip()) >= 2 for s in spellings):
            raise ValueError(f"[publishers] {name!r}: give a list of spellings, each at least two characters")
        found[name.strip()] = [s.strip() for s in spellings]
    return found


def _tidy_rules(value) -> list[dict]:
    """Each rule is a table with a pattern over the logical path and the category folder it suggests."""
    if not isinstance(value, list) or not all(isinstance(rule, dict) for rule in value):
        raise ValueError("[[tidy.rules]] must be a list of tables with a pattern and a category")
    rules = []
    for rule in value:
        pattern, category = rule.get("pattern"), rule.get("category")
        if not isinstance(pattern, str) or not pattern.strip() or not isinstance(category, str) or not category.strip():
            raise ValueError("[[tidy.rules]]: every rule needs a pattern and a category")
        parts = re.split(r"[\\/]+", category.strip())
        if category.strip().startswith(("/", "\\")) or re.match(r"[A-Za-z]:", category.strip()) or ".." in parts:
            raise ValueError(f"[[tidy.rules]]: the category {category!r} must be a relative folder inside the archive")
        rules.append({"pattern": pattern.strip(), "category": "/".join(p for p in parts if p)})
    return rules


def _encoding_rules(value, section: str = "encoding", check=check_encoding) -> list[dict]:
    """Each rule is a table with a pattern over the logical path, an encoding and optionally a source."""
    if not isinstance(value, list) or not all(isinstance(rule, dict) for rule in value):
        raise ValueError(f"[[{section}.rules]] must be a list of tables with a pattern and an encoding")
    rules = []
    for rule in value:
        pattern, source = rule.get("pattern"), rule.get("source")
        if not isinstance(pattern, str) or not pattern.strip():
            raise ValueError(f"[[{section}.rules]]: every rule needs a pattern")
        if source is not None and (not isinstance(source, str) or not source.strip()):
            raise ValueError(f"[[{section}.rules]]: source must be the name of a source")
        found = {"pattern": pattern.strip(), "encoding": check(rule.get("encoding"))}
        if source is not None:
            found["source"] = source.strip()
        rules.append(found)
    return rules


def _export_author(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[^<>\n]+ <[^<>\s]+>", value.strip()):
        raise ValueError('[export] author must look like "Name <address>"')
    return value.strip()


def load_config(path: Path | None) -> Config:
    if path is None or not path.exists():
        return Config()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    identity = data.get("identity", {})
    limits = data.get("limits", {})
    review = data.get("review", {})
    defaults = Config()
    return Config(
        names=identity.get("names", []),
        groups=identity.get("groups", []),
        sensitive_patterns=data.get("sensitive", {}).get("path_patterns", []),
        max_depth=limits.get("max_depth", defaults.max_depth),
        max_archive_bytes=limits.get("max_archive_bytes", defaults.max_archive_bytes),
        tool_timeout_seconds=limits.get("tool_timeout_seconds", defaults.tool_timeout_seconds),
        require_evidence=bool(review.get("require_evidence", defaults.require_evidence)),
        types=FileTypes.build(data.get("kinds", {}), data.get("languages", {})),
        ai=build_ai_settings(data.get("ai", {})),
        credit_files=_credit_files(data.get("packages", {}).get("credit_files", defaults.credit_files)),
        standard_units=[u.upper() for u in _names_list(data.get("build", {}).get("standard_units", defaults.standard_units), "[build] standard_units")],
        library_min_programs=_library_min(data.get("tidy", {}).get("library_min_programs", defaults.library_min_programs)),
        tidy_categories=_tidy_categories(data.get("tidy", {}).get("categories", {})),
        publishers=_publishers(data.get("publishers", {})),
        tidy_rules=_tidy_rules(data.get("tidy", {}).get("rules", [])),
        export_author=_export_author(data.get("export", {}).get("author")),
        encoding_default=check_encoding(data.get("encoding", {}).get("default", defaults.encoding_default)),
        encoding_rules=_encoding_rules(data.get("encoding", {}).get("rules", [])),
        names_default=check_names_encoding(data.get("names", {}).get("default", defaults.names_default)),
        names_rules=_encoding_rules(data.get("names", {}).get("rules", []), "names", check_names_encoding),
    )
