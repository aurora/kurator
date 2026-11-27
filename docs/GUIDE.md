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

Run `classify` again after changing settings. `bin/kurator report` writes an overview to
`workspace/report/report.md`.

## 3. Review authorship

```bash
bin/kurator review
```

Open <http://127.0.0.1:8737/>. The start page lists **lineages**: versions of one source file, grouped by
name and similar content. Versions that merely share a name end up in separate lineages.

### Where a proposal comes from

1. Notices in the file, such as copyright lines or "written by". A name of yours proposes `own`, a group
   name `group`, any other name `third_party`.
2. Your markings in the file (see below). They replace what the notices say for that file.
3. Neighbourhood: source code without a proposal that lies beside your own code, or shares a lineage with
   it, becomes `probably own`.

### The states of a lineage

| State | Meaning |
|---|---|
| Conflict | Open versions point to you or your group, and to someone else. |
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

At present `owner` and `author` act alike: if any marked name is yours, the proposal is `own`; otherwise a
group name gives `group`; otherwise `third_party`. So a file with a company as owner and you as author is
proposed as yours. Check such files, and decide them yourself if the rights are not yours.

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
