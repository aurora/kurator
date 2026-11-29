# ADR-0029 — The layout of the project export is chosen per export: repositories or a monorepo

- Status: Accepted; branch lineages amended by ADR-0032
- Date: 2026-11-26
- Deciders: Harald Lapp (owner)

## Context

ADR-0006 deferred the layout until real output could be compared, and asked for an exporter that can
produce either from the same data. ADR-0027 started with one repository per project and per library, kept
the monorepo possible, and left open which layout is kept.

The owner does not want to settle on one: neither may suit every purpose equally well.

The full export of the first archive, measured on a copy of its catalog: 506 projects and 92 libraries with
1 300 commits. 145 commits have no known date and 34 an estimated one. In 8 branches the dates run
backwards at least once, because the order comes from the lineage (ADR-0018). 61 repositories have variant
branches, 94 in all.

## Decision

**The layout is an option of the export**

- `export-git --project --layout repos|mono`. `repos` is the default and is what ADR-0027 describes.
- Both are written from the same lists of commits, with the same contents, dates, authors and rules for what
  is left out. Choosing a layout changes nothing in the catalog.
- No layout is the kept one. Which one is published, if any, is chosen for that publication. ADR-0006's
  condition stays: rebuilding changes commit hashes, so a publication keeps its layout.
- The single-file export (ADR-0018) is not affected.

**The monorepo**

- One repository in `DIR/monorepo`, with one branch, `main`.
- Each history has a folder of its own: `libraries/NAME/main/` and `projects/NAME/main/`. A variant lies
  beside it as `libraries/NAME/variant-1/` and so on, not in a branch. `main` has a folder too, so that no
  file of a history can collide with the name of a variant.
- A commit changes one folder only. Its subject begins with that folder.
- **Order.** A history keeps its own order, whatever its dates say. Between histories, the next commit is
  the one with the earliest date among the next commit of every history. Equal dates: libraries before
  projects, then the folder name.
- Dates are not adjusted. A commit keeps the date it has in the separate layout, so the dates of `main` are
  not always ascending, and versions without any date stand at 1980-01-01 (ADR-0018).
- **Dependencies.** `DEPENDENCIES.TXT` names a library by its folder, the version and the hash of the
  original. It names no commit: the version need not come earlier in the common history.

**Common to both**

- An existing directory is never changed, and a failed export removes what it made.
- The same catalog, names and options give the same commit hashes.

## Consequences

Positive:

- The decision can be made late, per purpose, and on real output of both kinds.
- The monorepo shows all work on one timeline, and one clone holds every library a project refers to.

Negative / costs:

- Two writers to keep, test and document.
- The common timeline suggests more than the catalog knows: undated and estimated versions interleave with
  dated ones.
- Monorepo hashes depend on which names are exported. One more project changes every commit after the place
  where it goes in.
- The history of one project needs a path filter (`git log -- projects/NAME`).
- A variant folder shows two states of one project side by side, and git does not relate them.
- Dependency lines differ between the layouts.

## Alternatives considered

- **Keep separate repositories only.** Least work, and every history reads alone, but the owner would be
  tied to it before having seen a monorepo.
- **A monorepo only.** One place for everything, but it forces the uncertain dates into one order.
- **Variants as branches in the monorepo.** Each branch would carry the whole common history, and some
  ninety of them would not be readable.
- **Merge the finished repositories afterwards** (subtree or history rewriting). It needs further tools and
  steps, and the order and folder rules would then lie outside the exporter, untested.
- **One folder per history without date order** (all commits of one history in a row). Simple and honest
  about dates, but it loses what a monorepo is for.

## Not decided

- The cut-over point at which development continues in the repositories (ADR-0006).
- Whether a change to a unit alone makes a commit (ADR-0027).

## Related

- ADR-0006 (amended: the layout is no longer deferred to one choice, it is an option)
- ADR-0027 (amended: the section on layout; the rest stands)
- ADR-0018 (dates, order, identity, existing directories)
- ADR-0030 (the names that become repository and folder names)
