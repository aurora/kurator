# ADR-0032 — Related lineages are proposed, and the owner confirms how they are related

- Status: Accepted
- Date: 2026-11-29
- Deciders: Harald Lapp (owner)

## Context

ADR-0005 groups source files by the declared unit or program name, else by the file stem, and by language,
and compares contents only within such a group. It names the cost: renamed units are not connected across
names. A lineage can be merged by hand, but only with another of the same name.

Authors of that time often kept versions apart by name: a unit `CONTROLS` and later `CONTROLS2` beside it.
Kurator never compares the two. In one such pair of the first archive the second keeps 11 of 12 routines
and 68% of the lines of the first, so it grew out of it. Yet it did not replace it: one program uses the
first and another the second, and their newest versions bear the same date. That is a branch, which neither
two unrelated lineages nor one linear history describe.

Measured on a copy of the catalog of the first archive, comparing lineages of different names and the same
language (at least 20 shared lines, and Jaccard similarity of 0.3 or a containment of 0.6):

- 997 pairs, 711 of them between lineages of own code. Of those, 204 have names that differ in a trailing
  number, and 507 have names that differ otherwise, renamed copies among them.
- Of 83 groups of own lineages whose names differ in a trailing number only, 22 contain no related pair.
  A number is no evidence.
- Some pairs are programs that share copied code and are no versions of each other. The pairs were not
  checked by hand, and the thresholds are not validated.

Backups are mostly handled: of 1 086 places where `X.BAK` lies beside a differing `X.PAS`, 999 are in one
lineage. 60 are apart because the two declare different names, which is the subject above. 19 text backups
beside source files of the same stem are not taken for source at all, because their text alone does not show
a language.

## Decision

**Relations are proposed across names**

- `classify` compares lineages of the same language and different names, and stores the pairs with much
  shared code as derived data, with the evidence: how much is shared and contained, the dates, the folders,
  and which programs use either name.
- Each proposal suggests a kind: a **renamed copy**, a **successor**, a **branch** (both in use at the same
  time), or **shared code only**. The rules for the suggestion are heuristics in code, shown with their
  evidence. No AI is involved.
- Each pair is judged alone. Proposals are never chained, and nothing is merged on a proposal.

**The owner decides**

- On a lineage page the proposals are listed. For each the owner chooses **same history**, **branch**
  (and which of the two grew out of the other), or **unrelated**. A page lists the open proposals, own code
  first, the strongest first. Every choice can be taken back.
- The owner can relate two lineages that were not proposed.
- A choice is owner input, **keyed by the content hashes** of one version of each side (ADR-0004), and is
  part of the owner data export. It follows those versions through `classify`, merges and splits.
- **Same history** makes one lineage of the two. Its versions are ordered as always (ADR-0010), and it takes
  the name of the lineage with the newest version. Dependencies are found by content, so a program that used
  the old name still finds its version.
- **Branch** keeps two lineages and records the parent and the version it forked from. Kurator suggests the
  version of the parent most like the first version of the branch; the owner can pick another. A lineage has
  at most one parent, and a circle is refused.
- **Unrelated** stops the proposal.

**A branch is a branch in the export**

- In the separate repositories, the branch lineage is a git branch of the repository of its parent, named
  after its own lineage, and its first commit has the commit of the fork version as parent. This holds for
  single files (ADR-0018), libraries and projects (ADR-0027). `DEPENDENCIES.TXT` names that repository, the
  branch and the commit.
- In the monorepo, which has no branches (ADR-0029), it is a folder beside the parent's, and its first commit
  message names the parent's folder, version and original.
- If the fork version is not exported, the branch starts at the latest exported version before it, or on its
  own if there is none, and the message says so.
- Two project lineages related as branches belong to the project of the parent. Different names given by the
  owner (ADR-0030) are a conflict that is reported.

**Backups beside their source**

- A text content that is found only under backup names, beside a source file of the same stem, is source of
  that file's language, even if its text does not show it. Binary contents are not.

## Consequences

Positive:

- Renamed and numbered versions can be found without reading hundreds of names.
- A history can show a fork where there was one, and the export becomes a real git history.
- Nothing is joined without the owner, and every join shows its evidence.

Negative / costs:

- Several hundred proposals wait for judgement on an archive like the first one.
- Comparing across names costs time. It needs an index of shared lines instead of comparing every pair; the
  effect on `classify` is not measured.
- Wrong suggestions are likely, since the thresholds and kinds are unproven.
- Lineages that cross names break an assumption in the code, that a lineage has one name: the library and
  dependency lookup, the review lists and the file names in repositories must follow the content.
- The export gets branches that depend on one another, and a change of a parent changes the hashes of its
  branches.
- Restoring a program is unchanged and still goes by names, as the compiler did.

## Alternatives considered

- **Merge automatically above a threshold.** Programs share copied code, and chains of pairs would join large
  parts of an archive into one history, the effect ADR-0018 saw with shared file names.
- **Group by names without trailing numbers.** A quarter of the numbered groups share no code, and renames
  with other names would stay apart.
- **Only allow merging lineages of different names by hand.** Simple, but the owner must already know which
  pairs exist, and a branch cannot be expressed.
- **Treat every branch as `variant-N`** (ADR-0018). Variants share no history in git and say nothing about
  where one came from.
- **Compare syntax trees.** More precise, but bound to a language, and not shown to be needed.

## Not decided

- The thresholds and the rules that suggest a kind; they follow from checking proposals by hand.
- Relations between files of different languages, and between parts of files, such as a routine moved into
  another unit.
- Whether `restore` should offer a related version where the exact one is missing.

## Related

- ADR-0005 (amended: comparison across names, and what a backup beside its source is)
- ADR-0010 (order of versions)
- ADR-0018, ADR-0027, ADR-0029 (amended: branches in the export)
- ADR-0030 (project names)
- ADR-0004 (owner input keyed by content hash)
