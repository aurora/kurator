"""Which extension means which kind of file or language (ADR-0014).

The built-in tables are defaults. The configuration of one archive extends and overrides them.
"""

from dataclasses import dataclass, field

SOURCE_LANGUAGES = {
    "PAS": "pascal", "PP": "pascal", "DPR": "pascal", "INC": "include", "ASM": "asm", "A86": "asm",
    "C": "c", "H": "c", "CPP": "cpp", "CC": "cpp", "HPP": "cpp", "BAS": "basic",
}
KINDS = {
    "compiled": "TPU TPP TPW OBJ LIB OVR".split(),
    "executable": "EXE COM SYS DLL DRV 386 OVL BIN".split(),
    "image": "PCX GIF JPG JPEG BMP TGA LBM IFF TIF TIFF".split(),
    "music": "MOD XM S3M DMF HSC MTM 669 IT STM MDL SAM SMP WAV VOC MID AMD".split(),
    "document": "TXT DOC DIZ NFO ASC ANS WRI HTM HTML 1ST ME RTF LST HLP".split(),
    "config": "CFG INI BAT PIF".split(),
    "font": "FNT TTF FOT CHR BGI".split(),
    "backup": "BAK OLD SAV".split(),
}
# "source" is not a kind to choose: a language makes content source.
KIND_NAMES = (*KINDS, "text")
_EXT_TO_KIND = {ext: kind for kind, exts in KINDS.items() for ext in exts}


def normalise_extension(extension: str) -> str:
    extension = extension.strip()
    return extension[1:].upper() if extension.startswith(".") else extension.upper()


def extension_of(name: str) -> str:
    """The last extension of a file name, in upper case. Empty if there is none."""
    base = name.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[-1].upper() if "." in base else ""


@dataclass
class FileTypes:
    kinds: dict[str, str] = field(default_factory=dict)  # configured extension -> kind
    languages: dict[str, str] = field(default_factory=dict)  # configured extension -> language

    @classmethod
    def build(cls, kinds: dict[str, str], languages: dict[str, str]) -> "FileTypes":
        """Checks the configured tables. Raises ValueError for a mistake, never guesses."""
        chosen_kinds, chosen_languages = {}, {}
        for extension, kind in kinds.items():
            if str(kind).strip().lower() not in KIND_NAMES:
                raise ValueError(f"Unknown kind for {extension!r}: {kind!r}. Use one of: {', '.join(KIND_NAMES)}")
            chosen_kinds[normalise_extension(extension)] = str(kind).strip().lower()
        for extension, language in languages.items():
            if not str(language).strip():
                raise ValueError(f"No language given for {extension!r}")
            chosen_languages[normalise_extension(extension)] = str(language).strip().lower()
        both = sorted(set(chosen_kinds) & set(chosen_languages))
        if both:
            raise ValueError(f"Extension in both [kinds] and [languages]: {', '.join(both)}")
        return cls(chosen_kinds, chosen_languages)

    def of(self, extension: str) -> tuple[str | None, str | None]:
        """(kind, language) for an upper-case extension. The configuration wins over the built-in tables."""
        if extension in self.languages:
            return "source", self.languages[extension]
        if extension in self.kinds:
            return self.kinds[extension], None
        if extension in SOURCE_LANGUAGES:
            return "source", SOURCE_LANGUAGES[extension]
        return _EXT_TO_KIND.get(extension), None
