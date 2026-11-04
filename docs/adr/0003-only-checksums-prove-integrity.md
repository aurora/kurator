# ADR-0003 — Only checksums prove integrity; salvage per file

- Status: Accepted
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

Six archives in the reference data are damaged, and testing against them showed that tools cannot be
taken at their word:

- `bsdtar` decodes RAR 1.5 incorrectly but produces a file of exactly the right length.
- `unar` can skip a broken ZIP member and still exit with success.
- `7z` appends bytes of garbage when it aborts.
- `zip -FF` hangs forever on truncated input.
- Decoders fill a damaged file up to its declared size with wrong data.

An archive tool whose damaged output becomes a "version" in the owner's history would be worse than one
that reports a loss.

## Decision

- A file counts as intact only if a checksum confirmed it. Length alone, or a tool's exit code alone,
  is not proof.
- Compare each ZIP extraction with its central directory, to detect silently skipped files.
- Salvage per file across several tools. Prefer intact results, then cleanly ending fragments, then the
  largest fragment.
- Include our own ZIP reader that walks local headers and stops exactly at the damage.
- Record damage per file as `checksum`, `fragment` or `missing`, with expected and recovered size.
- Exclude damaged content from versions and authorship evidence. Never invent missing data.
- Remove `bsdtar` from the RAR chain, and do not use `zip -FF`.

## Consequences

Positive:

- History contains only verified content.
- Damage is visible and quantified in the report and the UI.
- Independent verification of 10,346 RAR and ZIP files found no unflagged problem.

Negative / costs:

- More code and more tool runs for a small share of files.
- For RAR the damage position is unknown, so "recovered bytes" does not mean "correct bytes".
- Self-extracting archives, ARJ, LHA and GZIP have not been independently verified yet.
- A truncated ZIP cannot reveal which files came after the cut.

## Alternatives considered

- **Trust the first tool that succeeds.** Simple, and demonstrably wrong: see Context.
- **Discard damaged files entirely.** Loses recoverable data, such as most of a bitmap.
- **Brute-force single-bit repair against the CRC.** Sound in principle, but only for small errors and of
  little value for the six affected files, none of them source code. Deferred.
- **AI reconstruction.** Would invent plausible data, which is unacceptable in an archive.

## Related

- ADR-0002 (the tool chain)
