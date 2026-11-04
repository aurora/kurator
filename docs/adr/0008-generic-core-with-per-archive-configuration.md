# ADR-0008 — Generic core with per-archive configuration

- Status: Accepted
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

The tool began with one DOS-era archive, but the owner wants it generic, and other people could use it to
curate their own material. The configuration names the owner and points to private folders, which must
not end up in a public repository.

## Decision

- Put names, group affiliations, sensitive paths and limits in `kurator.toml`, which is ignored by git.
- Ship `kurator.example.toml` with invented values. The tool also runs without any configuration.
- Keep the code free of archive-specific names, paths and labels. Tests use invented data.
- Add language and format support as separate modules.

## Consequences

Positive:

- Other archives need configuration, not code.
- Personal data stays out of the repository.

Negative / costs:

- The core is still shaped by its first archive: CP437 is assumed, and only Pascal is parsed in depth. The
  report also hard-codes Turbo Pascal's standard units. The plan tracks this under M6.
- Without an identity configured, all authorship proposals are weaker.
- Generality is unproven until a second, different archive has been run.

## Alternatives considered

- **Purpose-built scripts for this one archive.** Faster at first, but the owner explicitly asked for a
  generic tool.
- **A plugin system from the start.** Premature with a single language; plain modules are enough for now.

## Related

- ADR-0009 (sensitive paths are enforced for AI use)
