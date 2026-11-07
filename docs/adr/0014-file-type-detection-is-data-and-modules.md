# ADR-0014 — File type detection is data and modules, not fixed code

- Status: Accepted
- Date: 2026-11-06
- Deciders: Harald Lapp (owner)

## Context

Which extension means which kind of file, and which language a source file is in, sat in tables inside
`classify.py`. They were written for one archive: DOS-era Pascal, C, assembler and BASIC, tracker modules,
PCX. Another collection brings other formats: Amiga, Atari, classic Mac, modern languages. Its owner
would have to edit the tool to teach it a new extension, which breaks ADR-0008 (the core stays generic,
settings belong to one archive).

`kurator gaps` shows what the catalog could not name. On the first archive the gaps are mostly data
formats, not source languages. That is the archive's property, not a rule for other collections.

## Decision

- The built-in tables move out of `classify.py` into their own module, `filetypes.py`, as plain data with
  one lookup function. `classify` and `gaps` use it.
- `kurator.toml` can extend and override them. `[kinds]` maps an extension to a kind (for example
  `MAK = "config"`), and `[languages]` maps an extension to a language, which also makes the content
  `source` (for example `S = "asm"`). Keys are written with or without a dot, in any case.
- The configured value wins over the built-in one. An extension in both tables of the configuration, or a
  kind that does not exist, is an error when the configuration is loaded, not a silent default.
- Content signals stay as they are: extension table, `file` output, and small sniffers for text without
  a useful extension. This ADR changes where the tables live, not how detection works.
- Analysis that goes beyond naming a language lives in a module per language, as `pascal.py` does. A
  language set only by configuration gets no parser, only the kind and the language name.
- Not decided yet:
  - **Text encoding.** Text is decoded as cp437. Other platforms need other encodings, and that must be
    a setting per source. Annotation offsets refer to the decoded text (ADR-0011), so changing the
    encoding after the owner marked evidence would shift them. The setting needs its own ADR.
  - Third-party detection libraries such as Pygments or enry. They would be extra signals, not a
    replacement, and need an ADR on bundled dependencies first (ADR-0007).
  - Shipping ready-made profiles for platforms or eras.

## Consequences

Positive:

- A new collection is taught with a few lines in its `kurator.toml`, and `kurator gaps` shows which lines
  matter most.
- The core carries no knowledge of one archive beyond the defaults, and the defaults sit in one file that
  is easy to extend or move.
- A wrong or missing mapping can be fixed without a release.

Negative / costs:

- The configuration grows, and two owners may map the same extension differently. That is intended, but
  the result then depends on the configuration. It is part of the archive's own setup.
- A mapping is per extension. It cannot say "`.INC` is assembler in this folder and Pascal in that one".
  Content sniffing stays code.
- The built-in defaults still lean towards DOS. They are defaults, and nothing prevents a better set.

## Alternatives considered

- **Keep the tables in code and accept pull requests.** Simple, but every owner would wait for a
  release, and the tables would collect the wishes of all archives in the core.
- **Python plugins named in the configuration.** Most flexible, but the configuration would load
  executable code. That is a security and support burden, and a data table covers most needs.
- **Rely on libmagic and a detection library only.** Less to maintain, but both know the old formats
  and dialects poorly, as the gap report shows. They remain candidates as extra signals.
- **Profiles per platform now.** Useful later, but without a second archive to learn from they would be
  guesses.

## Related

- ADR-0007 (a detection library would need a decision on bundled dependencies)
- ADR-0008 (settings per archive, core stays generic)
- ADR-0011 (offsets depend on the decoded text, so the encoding is a separate decision)
