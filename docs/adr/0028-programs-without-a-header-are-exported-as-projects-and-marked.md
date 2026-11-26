# ADR-0028 — Programs without a header are exported as projects, and marked

- Status: Accepted
- Date: 2026-11-26
- Deciders: Harald Lapp (owner)

## Context

ADR-0027 builds a project history from a program lineage, and says of programs without a header: "Programs
without a header are projects once the owner names them. They are listed, not exported on a guess." Its
reason was that the catalog cannot tell them from units.

The first implementation did not follow this. Like `kurator apps` and `restore`, it takes a Pascal file
without a `program`, `unit` or `library` declaration but with a `uses` clause for a program. All 772 program
names of the first archive were exported on a copy of its catalog:

- 509 projects had something to export. 409 of them have no header in any version.
- Of those 409, 403 end their newest version with `end.`, 406 contain a `begin`, and 408 start with the
  `uses` clause once comments are removed. The six without a final `end.` are fragments and truncated files,
  and one of them is C code under a `.PAS` name.
- One of them is also included by another file.
- They are small programs more often than not, but not only that: the median is 97 lines, 89 are under
  30 lines and 200 have 100 or more. 235 have a single commit.

A unit cannot lack its declaration, because the compiler needs `unit` to build one. What can look like a
headerless program is an include file or a fragment with a `uses` clause. The measurement shows this to be
rare. Pascal compilers of the Turbo family accept a program without the `program` line, so the missing line
says nothing about what the file is.

## Decision

This replaces the two sentences of ADR-0027 quoted above. Everything else in ADR-0027 stands.

- A file without a declaration but with a `uses` clause is a program. This is the rule that `kurator apps`,
  `restore` and the count of library users already apply.
- Which lineages are projects stays as ADR-0027 says: those whose newest file is a program, now including a
  program without a header.
- The name of the project is the lineage name, which comes from the file names. A name the owner confirmed
  takes its place, as in ADR-0027.
- The guess is marked. The commit message of a version without a header says so, in a line of its own:
  `Header: none (taken as a program because it has a uses clause)`. The dry run marks these versions too.
- Nothing is filtered by what the code looks like. A fragment is exported as it is, with the mark. The
  export does not check for a final `end.`, and it completes nothing.

## Consequences

Positive:

- About four of five project histories of the first archive exist without a naming step.
- One definition of a program for `apps`, `restore`, libraries and the export.
- A reader of a history sees where the catalog assumed a program.

Negative / costs:

- Some repositories hold a fragment or a file in another language, and are no program. Six of 409 in the
  first archive, found by the missing `end.`; one more file is also used as an include.
- Many are small experiments and make the list of projects long. The export does not sort them.
- Project names are file names and can be cryptic (`QX7`, `42`).
- A program without a header and without a `uses` clause is still not recognised.

## Alternatives considered

- **Follow ADR-0027 and wait for names.** It exports nothing doubtful, but it needs a naming step that does
  not exist, for some 400 names in the first archive, and the evidence says the doubt concerns very few.
- **Export a headerless program only if it ends with `end.`.** It removes the six cases, but it drops
  truncated versions of real programs and adds a second definition of a program.
- **A switch such as `--headerless`.** It leaves the question to every run. The mark in the commit already
  tells the reader, and the owner can export names one by one.
- **Put headerless programs in a folder or branch of their own.** The missing line is no property of the
  project, and a lineage can have versions with and without it.

## Not decided

- How the owner names or rejects a project, for example to hide experiments or to join variants.
- Programs without a header and without a `uses` clause.

## Related

- ADR-0027 (amended: programs without a header)
- ADR-0019 (the places where a program is found use the same rule)
- ADR-0018 (the form of the commit message that gains one line)
