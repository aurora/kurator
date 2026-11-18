"""Archive-specific settings from kurator.toml."""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .aisettings import AiSettings, build_ai_settings
from .filetypes import FileTypes


DEFAULT_CREDIT_FILES = (
    "FILE_ID.DIZ", "DESC.SDI", "*.NFO", "README", "README.TXT", "README.1ST", "READ.ME", "INFO", "INFO.TXT",
)


# Units that come with the compiler, so a `uses` of them needs no file in the archive (Borland Pascal 7).
DEFAULT_STANDARD_UNITS = (
    "SYSTEM", "CRT", "DOS", "GRAPH", "OVERLAY", "PRINTER", "STRINGS", "OBJECTS", "MEMORY", "DRIVERS", "VIEWS",
    "MENUS", "DIALOGS", "APP", "STDDLG", "MSGBOX", "COLORSEL", "HISTLIST", "VALIDATE", "EDITORS", "HELPFILE",
    "WINCRT", "WINDOS", "WINPRN", "GRAPH3", "TURBO3",
)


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
    tidy_rules: list[dict] = field(default_factory=list)  # [[tidy.rules]]: pattern and category (ADR-0020)
    export_author: str | None = None  # "Name <address>" for generated git commits (ADR-0018)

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
        tidy_rules=_tidy_rules(data.get("tidy", {}).get("rules", [])),
        export_author=_export_author(data.get("export", {}).get("author")),
    )
