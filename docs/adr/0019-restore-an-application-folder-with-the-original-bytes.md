# ADR-0019 — Restore an application folder with the original bytes

- Status: Accepted
- Date: 2026-11-17
- Deciders: Harald Lapp (owner)

## Context

The owner wants the old applications to build again with the old compilers, for example in a DOS emulator,
and not on a modern Pascal. Porting is a project of its own and outside Kurator.

The git export (ADR-0018) converts text to UTF-8 with LF line ends. That is good for reading and comparing,
and wrong for building: the old compiler reads bytes. A UTF-8 character in a string literal becomes two or
three characters in the program, and the DOS end-of-file mark and the line ends are part of what was
compiled.

The report `kurator apps` measured the first archive. 3 005 places were found where a program lay, and
86% of them are self-contained: every unit, include and object lies beside the program, in its archive, or
is a standard unit. Of the references found only away from the program, 541 of 543 have several versions
to choose from, mostly the lineage of one library, and 28 references find nothing. Units are found by their
file name, so a file named like a standard unit overrides it, as with the real compiler.

The catalog already is a deduplicated store (ADR-0001): each content once, by SHA-256, with all its
places. What is missing is the list of files that make up one application.

## Decision

**A snapshot is one place where a program was found**

- The program, and the files that its compiler would use, found the way `kurator apps` finds them: beside
  the program, in its archive, then among the standard units, and only then elsewhere.
- The dependencies are followed **transitively**: the units of a unit, and the includes and objects of
  all of them. Everything is looked up from the program's place, because one compiler run looks things up
  from one place.
- The other files in the program's own folder come along as **companions**, as found, because programs load
  data at run time. `--no-companions` leaves them out.

**Which version, when there are several**

- For a file found away from the program, the version is the one that is **dated latest and not after the
  program**. Dates are taken as they are known (ADR-0010). With no usable date, or if the dates leave several
  candidates, nothing is guessed: the file is listed as ambiguous, and `--choose NAME=hash` settles it.
- Compiled units (`.TPU` and similar) belong to one compiler version. If a snapshot would mix compiler
  versions, the manifest says so.

**What is written**

- **The original bytes**, taken from the blob store and checked against their SHA-256 before they are
  written. There is no conversion. A damaged content is never written and counts as missing (invariant 5).
- The layout follows the archive: files from the program's archive keep their path relative to the
  archive's root, and for a loose program the root is its folder. Files found elsewhere go into one flat
  folder, `_elsewhere/`, because their original place has no relation to this root.
- Path names come from archive content and are untrusted. They are checked so that nothing can leave the
  target folder, and nothing is made executable.
- The modification time of a file is set to its date where the catalog trusts it.
- A plain-text `MANIFEST.TXT` lists every file: path, SHA-256, and where it was found (beside the program,
  in the archive, elsewhere, compiled only). It starts with the gaps: missing units, includes and objects,
  ambiguous choices, mixed compiler versions.

**The command**

- `kurator restore NAME --out DIR`. NAME is a program's file name, its declared name or the start of a hash.
  If the program was found in several places, they are listed with their dates and `--place N` chooses.
- The target must not exist or must be empty. A restore never changes an existing folder.
- A dry run prints what would be written and what is missing, and writes nothing.
- With gaps, the folder is still written, the manifest says what is missing, and the exit code is not zero.
  Nothing is made up to fill a gap.
- Sensitive paths are allowed here, since the folder is local and neither goes to an AI nor is published.
  The manifest marks them.

**Not part of this decision**

- Calling the compiler, a batch file, or running it in an emulator. Compilers, paths and options differ
  between owners. The manifest is plain text so that a script can read it.
- Git. The git export stays the readable view (ADR-0018). Whether a repository holds snapshots, with
  original bytes and a display filter for diffs, is a separate decision and would replace the conversion
  there for that layout.
- The standard units of other compilers, and what to do about the 28 references that find nothing.

## Consequences

Positive:

- An application folder can be rebuilt byte for byte, and every file can be checked against its hash.
- The owner's idea of a deduplicated store with scripts that restore a build folder is what the blob store
  and the manifest are. The command replaces the script, and a script can still be generated from the
  manifest.
- No guessing: ambiguous versions and gaps are listed, and nothing is written that was not found.

Negative / costs:

- "Latest not after the program" depends on dates that are often file dates or only a year. The choice can
  be wrong by months or years, and the manifest shows which file date decided it.
- The transitive closure follows `uses`, `{$I}` and `{$L}`. Files that a program opens at run time, other
  than companions in its folder, are not found.
- A program that is the only thing in a large archive gets only its closure and its folder, not the rest of
  the archive. Other programs in the same archive need their own restore.
- A restore says nothing about whether the program builds. That needs the compiler.
- Files found elsewhere lose their original layout, and a compiler needs to be told where `_elsewhere/`
  is.

## Alternatives considered

- **Copy the whole archive.** Simple, but it takes unrelated programs along, and it misses units that were
  found away from the program.
- **One flat folder.** Two files with the same name from different folders would collide, and the layout
  of an IDE project would break.
- **Take the newest version of each unit.** Easy, and wrong for old programs, which were built against old
  versions.
- **Ask the owner for every version.** Exact, but 541 references would need a choice.
- **Restore only after a successful build in an emulator.** It would be the strongest proof, but it needs
  the compiler and an emulator in every setup, and it cannot be part of the core.
- **Convert to UTF-8 as in the git export.** Reads well, and the compiler would read it wrongly.
- **Shell scripts that copy from a store.** It works, but it repeats what the catalog knows, and it lacks
  the hash check.

## Related

- ADR-0001 (the content-addressed catalog is the store)
- ADR-0003 (only a checksum proves integrity; damaged content is never written)
- ADR-0005 (lineages give the versions to choose from)
- ADR-0008 (the standard units and the layout belong to the owner's setup)
- ADR-0010 (dates and how well they are known)
- ADR-0017 (a snapshot's scope is the same idea as a package's)
- ADR-0018 (the git export is the readable view; this is the buildable one)
