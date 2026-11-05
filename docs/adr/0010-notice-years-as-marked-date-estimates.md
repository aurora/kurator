# ADR-0010 — Notice years as marked date estimates

- Status: Accepted
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

ADR-0005 orders versions by file date and sorts implausible dates last. In the reference archive, 291 of
3,292 source files have no plausible date. Many of them state a year themselves, as in `(C) 1996 by ...` or
`Datum : 22.09.96`. Where both exist, the two sources agree well: of 1,015 files, 825 have the same year and
189 a newer file. Only one notice is newer than its file, and it reads `1996-97`.

A notice is still weaker than a timestamp. It knows only a year, and it can be a stale leftover: a file can
keep an old copyright line for years, or cite the date of someone else's work.

## Decision

- Date source order: a human date, then the file date, then a year from the file head, otherwise none.
- Record the source per version as `manual`, `file`, `notice` or `none`.
- Read years only from copyright and authorship notices and from complete dates in the first 4,096
  characters. Bare numbers such as `1995` in code do not count, and neither do version numbers.
- Take the latest year found, and keep the matching line as evidence.
- Sort an estimate after the exact dates of its year, because a notice is usually older than its file.
- Show estimates as such in the UI, for example `~1996 from notice`.
- This amends the ordering in ADR-0005. Everything else in that ADR stands.
- Not decided yet: how the git export marks estimated commit dates. It must not present them as exact.

## Consequences

Positive:

- 70 of the 291 undated files get a year, 64 of them the owner's own code.
- The evidence can be checked in the UI, and any date can be overridden by hand.

Negative / costs:

- Several estimates of one year cannot be ordered by date. They fall back to a stable but arbitrary order.
- A stale or quoted notice gives a year that is too early. The reference data has such a case, where a
  comment cites a 1990 format description.
- The patterns reflect the reference archive: German and English notices and numeric dates. Other archives
  may need more, such as written month names.
- 221 files remain undated.

## Alternatives considered

- **Prefer the notice over the file date.** Its year may look more meaningful, but 189 of the compared files
  are newer than their notice, so this would date most edits too early.
- **Use any 19xx number in the text.** Covers about as many files, but matches constants and data.
- **Leave files undated.** Honest, but it leaves a lot of manual work that a checkable hint can reduce.

## Related

- ADR-0005 (amended: version ordering)
- ADR-0004 (human dates win)
- ADR-0006 (the export must keep estimates recognisable)
