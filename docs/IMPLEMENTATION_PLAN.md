# Implementation plan

Living document. Update it in the same commit as the work it describes. File and folder names quoted from the
first archive are invented stand-ins.

## Status

| Milestone | State |
|---|---|
| M0 Project foundations | In progress |
| M1 Catalog, unpacking, salvage | Done |
| M2 Review UI | Done, with open items below |
| M3 Git export | Next |
| M4 Curated folder structure | Planned |
| M5 AI assistance | Planned |
| M6 Ready for other people | Planned |

Reference run, a 544 MB DOS-era archive: 13,035 files, 25,822 locations including archive contents,
13,832 distinct contents, 680 archives unpacked, 6 of them damaged. Independent checksum verification of
10,346 files from RAR and ZIP archives found no unflagged problem.

## M0 Project foundations

- [x] Initialise the git repository.
- [ ] Record the existing work as small logical commits.
- [x] Choose a licence: MIT.
- [x] Add CI that runs the tests where the unpack tools are available: `.github/workflows/tests.yml`, `scripts/install-tools.sh`, `scripts/run-tests.sh`. The workflow ran on GitHub for `7d2b4b7` and passed (reported by the owner); the same steps also passed in a clean Fedora 44 container.
- [x] Translate code comments to English.
- [x] Translate CLI output and the report to English. `bericht.md` is now `report.md`.
- [x] Split `review.py` (951 lines) into the server (`review_server`), queries (`review_queries`), shared fragments (`review_parts`), page mixins (`review_lineage`, `review_blob`, `review_browse`, `review_decisions`) and the assembly with its route tables (`review`). Checked by comparing 74 addresses of the old and the new code byte for byte on a copy of the real catalog, and by clicking through a decision in a real browser.
- [x] The report takes its standard units from `[build] standard_units`, like restore and apps.

## M2 Review UI: open items

- [x] Fix: stopping the launcher left the server running inside the box, keeping the port busy. The review server now ends when the pipe from `distrobox enter` closes.
- [x] Click through split, merge, date and file search in a real browser. Done on a copy of the real catalog after the split of `review.py`: search with a year filter, setting a version date, splitting a version off and merging it back; the catalog held what the pages showed (one date, three pins, 2 344 lineages as before).
- [x] Annotation table and module (ADR-0011): `annotation`, `add_annotation`, `annotations_of`, `remove_annotation`.
- [x] Annotations in the review UI: select text in the preview, choose a meaning, list and remove. Checked in a browser.
- [x] `author`/`owner` markings propose authorship and replace the heuristic's owners for that file. `year`
  markings date the version, after a date set by hand and before the file date (source `marked`).
  After a marking changes, the UI updates that one content. A full `classify` gives the same result.
- [x] Show the marked evidence next to the proposal in the lineage view (card "Marked by you", one line per marking with the versions that hold it), and list files that have a marking (`/browse?marked=1`, linked from the queue). Checked in a browser on a copy of the real catalog: 25 marked contents, as counted in SQL.
- [x] Export and import annotations without the marked text. Import takes the text from the content and
  reports markings it had to skip (ADR-0004, ADR-0011).
- [x] Rules from annotations (ADR-0012): pattern with any-number marker, hit preview, bulk confirm and reject,
  exceptions, conflict list. Hits are suggestions; confirming creates annotations, which feed authorship and
  dating. Checked in a browser, except reject and restore (covered by tests).
- [x] Marking form above the text and sticky, so it stays in view on long files.
- [x] Ask for evidence when a decision differs from the proposal (ADR-0013). `[review] require_evidence`,
  on by default. Checked in a browser, except the final save (covered by tests).
- [x] `kurator gaps`: where detection runs out (unknown, text, backups, Pascal without a declaration), grouped by
  extension. On the real catalog, undeclared Pascal is mostly headerless programs starting with `USES`, and the
  unknown contents are mostly data formats, not source languages.
- [x] Extension tables move to `filetypes.py` and `kurator.toml` can extend them with `[kinds]` and
  `[languages]` (ADR-0014). Classification of the real catalog is unchanged by default (compared on a copy).
- [x] Text encoding per content (ADR-0022): `textcodec.py`, `[encoding]` rules, owner's choice, `kurator encodings`, re-anchoring and detaching of markings, strict git export, owner data export. Names inside archives: ADR-0023, ADR-0025.
- [x] List decisions that differ from the proposal and have no evidence: `kurator unproven` and the review page `/unproven`, linked from the queue. On the real catalog: 14 of 28 (counted again in SQL).
- [x] Export and import rules and their exceptions: done with the owner data export (ADR-0004, ADR-0021), `note_rules` and `rule_exceptions`; the exceptions find their rule by pattern and meaning, not by id.
- [x] An owner outranks an author, and the owner's name beside others is "Mixed names": open, shown as a conflict, not exported (ADR-0031).
- [x] Show how a lineage was decided: the state reads "Decided: Own" (or "mixed", or how many versions are decided and as what), and the button of the current decision is filled, in the queue, on the lineage page and per version. Checked in a browser on a copy of the real catalog, in light and dark.
- [ ] Search every content once per rules page. Fine for thousands of files; add a text index if it gets slow.
- [ ] Classify non-source content too, as needed by M4.
- [x] Preview TGA and IFF (ILBM, PBM) images (`tga.py`, `ilbm.py`). On the first archive all 18 such files show in the browser; the 12 IFF files are pixel for pixel what ffmpeg makes of them, 5 TGA files what Pillow makes of them, and the sixth differs by rounding the 5-bit colours only. Not converted: hold-and-modify images.
- [ ] Preview module music, if at all.

## M3 Git export

Generate repositories from the catalog, so they can be rebuilt at any time (ADR-0006).

- [x] Prototype (`kurator export-git NAME... --out DIR`, `--dry-run`; ADR-0018): one repository per lineage name,
  one commit per version, the lineage with most versions as `main` and the others as `variant-N`. Run on a copy
  of the real catalog for GRIDLIB (22 commits on main) and a second library (9); an independent script confirmed content,
  authorship, sensitive paths and origins for all 35 commits, and a second export gave the same commit hashes.
  Still to do: check the history by hand with the owner.
- [ ] (original) Prototype on two libraries with many versions. Check the history by hand with the owner.
- [x] One commit per version with the historical date, and the origin in the commit message.
- [x] Convert to UTF-8 and LF in repositories (decoded as cp437, a final Ctrl-Z dropped). Original bytes stay in
  the blob store, and each commit names their SHA-256. The encoding must become a setting per source (own ADR).
- [ ] Related lineages (ADR-0032): Kurator proposes pairs across names, the owner confirms, a branch becomes a git branch. In three stages:
  1. Done: a text backup beside a source file of the same stem counts as source of that language, if there is exactly one. On a copy of the first archive's catalog 18 contents became source, as a separate count predicted: 9 joined an existing history, 4 formed one together and 5 stand alone; the 47 other backups with such a neighbour are programs, not text. No other proposal changed.
  2. Done: `classify` proposes pairs across names (`relations.py`), the pages "Related" and a card on the lineage page show the evidence, and the owner chooses same history, branch (with the version it forked from) or unrelated (`relationchoices.py`, part of the owner data export). On a copy of the first archive's catalog: 997 proposals, 772 touching own code (60 renamed copies, 275 successors, 129 branches, 308 shared code); `classify` takes 13 s. A separate comparison of every pair found no proposal without the stated overlap. It found 411 further pairs that reach the thresholds only with lines that many files share; they are not proposed, since fewer than ten telling lines connect them. Checked in a browser. The differences of the selected proposal show beside the list (`/diff-preview`), `j` and `k` move through it, and after a choice the list returns to the same place. Each proposal says in words what differs, by rules (`differences.py`, no AI): of the 772 pairs touching own code, 19 differ only by name, 3 only in comments or quoted texts, 1 is too large to compare and 749 differ in lines, with the Pascal routines named. The routine names found agree with a separate header count in 2 344 of 2 346 Pascal contents; a page of 50 proposals now takes 0.4 to 0.6 s (0.15 s before). **Next: the owner judges proposals, so that the thresholds can be set.**
  3. Joined lineages and branches take effect: library and dependency lookup by content, then branches in both layouts.
- [x] On click, the AI says what changed between the two files of a proposal, each point with a checked quote (ADR-0033): `aiexplain.py`, the gate for a pair in `aigate.py`, table `ai_reading`, button and reading on the cards (`review_explain.py`). On the first archive's catalog, without sending anything, the gate holds back 14 of 752 pairs for a sensitive place and, with no size limit, 127 for personal data; 547 pass with the default limit of 12 000 characters. Checked in a browser on a copy with a stand-in provider on the same machine, whose log held only marked lines of the two files and no path. A page of 50 proposals takes 0.5 to 0.8 s with a provider set. **Not tried with a real provider; the prompt is to be tried on a sample first.**
- [ ] Place third-party code in a marked folder such as `vendor/`.
- [x] Report `kurator apps`: for every place a program was found, where its units, includes and objects lie
  (beside it, in its archive, in the same source, in another one, nowhere), with a configurable list of
  standard units (`[build] standard_units`). A unit is found by its file name, as the compiler does.
  On the real catalog: 3 005 places, 86% self-contained, 543 unit references found only elsewhere in the
  same source and 541 of them with several versions to choose from, 28 found nowhere. Checked with an
  independent recount that gave the same numbers.
- [x] `kurator restore NAME --out DIR` (ADR-0019): one place where a program was found, with its units, includes
  and objects followed from there, plus the other files of its folder, written with the original bytes and a
  MANIFEST.TXT. Versions found away from the program are chosen by date, never guessed; empty files are not
  versions. Restored one program from the real catalog: 56 files, every hash and the version choice rechecked by a
  separate script. A sample of 34 places was complete in 88% of the cases.
- [ ] Build a restored folder with the old compiler in an emulator (not part of Kurator; the manifest is the input).
- [x] Support both layouts: one repository per project, or a monorepo, chosen per export (ADR-0029, `--layout repos|mono`, `monorepo.py`). Both written from one catalog copy and compared by a separate script: 1 281 commits in 678 folders carry the same files, messages, dates and authors, 1 171 library references lead to their version, the order follows the merge rule, and the separate repositories have the same hashes as before. The common log goes back in date 8 times, as the histories keep their order.
  ADR-0027 (accepted) defines the unit: a snapshot per program version, libraries as repositories of their own, `DEPENDENCIES.TXT` in every commit. Step 1 is done: `kurator export-git NAME --project --dry-run` (`projecthistory.py`) lists one commit per program version with the changed files and the gaps. Checked on the real catalog for four programs; the file list of the last version of one of them equals `restore --no-companions`. Found on the way, and settled in the code: a project tree has no companions (else it is the whole folder, 135 files in one case), the program lies at the root under the name of its lineage (its versions were found under other names), and the snapshot comes from the place with the fewest gaps. Step 2 is done in the model: every commit knows its dependencies (own library with branch and version, third-party, not exported with the reason, standard, not found), a library is referred to and not copied into the tree, and the libraries come with their own history (`dependencies_text` is the content of `DEPENDENCIES.TXT`). Checked on one program: version 3 of 17 of its library MWORDS is the content beside the program file (recounted in SQL). Step 3 is done: `kurator export-git NAME... --project --out DIR` writes `DIR/libraries/LIB` first (once, however many projects use it) and `DIR/projects/NAME`, with `fast-import` (`projectwrite.py`). Every commit holds the tree and a `DEPENDENCIES.TXT` that names, for each library, the hash of the version and the commit that holds it. Names from archives are made safe part by part, an existing directory is never changed, and a failed write removes what it made. Checked on the real catalog for 12 projects with 25 libraries by a separate script (`git fsck --strict`, every named library commit exists and carries the named `Original-SHA256`, its text equals the original decoded again, all trees UTF-8 with LF only; 97 references, 0 bad), and two runs give the same commit hashes. All 772 program names were then exported (about 5 minutes): 509 projects and 93 libraries, 263 names with nothing to export (now reported and skipped instead of stopping the run), and the separate script found no problem in 602 repositories, 1 344 commits and 1 212 library references, with no sensitive content. The run showed three faults. Two are fixed: of names found equally often, a source file now wins, so only 3 projects keep a `.BAK` name (their backup name is the more common one, as ADR-0018 says) where 222 did before for want of a tie rule; and a library takes only the lineages that hold a unit, so no program is a branch of a library any more (in one case `main` was the program). A second full run: 509 projects, 93 libraries, 1 307 commits, 1 210 library references, no problem found. Programs without a `PROGRAM` header are exported and marked in the commit message and the dry run (ADR-0028, amending ADR-0027), and a lineage is a project only if its newest file is a program (the first code took any version). Third full run: 506 projects, 92 libraries, 1 300 commits, 1 202 library references; 740 project commits carry the mark, and a separate check found the mark on exactly the versions without a declaration. The commit message and the dry run name the version of each changed file in its lineage, as ADR-0027 asks; on a fourth full run a separate check confirmed all 1 059 numbers against the catalog. Names: on the page of a program lineage the owner names its project or excludes it (ADR-0030, `projectnames.py`); lineages with one name become one project, and the choices are part of the owner data export. Checked in a browser on a catalog copy, and the export of that copy changed exactly the projects concerned: the same commits under the new name, every other repository with the same hashes. Speed: the places of the catalog are read once per run instead of once per snapshot, so the full export takes 32 s instead of about 5 minutes, with the same commit hashes in all 598 repositories. Still open: `vendor/` (needs third-party placements the owner confirms) and unit-only commits.
- [x] Applications reference the library version they were found with: `DEPENDENCIES.TXT` (ADR-0027).
- [x] Exclude sensitive content and anything damaged, and third-party code and contents without authorship.
- [x] Mark commits with estimated dates, and do not present them as exact (ADR-0010). A year from a notice can fall
  before the exact date of the version before it (GRIDLIB versions 11 to 15): the order comes from the lineage,
  the dates stay as they are known.

## M4 Curated folder structure

- [x] Report `kurator coverage`: contents by kind and authorship, how many unknown ones lie in the scope of a credit
  document, where the others are, and which file names different contents share. On the real catalog: 10 268
  unknown (apart from 380 credit documents), 4 151 reachable through a credit document and 6 117 not; 796 places
  hold those 6 117, the biggest being a FreeDOS tree. Rechecked with an independent recount: same numbers.
- [x] Tidy archive, first slice (ADR-0020): rules by path in `[[tidy.rules]]`, their hits as proposals, `kurator tidy
  rules | confirm N | undo N | build --out DIR`, placements stored by content hash, and a tree written with the
  original bytes, `_Unsorted` for the rest, sensitive contents left out, a manifest. On a copy of the real catalog
  three rules placed 2 750 contents (63 of them sensitive and so left out) and the tree of 13 452 files was
  rechecked by a separate script: bytes, hashes, paths, no sensitive content.
- [x] Logical paths: only `!/` opens an archive, so a name such as `!FONTS.RAR` is not mistaken for one (`paths.py`).
  The first tidy run showed it with 642 false name collisions. `kurator apps` did not change. `kurator coverage` moved
  by 19 contents (4 170 reachable, 6 098 alone). The earlier independent recount had the same flaw, and was corrected.
- [x] Review pages for tidy rules (`review_tidy.py`): `/tidy` lists the rules with open, placed and removed counts,
  `/tidy-rule` shows the hits by kind with checkboxes and the path each would get; confirm, remove, restore and
  take back. Checked in a browser on a copy of the real catalog: 138 hits, 3 unchecked, 135 placed, then taken back.
- [x] Proposals by package (`tidypackages.py`, pages `/tidy-packages` and `/tidy-package`, `kurator tidy packages`): an
  archive or folder is a package; what it mostly holds and who wrote it propose a folder (own project, third-party
  under its publisher, music, graphics, documents). `[publishers]` joins spellings, `[tidy.categories]` changes the
  templates, and packages that would share a folder are told apart by the parts of their paths that differ. On the
  real catalog: 593 packages with a proposal (10 041 contents), 542 without (3 411). A separate classification of
  all 1 135 packages gave the same result, and no content is in two packages. Checked in a browser on a copy.
- [x] Libraries (`tidylibraries.py`, pages `/tidy-libraries` and `/tidy-library`, `kurator tidy libraries`): a unit that
  `[tidy] library_min_programs` (default 2) programs use is proposed as a library when it has own versions. Each
  version lies in a numbered folder (`Own/Libraries/GRIDLIB/07/GRIDLIB.PAS`) in the order of its lineage, a second
  lineage in `variant-N`, and the number does not change when another version is placed or removed. No project
  takes these versions along. On the real catalog: 100 libraries, 271 versions (the largest with 21, 19 and 15 versions).
  The same sets, counts and numbers came out of a separate recount. Checked in a browser on a copy.
- [x] Rename a proposed folder and build the publisher list (ADR-0021, `tidynames.py`, `publishers.py`): a package,
  a library or the publisher of one package can be named in the review. A name the owner chose is never changed
  by the rule that tells equal names apart, so two packages with one chosen name lie in one folder on purpose.
  `/tidy-publishers` lists the publishers (from `kurator.toml` and from the catalog) and the most common names in
  the owner's markings, cleaned of years, copyright signs and "by", without the owner's own names, each as a new
  publisher or a spelling. On the real catalog the 27 markings gave 6 candidates, counts rechecked with SQL.
  Adding one publisher on a copy moved 4 packages to `Third-party/<publisher>/...`.
- [x] Export and import of everything the owner decided, named or confirmed (`ownerdata.py`): decisions, dates, pins,
  markings, placements, names, publishers, exceptions and rules with their exceptions, in one file. An import checks
  every entry, skips and counts what is not valid, is idempotent, and ignores parts it does not know. On a copy of
  the real catalog 2 813 entries went out and into a second copy, and a separate SQL comparison found all
  eleven tables equal.
- [x] (superseded) Export and import rules and their exceptions: part of the item above.
- [ ] (original) Proposals by authorship, kind and package.
- [ ] (original) Rules by path for whole trees (for example everything below one folder is third-party system files), with
  a list to confirm, like the rules by text. The report suggests they would settle most of the 6 117.
- [ ] Configurable target categories, with defaults for own projects, libraries, third-party code,
  software, documents, letters, images, music and operating system files.
- [ ] Rule-based placement with proposals the owner confirms in the review UI.
- [ ] Each file once; the catalog keeps every original location.
- [ ] Rules for backups and compiled output.

## M5 AI assistance

Optional and only for what rules cannot settle (ADR-0009).

- [x] Enforce the sensitive-path gate in code before any request is possible, with tests (`aigate.py`,
  ADR-0015). `kurator ai plan` shows what would be sent and what is held back. No provider is connected yet.
- [x] Detect personal data inside files, too: e-mail, phone and postal addresses are held back. Names and
  birth dates are not detected. Checked against the real catalog with an independent script, which found
  a street address the first version missed.
- [x] Provider connection (`aisettings.py`, `aiclient.py`): OpenAI-style protocol over `urllib`, key from an
  environment variable, https required except on this machine, no redirects, size and time limits. Tested
  against a local stub server. `kurator ai check` sends one tiny question. Not yet tried against a real provider.
- [x] A busy provider (429, 5xx) is asked again up to three times, obeying `Retry-After`; `min_interval_seconds`
  keeps a pause between requests. Real providers have shown why: Mistral's free tier answered 429 at once,
  while Google AI Studio worked (`kurator ai check`).
- [x] A used-up quota (Google's `PerDay` quota, OpenAI's `insufficient_quota`, or a wait over a minute) stops a
  run at once with a clear message instead of retrying. The first real run on a free Google plan reached it
  after 37 answers (14 with verified quotes). The next run continues where this one stopped.
- [x] Suggestions for authorship (ADR-0015, ADR-0016): table `ai_suggestion`, prompt, quote check, run with
  limits and cache, `kurator ai suggest` (preview, then confirmation) and `kurator ai show`. Run end to end
  against a stub provider on a copy of the real catalog. Not run against a real provider yet.
- [x] "Ask AI about this file": a button beside a text, in the preview pane and on the file page. It asks once,
  after a confirmation that names the host and the number of characters; the gate applies, an asked file is
  not asked again, and the answer shows as a message plus the card. Checked in a browser against a stub
  provider on a copy of the real catalog. The request holds the server's write lock until it ends.
- [x] Accept or dismiss a suggestion in the review UI (`review_ai.py`): a card above the text with the
  derived value, reason and quotes (highlighted in the text), and a list at `/ai`. Accepting makes `author`
  markings and decides nothing. Checked in a browser on a copy of the real catalog with the first five real
  suggestions.
- [x] Package credit, domain part (ADR-0017): `packages.py` finds what each marked credit document would cover
  (archive, folder and nested archive rules, nearest scope wins), conflicts, confirming as decisions with a
  note, exceptions. `kurator ai suggest` asks credit documents first. With every credit document of the real
  catalog marked on a copy, 5 338 contents were covered in 0.2 s, the largest list 282.
- [x] Package credit, pages (`review_packages.py`): `/packages` with the documents and conflicts, `/package` with
  the list grouped by kind, checkboxes, confirm, remove and restore. Checked in a browser on a copy of the real
  catalog with every credit document marked as a test: 369 lists, and a confirmation made a decision with the
  note "package credit: READ.ME". The first real use is still to come.
- [ ] (original idea) Package credit: a credit document such as FILE_ID.DIZ proposes authorship for the files in its
  archive or folder, including non-text content. Needs its own ADR. A rough count: 496 archives and folders
  with such a document, 5 767 contents in them, 4 962 of those without a clear proposal.
- [x] Show the expected cost before a run (ADR-0015): `kurator ai suggest` prints the expected tokens, and the cost when the provider has `price_input_per_million` and `price_output_per_million` (never a price of our own). Tokens are guessed at 3 characters each and 100 output tokens per answer; the real bill counts. Checked by hand on the real catalog (50 requests: 31 273 + 5 000 tokens, 0.0231 USD at 0.5/1.5). Not shown on the review page for one file.
- [ ] Use cases: unclear authorship, project descriptions, ambiguous categories.
- [ ] Results are proposals only, never decisions.
- [ ] Support a local model for sensitive content.

## M6 Ready for other people

- [ ] Test with an archive from another era or platform: other encodings, formats and languages.
- [x] Make the text encoding configurable (ADR-0022). CP437 stays the default.
- [x] Names inside archives (ADR-0023, ADR-0025): raw name bytes from an `lsar` listing under two encodings, kept in the catalog, `[names]` rules and the owner's choice per archive, `kurator names`, review card, sensitive patterns matched under both readings. Existing catalogs: `kurator names --backfill`, then `kurator classify`. A choice classifies again by itself (about 9 s on the real catalog), so lineages and packages follow at once. Open: loose-file raw names need a rescan, case and separators.
- [ ] Encoding proposals from chardet in `kurator encodings` (ADR-0026, accepted): the thresholds need the test with a foreign archive.
- [ ] Language support as modules: C, assembler and BASIC are only partly handled.
- [ ] More containers: disk images (ADF, DSK, IMG), InstallShield `.Z`, and PKLITE or LZEXE packed programs.
- [x] A clear message when a tool is missing: `kurator check`, and a check before `scan`, `salvage`, `classify` and `export-git`.
- [ ] Installation beyond Distrobox: `scripts/install-tools.sh` covers Fedora only. Other distributions and macOS are open.
- [ ] Documentation for users, with screenshots that contain no private data. The text is there: [GUIDE.md](GUIDE.md); screenshots are missing.

## Known defects

- Fixed: opening a catalog of an earlier version dropped the places and lineages without a word, so a catalog looked empty until `classify` ran (it happened to the first archive's catalog). An upgrade now only adds columns, keeps every row, and the command line and the review pages say that `classify` is needed until it has run.
- Date of damaged files: two files of the first archive can show the extraction date instead of the original.
  They do not count as versions, so history is unaffected.
- Dates can differ by one hour between a direct file and its archived copy, due to time zones. Treat
  closely spaced versions with care.
- Not independently verified: self-extracting archives, ARJ, LHA and GZIP. Their results rest on the
  unpack tools' own checks.
- A truncated ZIP without a directory cannot reveal which files came after the cut.
- Authorship proposals are heuristics. "Probably own" only means "found next to, or related to, own code".

## Open questions

1. **Licence?** The tool calls external programs, including non-free `unrar`, but does not bundle them.
2. **Name?** Check that "Kurator" is available before publishing.
3. **Audience?** Enthusiasts running a CLI, or also non-technical users? This decides how far M6 goes.
4. **Legal note?** Users' archives may hold third-party and cracked software. Outputs stay local by
   default; what should the documentation say about publishing them?
