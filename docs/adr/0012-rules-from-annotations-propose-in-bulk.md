# ADR-0012 — Rules from annotations propose in bulk

- Status: Accepted
- Date: 2026-11-05
- Deciders: Harald Lapp (owner)

## Context

An annotation (ADR-0011) helps for one content. The same notice usually appears in many files, in many
versions and under many paths. Without a rule, the owner would mark each one. The tool can instead search
the catalog for the same evidence and propose the same meaning, so the owner only confirms.

The rule must stay checkable. A learned model that cannot show why it proposes something would break the
owner's trust, and it would not be reproducible (ADR-0009).

## Decision

- From an annotation the owner can create a rule: a text pattern plus the meaning to propose.
- A pattern is literal text. The UI offers to generalise parts of it: digit groups (a year) and
  whitespace. Regular expressions written by hand are not part of the first version.
- Before saving, show the number of hits and a sample, so an over-broad pattern is visible.
- A rule only produces proposals: `blob.proposal` with the rule as source, never a decision.
- Show the proposals as one bulk list per rule: every hit with its context line. The owner confirms all,
  or removes single hits. Removed hits are stored as exceptions per content hash and rule, so the rule
  does not propose them again.
- Rules and exceptions are human input and live beside the decisions (ADR-0004). Proposals from them are
  derived and rebuilt with `classify`.
- When two rules propose different values for one content, mark it as conflicting and list it apart.
  Neither wins silently.
- A human decision always beats a rule (ADR-0004).
- Rules hold names from one archive. They belong in the workspace or `kurator.toml`, never in the
  code (ADR-0008).
- Not decided yet: sharing rules between archives, for example a list of well-known publishers.

## Consequences

Positive:

- One marking can settle dozens of files, and each proposal states its reason.
- The owner can read, change and remove every rule. The result is reproducible without AI.
- Exceptions teach the tool where a pattern is too wide.

Negative / costs:

- A literal pattern misses spelling variants such as `Borland Intl.`. The owner makes a second rule, or
  a later AI step suggests variants (ADR-0009).
- Rules accumulate and can overlap. The conflict list needs attention, and rules need a list view.
- Patterns contain names and are as private as annotations. The JSON export must treat them like notes.
- An evidence line can be quoted or stale (see ADR-0010), so a hit is not proof. That is why it is
  a proposal.

## Alternatives considered

- **Learn the pattern with a model.** Less work for the owner, but not explainable or reproducible.
- **Accept hits automatically.** Faster, but one wrong rule would silently change many files, against
  invariant 6 in spirit: human decisions are the truth.
- **Full regular expressions from the start.** More powerful, but error-prone for the owner, and risky
  for runtime on large catalogs. Can be added later if literal patterns prove too weak.
- **Ship a built-in publisher list.** Convenient, but it puts one archive's knowledge into the core
  (ADR-0008).

## Related

- ADR-0004 (decisions, proposals and derived data)
- ADR-0008 (rules stay out of the generic core)
- ADR-0009 (AI may later suggest variants; it stays a proposal)
- ADR-0011 (the annotation a rule starts from)
