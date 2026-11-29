# ADR-0027 — Git export of projects: a snapshot per program version, libraries as repositories of their own

- Status: Accepted; programs without a header amended by ADR-0028, the layout by ADR-0029, project names by ADR-0030, branches by ADR-0032
- Date: 2026-11-25
- Deciders: Harald Lapp (owner)

## Context

ADR-0018 exports one lineage by name: one repository, one file, one commit per version. It was built to
show dates, origins and the conversion, and it says so: "a single file per repository is a thin prototype".
ADR-0006 defers the layout (one repository per project, or a monorepo) until real output can be compared.
Three plan items wait for it: projects as repositories, third-party code in a marked folder, and
applications that reference the library version they were found with.

What the first archive shows, measured on a copy of the real catalog:

- `kurator apps` found programs in 3 005 places, 752 with a `PROGRAM` header and 2 253 without. The places
  are copies of far fewer programs. Among the lineages (ADR-0005) whose file declares a program there are
  315, of which 53 have two or more versions, 19 three or more, and the longest has 11. Programs without a
  header are not in these numbers, because the catalog cannot tell them from units.
- 86% of the places are self-contained. Of the 543 unit references found only away from the program, 541
  have several versions to choose from. Which version a program used is therefore the main question of
  its history, and ADR-0019 already answers it for one snapshot: the version dated latest and not after the
  program.
- `kurator tidy libraries` proposes 100 libraries with 271 versions, units that two or more programs use.
  `GRIDLIB` has 15 versions and is used by 408 programs, `MWORDS` 13 versions and 245 programs.
- 1 068 lineages hold own, probably own or shared code, 113 of them with three or more versions.

Two facts decide the shape. A project is more than one file: a commit that changes only the program file
would hide the units it was built with. And a library is shared: copying `GRIDLIB` into 408 project
histories would repeat one history 408 times and lose the fact that it is one thing.

## Decision

**A project is a program lineage**

- A project history is built from one lineage whose newest file is a program. The name is the lineage name,
  or the project name the owner confirmed in the tidy archive (ADR-0021). Other lineages with the same name
  stay `variant-N` branches that share no history, as in ADR-0018.
- Programs without a header are projects once the owner names them. They are listed, not exported on a guess.

**A commit is a snapshot at one version of the program file**

- There is one commit per version of the program file, in the lineage order. Its tree is what ADR-0019 puts
  together for that version: the program, its units, includes and objects found by the same rules, the
  dependency versions chosen by date. A file that does not change between two commits is not changed in the
  second.
- Only text that ADR-0018 would export goes in: kinds that are source or includes, authorship `own`, `group`
  or `likely_own`, no damaged contents, no sensitive paths. Text is converted as in ADR-0018, and each commit
  names the hashes of the originals. Data files and binaries are not exported. The repository is for
  reading the history. Building stays with `restore` and the original bytes (ADR-0019).
- Dates, messages and identity follow ADR-0018. The message adds the list of changed files with their
  version numbers.
- Every commit carries `DEPENDENCIES.TXT`: for each unit, include and object used, its name, the hash of
  the version chosen, and how it is held: own library (with the library commit), third-party (not exported),
  standard unit, or missing. This is how an application references the library version it was found with.
  It stays complete for what is left out, so a reader sees what the program needed.

**A library is a repository of its own**

- A library as proposed by `tidy libraries` is exported like a lineage in ADR-0018, one commit per version,
  under its own name. A project does not copy it. `DEPENDENCIES.TXT` names the library and the commit that
  holds the version, which can be given because commit hashes are reproducible (ADR-0018).
- A unit used by only one program is not a library. It lies in the project and follows it.
- Libraries are written first, so that projects can name their commits.

**Layout**

- The first implementation writes one repository per project and per library. It is the layout that can be
  compared and corrected most cheaply, and it keeps every history readable alone.
- A monorepo is made from the same lists of commits and is not decided here (ADR-0006). The two layouts
  stay possible because the exporter builds the commits first and writes them second, and because the
  dependencies are names and hashes, not paths. In a monorepo a library becomes a folder, and the
  commits of all histories are merged in date order.
- Which layout is kept is decided on real output, before anything is published.

**Third-party code**

- It is not exported in the first step, as in ADR-0018, but `DEPENDENCIES.TXT` names it. A marked `vendor/`
  folder is added once the owner has confirmed placements as `Third-party` (ADR-0020), and only for those.

**Not decided yet**

- Whether a change to a unit between two versions of the program file should make a commit of its own. It
  would show more, and it needs dates for the units that are as reliable as the program's.
- The final layout, and the cut-over point at which development continues in the repositories (ADR-0006).
- Branches inside one lineage beyond the variants.
- Non-text files, if a repository should also be buildable.
- How headerless programs are recognised and named.

## Consequences

Positive:

- A project history shows what the program was built from at each version, and not one file.
- Libraries keep one history, referenced by hash. 408 programs do not repeat `GRIDLIB`.
- Nothing is invented: dependency versions follow ADR-0019, uncertain dates are marked as in ADR-0018, and
  what is left out is listed.
- Both layouts stay open, since commits are built before they are written.

Negative / costs:

- The snapshot rule means that a unit changed between two program versions shows up at the next program
  version, and may be dated later than it was written.
- Choosing a dependency by date can pick a version the program never saw. The file `DEPENDENCIES.TXT`
  records the choice, and the 541 ambiguous references show how often it matters.
- Correcting a library version, date or authorship changes the commit hashes of the library, and so every
  project that names them. All of them are rebuilt, as in ADR-0006.
- Repositories without data files and binaries cannot be built. The reader goes to `restore`.
- Headerless programs, three quarters of the places, wait for a naming step by the owner.

## Alternatives considered

- **Keep one file per repository.** It is the prototype, and it hides every dependency.
- **Copy each library into every project (vendoring).** Each project is complete alone, but one library
  history is repeated hundreds of times, and a correction touches all copies.
- **A monorepo first.** One history, but a single order of commits across unrelated projects needs dates
  that the catalog often does not have, and it fixes a choice that ADR-0006 left for real output.
- **Git submodules for libraries.** They tie a project to the library repository by commit, which is what
  `DEPENDENCIES.TXT` records, but they make a checkout need all repositories and a fixed location.
- **One commit per archive snapshot.** Rejected in ADR-0018: archives overlap and copy one another.
- **Group projects by shared file names.** Rejected in ADR-0018: it chains most archives into a few large
  groups.

## Related

- ADR-0005 (lineages supply the versions and their order)
- ADR-0006 (layout deferred until real output; this ADR starts with one repository per project and library)
- ADR-0010 (dates and estimates)
- ADR-0018 (the commit form, dates, identity and what is left out; this ADR extends it from one file to a
  snapshot)
- ADR-0019 (the snapshot and the date rule for dependency versions)
- ADR-0020, ADR-0021 (libraries, packages and the names the owner confirmed)
