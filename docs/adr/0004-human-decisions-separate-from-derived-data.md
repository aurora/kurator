# ADR-0004 — Human decisions separate from derived data

- Status: Accepted
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

Rules can only propose: of about 3,300 distinct source files, most lack a clear authorship notice. The
owner corrects the proposals by hand. Classification rules will keep improving, so derived data gets
rebuilt often, and hours of human review must not be lost or silently overwritten. Internal IDs such as
lineage numbers change on every rebuild.

## Decision

- Keep decisions in their own tables: `decision`, `version_date` and `lineage_pin`.
- Key them by content hash, never by path or internal ID.
- Keep `blob.proposal` (what the tool thinks) separate from `blob.authorship` (the effective value:
  the decision if there is one, otherwise the proposal). Undoing a decision restores the proposal.
- Let derived tables be rebuilt at any time. Decisions feed back into proposals for neighbouring files.
- Offer export and import as JSON. The file holds hashes and notes, no archive content.

## Consequences

Positive:

- `classify` is safe to rerun, and decisions even carry over to a catalog rebuilt from scratch.
- The tool's proposal stays visible next to the human verdict.
- Export gives a small backup that can be kept apart from the private workspace.

Negative / costs:

- A decision applies to one exact content. A new version found later starts undecided.
- A decision about a whole lineage is stored once per member, so later lineage changes do not carry it over.
- Notes in an export can still be private.

## Alternatives considered

- **Overwrite classification results in place.** Simplest, but every rebuild would erase the review.
- **Key decisions by path.** One content has many paths, and it would break when sources move.
- **Key decisions by lineage ID.** IDs change whenever lineages are rebuilt.

## Related

- ADR-0001 (content hashes)
- ADR-0005 (`lineage_pin` overrides automatic lineages)
