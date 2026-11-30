# Guide

How to work with Kurator, from a pile of old files to confirmed authorship and generated output. Setup is
in the [README](../README.md). Run the commands from the project directory.

## The idea

Kurator keeps three things apart:

- **The catalog** holds every file it found, with every place it was found in. It is built from your
  sources, which are only read.
- **Proposals** are what Kurator derives: who wrote a file, which files are versions of one another, and
  when. They are recalculated at any time.
- **Your input** is what you decide, mark and name. It is stored by file content, survives every
  recalculation, and always wins over a proposal.

Everything Kurator generates (reports, git repositories, folder trees) comes from these and can be built
again.

## 1. Describe your archive

Copy `kurator.example.toml` to `kurator.toml`. Fill in at least:

| Setting | Why |
|---|---|
| `[identity] names` | Your names and handles. In a copyright line or similar notice, or in a marking, they propose that a file is yours. |
| `[identity] groups` | Groups you were part of. They propose shared work. |
| `[sensitive] path_patterns` | Places with private files. They are never sent to an AI service and never put into a git repository. |
| `[export] author` | The identity of the commits in generated repositories. It may become public. |

## 2. Build the catalog

```bash
bin/kurator scan NAME=/path/to/source
```

```bash
bin/kurator classify
```

`NAME` is your label for the source. `scan` unpacks archives inside archives and can be interrupted and
resumed. Damaged files are salvaged as far as possible and flagged; only a checksum counts as proof that a
file is intact.

A backup such as `X.BAK` counts as a version if it is source code: either its text shows it, or a source file `X`
of one language lies beside it.

Run `classify` again after changing settings. `bin/kurator report` writes an overview to
`workspace/report/report.md`.

## 3. Review authorship

```bash
bin/kurator review
```

Open <http://127.0.0.1:8737/>. The start page lists **lineages**: versions of one source file, grouped by
name and similar content. Versions that merely share a name end up in separate lineages.

### Where a proposal comes from

1. Notices in the file, such as copyright lines or "written by".
2. Your markings in the file (see below). They replace what the notices say for that file.
3. Neighbourhood: source code without a proposal that lies beside your own code, or shares a lineage with
   it, becomes `probably own`.

Names found in notices or markings give the proposal:

| They name | Proposal |
|---|---|
| only you | `own` |
| only a group of yours, or you and a group | `group` (**Shared**) |
| only others | `third_party` |
| you or your group, and also others | `mixed` (**Mixed names**): open until you decide, and not exported |

A notice may count a line as someone else's although it is yours or names nobody, for example an unknown
spelling of your name. Add the spelling to `[identity] names`, mark the text, or decide the file.

### The states of a lineage

| State | Meaning |
|---|---|
| Conflict | Open versions point to you or your group, and to someone else, in one file or across versions. |
| Probably own | Found beside or related to your code, with no notice of its own. |
| Group | A group of yours is named. The buttons call this **Shared**. |
| Unknown | Nothing points anywhere. |
| Own per notice | A notice or marking names you. |
| Third-party per notice | A notice or marking names someone else. |
| Decided | You decided every version. The state says how, or `mixed`. |

**To review** collects Conflict, Probably own, Group and Unknown. The two "per notice" states have tabs of
their own.

### Decide

**Own**, **Shared** and **Third-party** decide a whole lineage, from the list or from its page. A single
version can be decided under "Edit this version". The current decision is the filled button. Click another
button to change it, or undo it.

If your decision differs from the proposal, Kurator asks for evidence: mark the text that shows why, or
decide without it. `bin/kurator unproven` and the page "Decisions without evidence" list those. The setting
`[review] require_evidence` turns the question off.

> **Note:** "Probably own" files are included in git exports even if you never confirmed them. Decide the
> ones that matter before you publish anything.

Keys on a lineage page: `o` own, `s` shared, `t` third-party, `n` next open lineage. In lists, `j` and `k` move.

## 4. Mark evidence

Select text in a file, choose a meaning and press **Mark selection** (key `a` jumps to the form).

| Meaning | Mark this | Effect |
|---|---|---|
| `owner` | who holds the rights, for example a company | proposes authorship |
| `author` | who wrote it | proposes authorship |
| `origin` | where the code came from, such as a product or library | evidence; suggests publisher names |
| `licence` | terms of use | evidence |
| `year` | a year the file was written | dates the version |

If only one of owner and author is named, mark that one.

An owner outranks an author: if a file has an `owner` marking, only the owners count, and otherwise the
authors. So a company marked as owner makes the file third-party code, even if you wrote it. One marking
that names you and someone else counts as yours, so mark each name on its own.

### Rules: the same evidence in many files

**Make rule** beside a marking searches other files for the same text, optionally with any number in it,
such as a year. A rule only suggests. Open it, check the hits, and confirm those that are right: each gets a
marking.

### Package credit: one document for many files

A release often names its author once, in a file such as `FILE_ID.DIZ`. Mark the name there. The page
**Packages** then lists the files that document would cover. Check the list and confirm: this makes
decisions, with a note naming the document. The file names that count are set in
`[packages] credit_files`.

## 5. Versions and dates

On a lineage page you can compare neighbouring versions, **split off** a version that does not belong, and
**merge** another lineage of the same name.

A version is dated by the first of these that exists: a date you set, a year you marked, the file date, a
year from a notice. A `~` marks an estimated year, and an unclear date is shown as such.

### Related lineages

Versions are sometimes kept apart by name, such as a unit `CONTROLS` and later `CONTROLS2`. `classify` proposes
pairs of lineages with different names that share much code, on the page **Related** and at the foot of each
lineage page. A proposal shows how much is shared, the dates, which programs use either name, a line on what differs,
and a link to compare the most alike versions. It suggests one of four kinds:

On a wide screen the differences of the selected proposal appear beside the list: click a proposal, or move
with `j` and `k`. After a choice the list stays where you were. With an AI provider you can also
[ask what changed](#ask-what-changed).

| Suggestion | Meaning |
|---|---|
| renamed copy | almost the same file under two names |
| successor | the later one grew out of the earlier and took its place |
| branch | one grew out of the other, and both were in use or changed in the same period |
| shared code only | some code is common, nothing more is claimed |

The line on what differs is worked out by rules from the two most alike versions; no AI is asked. It says
**Only the name differs**, **Only comments differ**, **Only comments and quoted texts differ**, or how many
lines each side has of its own. Blanks, case and the two names themselves count as no difference, so the
numbers can be smaller than in the shown differences. For Pascal it also names the routines that changed or
exist on one side only. Compiler directives count as code. Treat the routine names as a pointer: in broken
files, or where `{$IFDEF}` splits a block, they can be wrong.

For a renamed copy, ask whether the older name got newer versions after the other appeared. If not, the new
name took over: **Same history**. If both went on, or both are used, it is a branch of the older one.

The suggestions follow simple rules and can be wrong. You choose **Same history**, **branched from** (in either
direction, then the version it started from) or **Unrelated**, and can take it back. **Relate another** finds a
lineage that was not proposed. For now your choices are only stored: they do not yet change histories or
exports.

## 6. When text or names look wrong

Old files use old code pages. The default is CP437 (DOS). Check and change the reading of one file above its
text, or set rules in `[encoding]`; `bin/kurator encodings` proposes them. Names inside archives are handled
the same way, with `bin/kurator names` and `[names]`.

## 7. AI suggestions (optional)

With a provider in `[ai]`, Kurator can ask who wrote a file. A suggestion must quote the file, the quote is
checked, and nothing counts until you accept it.

```bash
bin/kurator ai plan
```

shows what would be sent and what is held back; `ai check` tests the provider, `ai suggest` asks after a
confirmation, and `ai show` lists open suggestions. Only the start of a file is sent, without its name or
path. Sensitive places and files with detected personal data are held back. Names and birth dates inside a
file are not detected, so a local model is the safer choice.

### Ask what changed

On a card under **Related**, on the foot of a lineage page and in the search there, **Ask AI what changed** asks
about the two versions the card compares. A confirmation first names the host, the amount of text and, with
configured prices, the expected cost. One click is one question; nothing is asked on its own.

Sent are the differing lines with three lines around them, from anywhere in the two files, third-party code
included, without file names or paths. Nothing is sent, and the card says why, if either file lies in a
sensitive place, if the lines look like personal data, or if the difference is longer than
`[ai] max_diff_characters` (12000). A pair that differs only in its name has no button.

The answer is a short list of changes, each with a quoted line. Kurator shows a change only if its quote is in
a line that really differs. **That checks the quote, not the sentence**: read the difference beside it before
you rely on it. A reading is stored, so nothing is asked twice, and **Dismiss** hides it. It changes no choice,
proposal or decision and appears in no export.

## 8. Produce output

Each command refuses to change a folder that already holds something. Most have `--dry-run`.

### Git repositories

One repository per name, with one commit per version of that file:

```bash
bin/kurator export-git NAME --out export
```

A program with the units, includes and objects it used, one commit per version of the program, and its
libraries as repositories of their own:

```bash
bin/kurator export-git NAME --project --out export/projects-first-try
```

Only source text marked `own`, `group` or `probably own` goes in, converted to UTF-8. Third-party code,
sensitive places, damaged files and files without authorship are left out. `DEPENDENCIES.TXT` in each project
commit names what is not in the repository. The repositories are for reading the history; to build a program,
restore it.

Give several names at once to write libraries they share only once. If you prefer one repository for
everything, choose the monorepo:

```bash
bin/kurator export-git NAME --project --layout mono --out export/mono-first-try
```

It writes `monorepo` below the folder, with `libraries/NAME/main` and `projects/NAME/main`, variants beside
`main`, and one common history in date order. A history keeps the order of its versions, so the dates of the
common log are not always ascending. Which layout suits you better can be decided for each export.

#### Name or leave out a project

A project is called like its lineage. On the page of a program lineage you can give it a name of your own, or
choose **Do not export**, for example for a test program. **Take back** undoes either.

Lineages with the same name become one project, whatever they were called before: the longest is `main`, the
others `variant-1` and so on. Export such a project by its new name:

```bash
bin/kurator export-git "My Project" --project --out export/named
```

The choice belongs to the versions the lineage has when you make it, so it survives `classify`. If you merge
lineages with different choices, the page shows them and the project is left out until you choose again.
Excluding a project does not affect libraries, `restore` or the tidy archive.

`bin/kurator apps` reports which programs have all their parts.

### Restore a program

```bash
bin/kurator restore NAME --out restored/name
```

writes one program as it was found, with the original bytes and a manifest. If it was found in several places,
choose with `--place N`. This folder is for your own use: it is **not** filtered for sensitive or third-party
files.

### A tidy folder tree

The pages under **Tidy** propose where contents belong: by rules from `[[tidy.rules]]`, by package, and as
libraries. Confirm what is right, then write the tree:

```bash
bin/kurator tidy build --out tidy
```

Sensitive contents are left out unless you pass `--include-private`.

## Keep your work safe

```bash
bin/kurator decisions export decisions.json
```

saves everything you decided, marked, named and confirmed; `decisions import` brings it back, also into a
rebuilt catalog. The file holds names, paths and notes: treat it as private.

`workspace/` contains all unpacked content, including private files. Never publish it. After an update of
Kurator, run `classify` if a command or page asks for it.
