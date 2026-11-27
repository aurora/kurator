# ADR-0030 — The owner names or excludes a project on the lineage page

- Status: Accepted
- Date: 2026-11-26
- Deciders: Harald Lapp (owner)

## Context

ADR-0027 takes the name of a project from its lineage, "or the project name the owner confirmed in the tidy
archive (ADR-0021)". No such name exists. The tidy archive names packages, libraries and publishers
(ADR-0021). A package is an archive or folder and often holds several programs, and a program lies in many
packages, so a package name does not say what a program lineage is called.

A lineage is named by the declared name of its files, or else by the file name. On the first archive that
gives names such as `QX7`, parts of one effort end up under different names, and different efforts share one
name as variants (49 projects had variant branches). Since ADR-0028, programs without a header are exported
too, among them test programs; most projects have a single commit (300 of 509 in the first run). ADR-0028
left open how the owner names or rejects a project.

## Decision

- On the page of a program lineage, the owner can give a **project name**, or mark the lineage
  **not to be exported**. Both can be taken back. A lineage has at most one of the two.
- A name is a single folder name, checked like the names of ADR-0021: not empty, at most 80 characters, no
  path separators, no control characters. It is made safe for paths as every name from an archive is.
- The choice is owner input and is **keyed by content hash** (ADR-0004). It is written for every version the
  lineage has at that moment. A lineage takes the choice of its versions, so the choice survives `classify`
  and new versions joining. If a lineage is split, both parts keep it.
- If the versions of one lineage carry different choices, for example after a merge, the lineage is in
  conflict. It is shown on its page and the export names it and leaves it out until the owner chooses again.
- **Lineages with the same project name are one project**, whatever their lineage names. They are its
  branches, ordered as in ADR-0018: the one with most commits is `main`, the others `variant-N`. Each keeps
  the file name of its own program file.
- A named lineage belongs to the chosen name only. `export-git NAME --project` takes the chosen name. A
  lineage name whose lineages have all been renamed or excluded exports nothing, and the message says why.
- An excluded lineage is not exported as a project. It stays in the catalog, in `restore`, in the tidy
  archive and in libraries.
- The choices are part of the export and import of the owner's decisions (`ownerdata.py`).

## Consequences

Positive:

- The owner can give readable names, join variants that belong together, and leave experiments out.
- Names follow the same rules as other human input and survive a rebuild of the catalog.

Negative / costs:

- One more table of owner input, a form in the review and a conflict state to handle.
- Naming is one lineage at a time. With some 500 projects this is slow, and only part of them will be named.
- Joining lineages as branches does not order them in time. Versions that belong in one line need the
  existing merge of lineages.
- A new lineage under an old lineage name is not named by an earlier choice, unless it shares a version.

## Alternatives considered

- **A list in `kurator.toml`.** Quick to build, but it keys on the lineage name, which several lineages
  share and which a new `classify` can change. It would put a human decision outside the catalog.
- **Take the name from the tidy package.** Automatic, but ambiguous in both directions, as the context
  describes.
- **Key the choice by the lineage name or number.** Both are derived and can change (ADR-0004).
- **Key the choice by one version only.** The name would move to whichever part holds that version after a
  split, and be lost for the other without notice.
- **Delete unwanted lineages from the catalog.** The catalog records what was found; exclusion concerns the
  export only.

## Not decided

- Naming many lineages at once, for example by a rule over paths.
- Names for the repositories of libraries in the export; `tidy` has its own library names (ADR-0021).
- An option to export all projects without listing their names.

## Related

- ADR-0027 (amended: where the project name comes from)
- ADR-0028 (naming and rejecting a project, left open there)
- ADR-0004 (owner input apart from derived data, keyed by content hash)
- ADR-0005 (lineages, merge and split)
- ADR-0021 (name rules and the export of owner data)
