# ADR-0002 — External unpack tools, archives treated as untrusted

- Status: Accepted
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

Old archives come in many formats (RAR 1.5, ARJ, LHA, self-extracting EXEs and more), and no single
library reads them all. Fedora's 7-Zip has no RAR codec, and Fedora's `unrar` package is actually
`unrar-free`. The archives contain foreign and sometimes cracked DOS software of unknown origin. The
host is an image-based system that should stay clean.

## Decision

- Recognise archives by signature, never by extension. For executables, scan for an embedded archive and
  cut it out.
- Unpack through a chain of external tools per format (`unar`, `unrar`, `7z`, `lha`, `arj`).
- Install them in a Distrobox, defined by `scripts/setup-distrobox.sh`, the single list of required tools.
- Never execute archive content. Run tools in a fresh directory with no standard input, a timeout and a
  size limit. Pass absolute paths, skip symlinks and limit nesting depth.
- Record a per-archive status, so failures are reported instead of stopping the run.

## Consequences

Positive:

- Broad format coverage with little code of our own.
- The host stays unchanged, and the required tools are documented and reproducible.
- A hostile or broken archive costs one failed entry.

Negative / costs:

- Tools behave differently, and some mislead: exit codes and output must be cross-checked (ADR-0003).
- `unrar` is non-free and needs a third-party repository, inside the box only.
- A Distrobox shares the home directory. It is a convenience, not a security sandbox; the protection
  comes from never executing content and from the limits above.
- Signature scanning has false positives, for example packer programs containing signatures. These are
  recorded as `not_archive`.

## Alternatives considered

- **Python archive libraries.** Would avoid external processes, but coverage of old formats is poor and
  several still shell out to `unrar`.
- **Install on the host.** Simplest, but pollutes the base system and is not reproducible for others.
- **A full VM or strict sandbox per extraction.** Stronger isolation, but heavy for thousands of small
  archives. Worth revisiting if the tool processes archives from strangers at scale.

## Related

- ADR-0003 (how tool results are trusted)
