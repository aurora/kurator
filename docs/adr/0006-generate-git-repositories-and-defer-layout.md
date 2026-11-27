# ADR-0006 — Generate git repositories; defer monorepo or multirepo

- Status: Accepted (principle); the layout is chosen per export, amended by ADR-0029
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

The owner wants to version their own source code but is undecided between one repository per library or
application and a monorepo, and may want to move individual repositories into a monorepo later. Review
is ongoing, so authorship and lineages will still change.

## Decision

- Treat git repositories as generated output of the catalog, not as the source of truth.
- Build the exporter so that it can produce either layout from the same data.
- Decide on the layout after comparing real output. It must be settled before anything is published,
  because rebuilding changes commit hashes.
- Not decided yet: detection of parallel branches, how applications reference library versions, and the
  exact placement of third-party code. The plan lists working assumptions.

## Consequences

Positive:

- The layout decision stays cheap, and can be made from evidence.
- Review corrections reach the history by regenerating.

Negative / costs:

- Until the layout is settled, generated repositories are disposable and must not be built upon.
- Manual commits in generated repositories would be overwritten, so a cut-over point is needed before
  real development continues there.
- Supporting two layouts costs more than committing to one.

## Alternatives considered

- **Decide now on separate repositories.** Models independent library versions well, but the choice
  would be made without seeing the data.
- **Decide now on a monorepo.** Simple, but version differences between libraries are harder to express.
- **Hand-curated repositories.** No regeneration, so every later correction becomes manual work.

## Related

- ADR-0005 (lineages supply the history)
- ADR-0004 (decisions determine what is exported)
