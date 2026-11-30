# Kurator: guide for contributors and coding agents

Kurator catalogues and curates messy personal archives: old software, source code, documents and
images, often inside nested archives. It records every file with its exact origin, proposes authorship
and version history, lets a human confirm, and will generate git repositories and a clean folder tree.

Read [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for status and next steps, and
[docs/adr/](docs/adr/README.md) before changing anything architectural.

## Commands

The unpack tools live in a Distrobox. `bin/kurator` runs the tool inside it.

```bash
scripts/setup-distrobox.sh
```

```bash
distrobox enter kurator -- python3 -I tests/test_kurator.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_review.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_dating.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_annotations.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_rules.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_gaps.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_filetypes.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_images.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_aigate.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_aiclient.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_aisuggest.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_aiexplain.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_packages.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_gitexport.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_projecthistory.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_monorepo.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_projectnames.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_relations.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_differences.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_buildability.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_restore.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_coverage.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_paths.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_tidy.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_tidywrite.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_tidypackages.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_tidylibraries.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_tidynames.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_ownerdata.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_encoding.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_names.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_tools.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_upgrade.py
```

```bash
distrobox enter kurator -- python3 -I tests/test_authorship.py
```

```bash
bin/kurator review
```

```bash
scripts/run-tests.sh
```

runs every test file (inside the box). CI (`.github/workflows/tests.yml`) does the same in a Fedora 44 container, after
`scripts/install-tools.sh`.

Add every new external tool to `scripts/install-tools.sh`, which `scripts/setup-distrobox.sh` and CI both run. It is
the only list of required tools. Name the tool and what it is for in `src/kurator/tools.py` too, so that a missing
one is reported clearly. `tests/test_tools.py` checks that the two agree.

## Layout

| Path | Responsibility |
|---|---|
| `src/kurator/archive.py` | Detect archive formats, run external unpack tools safely |
| `src/kurator/scan.py` | Ingest sources into the blob store and catalog |
| `src/kurator/salvage.py` | Recover what is possible from damaged archives |
| `src/kurator/classify.py` | Derive locations, kinds, authorship proposals, version lineages |
| `src/kurator/pascal.py` | Language-specific parsing |
| `src/kurator/similarity.py` | How much two source files have in common, line by line |
| `src/kurator/differences.py` | What differs between two files, told by rules: only the name, comments or texts, or which lines and routines |
| `src/kurator/relations.py` | Proposals of related lineages across names, derived by `classify` (ADR-0032) |
| `src/kurator/relationchoices.py` | The owner's word on two lineages: same history, branch, unrelated (ADR-0032) |
| `src/kurator/review_relations.py` | Review pages for related lineages: open proposals, choices, card on the lineage page; a mixin |
| `src/kurator/dating.py` | Year estimates from notices and dates in source files |
| `src/kurator/decisions.py` | Human decisions: store and apply |
| `src/kurator/ownerdata.py` | Everything the owner decided, named or confirmed, as one file and back, with strict checks (ADR-0004, ADR-0021) |
| `src/kurator/annotations.py` | Evidence the owner marks in a text, with its meaning (ADR-0011) |
| `src/kurator/rules.py` | Patterns from annotations, their hits and conflicts (ADR-0012) |
| `src/kurator/review_rules.py` | Review pages for rules, as a mixin of the server class |
| `src/kurator/filetypes.py` | Extension tables for kinds and languages, with the configured overrides (ADR-0014) |
| `src/kurator/aigate.py` | What may be sent to an AI provider, decided before any request (ADR-0015, ADR-0033) |
| `src/kurator/aisettings.py` | The `[ai]` section: providers, limits, checks on the settings |
| `src/kurator/aiclient.py` | One question to a provider over the OpenAI-style protocol, with the key from the environment |
| `src/kurator/aisuggest.py` | Prompt, quote check, and the run that stores AI suggestions (ADR-0015, ADR-0016) |
| `src/kurator/review_ai.py` | Review pages for AI suggestions: card, accept or dismiss, list; a mixin |
| `src/kurator/aiexplain.py` | The AI reading of what differs between two files: prompt, quote check, storage (ADR-0033) |
| `src/kurator/review_explain.py` | The button and the AI reading on a card of related lineages; a mixin |
| `src/kurator/packages.py` | Package credit: what a credit document would cover, conflicts, confirming (ADR-0017) |
| `src/kurator/review_projects.py` | Review card of a program lineage: name its project or exclude it; a mixin |
| `src/kurator/review_packages.py` | Review pages for package credit: documents, list per document, confirm and remove; a mixin |
| `src/kurator/gitexport.py` | Git repositories from lineages: one commit per version, written with fast-import (ADR-0018) |
| `src/kurator/projecthistory.py` | The history of a project: one commit per version of the program file, with the snapshot of `restore` (ADR-0027). Builds the list of commits, their trees and their dependencies, writes nothing |
| `src/kurator/projectnames.py` | Which lineages make up a project: names the owner gave and lineages they excluded (ADR-0030) |
| `src/kurator/projectwrite.py` | Writes the repositories of projects: libraries first, then each project with `DEPENDENCIES.TXT` naming the library commits (ADR-0027) |
| `src/kurator/monorepo.py` | Writes the same histories into one repository, a folder per history, merged by date (ADR-0029) |
| `src/kurator/buildability.py` | Report: where the units, includes and objects of each program are, and what is missing |
| `src/kurator/restore.py` | Restore an application folder with the original bytes and a manifest (ADR-0019) |
| `src/kurator/coverage.py` | Report: how far kinds, authorship and credit documents settle the catalog, and where the rest lies |
| `src/kurator/paths.py` | Logical paths: only `!/` opens an archive, so names with `!` stay what they are |
| `src/kurator/tidy.py` | Path rules for the tidy archive, their hits, placements the owner confirms (ADR-0020) |
| `src/kurator/tidywrite.py` | Writes the tidy tree with the original bytes and a manifest (ADR-0020) |
| `src/kurator/review_tidy.py` | Review pages for the tidy rules: list, hits per rule, confirm, remove, take back; a mixin. Holds the helpers the other tidy mixins share |
| `src/kurator/review_tidy_packages.py` | Review pages for proposals by package: list, one package, confirm, name and publisher; a mixin |
| `src/kurator/review_tidy_libraries.py` | Review pages for libraries: list, one library, confirm, name; a mixin |
| `src/kurator/review_tidy_publishers.py` | Review pages for the publishers: list with spellings, add, remove; a mixin |
| `src/kurator/tidypackages.py` | Proposals by package for the tidy archive: what a package holds, its publisher, confirming (ADR-0020) |
| `src/kurator/tidylibraries.py` | Libraries for the tidy archive: own units that several programs use, in numbered version folders (ADR-0020) |
| `src/kurator/textcodec.py` | The one place that turns bytes into text: encodings, rules, the owner's choice, the default (ADR-0022) |
| `src/kurator/reencode.py` | The owner changes how a content is read, and what follows: markings, analysis, lineages (ADR-0022) |
| `src/kurator/encodings.py` | Report: how texts are read, conflicts between rules, where UTF-8 is likely |
| `src/kurator/tools.py` | The external tools, what each is for, and the message when one is missing |
| `src/kurator/rawnames.py` | Raw bytes of names inside archives, from a listing under two encodings (ADR-0025) |
| `src/kurator/namecodec.py` | The one place that turns raw name bytes into a path: the owner's choice per archive, rules, default (ADR-0023) |
| `src/kurator/names.py` | Names report, raw bytes for older catalogs, the owner's choice for an archive |
| `src/kurator/review_names.py` | Review pages for the encoding of the names inside an archive: card, check, change; a mixin |
| `src/kurator/review_encoding.py` | Review pages for the encoding of a content: card, check, change, lost markings; a mixin |
| `src/kurator/tidynames.py` | Names the owner chose in the review: package, library, publisher of a package (ADR-0021) |
| `src/kurator/publishers.py` | The publisher list from configuration and catalog, and candidates from the owner's markings (ADR-0021) |
| `src/kurator/gaps.py` | Contents the catalog could not name, grouped by extension |
| `src/kurator/preview.py` | Render legacy formats safely; picks the converter for an image |
| `src/kurator/tga.py` | TGA images as PNG |
| `src/kurator/ilbm.py` | IFF images (ILBM, PBM) as PNG |
| `src/kurator/png.py` | Writes a PNG |
| `src/kurator/review.py` | Local web UI, put together: the routes (address to method), the `App` class made of the page mixins, `create_server` |
| `src/kurator/review_server.py` | The HTTP side of the UI: 127.0.0.1 only, host and origin checks, security headers, static files, images (ADR-0007) |
| `src/kurator/review_queries.py` | What the review pages read from the catalog: lineages with their state, members of one. No HTML |
| `src/kurator/review_parts.py` | HTML fragments that several review pages share: chips, dates, the list beside the preview pane, decision forms |
| `src/kurator/review_lineage.py` | Review pages for lineages: the queue and the page of one lineage; a mixin |
| `src/kurator/review_blob.py` | Review pages for one content: file page, preview pane, text with markings, comparison of two; a mixin |
| `src/kurator/review_browse.py` | Review pages that list files: search over all places, damaged files; a mixin |
| `src/kurator/review_decisions.py` | Review pages and actions for decisions: the evidence question, decisions without evidence, decide, date, split, merge; a mixin |
| `src/kurator/timeline.py` | Year filter and year bar for the UI lists |
| `src/kurator/report.py` | Markdown report |
| `src/kurator/db.py` | Schema and connections |
| `workspace/` | Catalog and blobs, never committed |
| `kurator.toml` | One person's settings, never committed |

## Working rules

### Commits

- Small, logical commits: one reason to change per commit. Separate refactoring from behaviour changes.
- Code, tests and docs for one change belong in the same commit.
- Every commit passes the tests.
- Message: an imperative subject of at most 72 characters; a body that explains why, if not obvious.
- Commit or push only when the owner asks for it.

### Modular source

- One module, one responsibility. If a description needs "and", split the module.
- Keep dependencies one-way: `archive` < `scan` < `salvage`, and `classify` < `report`, `review`. Inside the review UI:
  `review_queries` and `review_parts` < the page mixins (`review_lineage`, `review_blob`, ...) < `review`; the pages never
  import `review` or `review_server`. A new page is a method of a mixin plus one line in `PAGES` or `ACTIONS` in `review.py`.
- Do not put domain logic in the UI. Put it in a domain module, and let the UI call it.
- New languages and formats go in their own modules, like `pascal.py`.
- Prefer small functions. Match the surrounding code: naming, idiom and comment density.

### Keep the core generic

Nothing about one archive belongs in the code: no names, paths or tape labels. That goes in
`kurator.toml`. Test data uses invented names. Assume other people will run this on their archives,
with different eras, languages and encodings.

### Dependencies

The core and the web server use the Python standard library. A third-party package is allowed only when
`scripts/setup-distrobox.sh` installs it into the box, with a reason (ADR-0024). A package that reads
untrusted content needs a section in the ADR of the feature that uses it.

## Non-negotiable invariants

1. **Sources are read-only.** Never write to, rename or delete anything in a source.
2. **Provenance is never lost.** Every content keeps all its exact locations, including paths through
   nested archives.
3. **Archive content is untrusted.** Never execute it. Run tools with limits, in a fresh directory,
   and pass absolute paths. Do not follow symlinks. Run Python with `-I`.
4. **Everything shown in the browser is escaped.** The UI binds to 127.0.0.1 only and keeps its strict
   CSP, host check and same-origin check. Serve raw bytes only for allow-listed image types.
5. **Only a checksum proves integrity.** Length, or a tool's exit code, is not proof (see ADR-0003).
   Damaged content never counts as a version. Never invent missing data.
6. **Human decisions survive.** Derived tables can be rebuilt at any time; decisions cannot. Key them by
   content hash.
7. **Sensitive content stays local.** It must never reach an AI service or a published output.

## Verifying changes

- Add a test with every behaviour change and every bug fix, and watch it fail first where practical.
- **Test the web UI in a real browser.** Synthetic HTTP tests once missed that browsers send
  `Origin: null` under `no-referrer`, which broke all saving while every test passed.
- **Verify against real data, independently.** Check results with code other than the tool that
  produced them. Sample data missed a tool that silently dropped damaged files.
- When a check looks wrong, find the cause. Do not adjust the test until it passes.
- Report honestly what was not verified.

## Language

Code, identifiers, comments, documentation, commit messages and all user-facing text are in English.

## Decisions

Record architectural decisions as ADRs in `docs/adr/`. Accepted ADRs are immutable: to change one, add
a new ADR that supersedes it.
