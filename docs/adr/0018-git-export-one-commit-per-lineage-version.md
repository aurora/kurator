# ADR-0018 — Git export: one commit per lineage version

- Status: Accepted; branches amended by ADR-0032
- Date: 2026-11-08
- Deciders: Harald Lapp (owner)

## Context

ADR-0006 makes git repositories generated output and defers the layout. The plan asks for a prototype on
two libraries with many versions, checked by hand with the owner. What is missing is a definition of what a
repository and a commit are, so that the output is reproducible and honest about what is known.

What the catalog has, measured on the first archive: 2 344 lineages (ADR-0005), 133 of them with three or
more versions, the largest with 28. Many versions have only a file date, some have a year from a notice
(ADR-0010), and some have no date at all, only a position in the order. A lineage is one file's history. A
"library" or "project" of several files is not a unit of the catalog: archives that share files overlap, and
clustering them by shared names chains most of them into a few large groups (36 archives with 362 names in
the largest). Grouping files into projects needs the owner's judgement and is not decided here.

## Decision

**What is exported**

- A repository is built from **lineages the owner chooses by name**, for example `GRIDLIB`. A name can have
  several lineages with different content (ADR-0005). The one with the most versions to export is branch
  `main`, the others are `variant-1`, `variant-2` and so on, by size and then by lineage number. They share
  no history. (The first version of this text made the first lineage `main`. On the first archive that was
  a two-version backup file, and the real history of 22 versions would have been a variant.)
- Grouping several lineages into one project, and a monorepo, are not part of the prototype. The code
  builds a list of commits and writes it separately, so another layout can reuse the list.

**What a commit is**

- One commit per version, in the order of the lineage. Each commit changes the one file of that lineage, and
  nothing else. The file is named as the lineage's most common name.
- The text is converted to UTF-8 with LF line ends, as the plan says. The input is decoded as cp437, the
  same as the preview, and a trailing end-of-file character (Ctrl-Z) is dropped. The original bytes stay
  in the blob store. The commit message gives the SHA-256 of the original, so the conversion can be checked.
- The commit message is fixed in form: a subject with the file name and the version number, then the origin
  (up to five exact locations, and the count of the others), the date and how it is known, the authorship
  and whether the owner confirmed it, the hash of the original, and a trailer `Generated-by: kurator`.

**Dates**

- A version with a date the catalog trusts (ADR-0010) gets that timestamp, in UTC.
- A version with a year only (from a notice or a marking) gets January 1st of that year, and the message
  says it is an estimate.
- A version with no trusted date gets the date of the commit before it, and the message says the date is
  unknown. If it is the first version, it gets 1980-01-01, the start of the DOS file clock, and says so.
- Dates are never invented to look exact. The message always says how the date is known.

**What is left out**

- Contents whose authorship is `third_party` or not set, damaged contents, and any content with a location
  matching a sensitive path pattern (invariant 7: a repository is a published output). Contents with
  authorship `own`, `group` or `likely_own` are exported, and `likely_own` is marked as not confirmed.
- The export reports how many versions were left out and why. Third-party code in a `vendor/` folder is a
  later step.

**Identity**

- The author and committer of every commit are one identity from `kurator.toml`, `[export] author`
  (`Name <address>`). Without it the export refuses to run and says what to set. The address is the
  owner's choice, since a repository may be published.

**How it is written**

- With `git fast-import` and explicit timestamps, so the same catalog gives the same commit hashes. Git is
  an external tool and is added to the list of required tools.
- The target must not exist or must be empty. An export never changes an existing repository.
- A dry run prints the commits, the dates and what is left out, and writes nothing.

**Not decided yet**

- Which lineages are projects, how a project's files are grouped, and the monorepo layout.
- How an application references the library version it was found with.
- The text encoding. cp437 is an assumption for DOS-era text and must become a setting per source, which
  needs its own ADR (ADR-0014). Annotation offsets (ADR-0011) refer to the same decoding.
- Detecting parallel branches inside one lineage beyond the variants above.

## Consequences

Positive:

- The history can be checked by hand: each commit is one version, with its origin and the hash of the
  original.
- The output is reproducible. A correction in the review changes the commits after it, and a rebuild
  shows the difference.
- The uncertainty stays visible: estimates and unknown dates are said in the message, and `likely_own` is
  not presented as confirmed.

Negative / costs:

- A single file per repository is a thin prototype. It shows commits and dates but not what a real
  library history looks like.
- Versions with an unknown date are placed after the previous one, so the date can be wrong by years. The
  message says so, and a viewer that sorts by date will show them in a group.
- The decoding as cp437 can garble text from other platforms, and the conversion is lossy for bytes that
  are not text. The original hash is the way back.
- Changing any version, date or authorship changes later commit hashes, as ADR-0006 already says.

## Alternatives considered

- **One commit per archive snapshot.** It mirrors how releases were made, but the archives overlap and
  contain copies of one another, so a history of snapshots would be a tangle that needs the owner's
  grouping first.
- **Group files into projects automatically.** Clustering by shared file names chains most archives into
  a few large groups. It would produce repositories nobody asked for.
- **A working tree with `git commit` calls.** Simpler to write, but slow, and commit dates and hashes
  are harder to keep reproducible.
- **Spread the unknown dates evenly between known neighbours.** It looks tidy, and it invents dates.
- **Export `likely_own` only after confirmation.** Safer, but most own code is still `likely_own`, so the
  prototype would have little to show. The message marks it instead.

## Related

- ADR-0003 (original bytes and checksums are the proof)
- ADR-0004 (decisions determine authorship, and so what is exported)
- ADR-0005 (lineages supply the versions and their order)
- ADR-0006 (repositories are generated; the layout is deferred)
- ADR-0010 (estimated dates are marked as estimates)
- ADR-0011, ADR-0014 (offsets and encoding depend on the decoded text)
