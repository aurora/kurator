# ADR-0005 — Version lineages from content, not from names or media labels

- Status: Accepted; ordering amended by ADR-0010, comparison across names and backups by ADR-0032
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

The archive has libraries with the same name and different versions, and also unrelated files that merely
share a name: `TEST.PAS` covers 44 unrelated programs, and `OBJECTS` is both the owner's own unit and one
from Free Pascal. Media labels are no guide: the owner doubts the tape numbering, and the data confirms
it, with `VOL1` newer than `VOL2` and `VOL3` older than `VOL2`. File dates help but are unreliable,
with thousands of locations dated 1980 or otherwise implausible.

## Decision

- Group source files by declared unit or program name, otherwise by file stem, and by language.
- Split each group into lineages using Jaccard similarity of normalised lines, threshold 0.3, ignoring
  boilerplate lines such as `BEGIN`.
- Order versions by their most common plausible date. Implausible dates are flagged and sorted last.
- Treat `.BAK` and similar files as versions when their content is source code.
- Use media and folder names as locations only, never as an ordering. The report shows date evidence
  per area instead.
- Humans can split, merge and date versions; those decisions override the automatic result (ADR-0004).

## Consequences

Positive:

- Same-name collisions are separated, and renamed backups count as history.
- The result can be explained and reproduced without any model.
- `MWORDS` yields a plausible 17-version history from January 1995 to February 1997.

Negative / costs:

- The threshold is a heuristic: heavily rewritten files can split, and short similar files can merge.
- Renamed units are not connected across names.
- Versions are ordered linearly by date. Real parallel branches are not modelled yet.
- Comparison within a large name group is quadratic.
- Dates differ by up to an hour between sources because of time zones.

## Alternatives considered

- **Group by name only.** Would merge 44 unrelated `TEST` programs into one history.
- **Order by media number.** The numbering is known to be unreliable.
- **Edit-distance or AST comparison.** More precise but slower, language-specific, and not clearly needed yet.

## Related

- ADR-0004 (human overrides)
- ADR-0006 (lineages become repository history)
