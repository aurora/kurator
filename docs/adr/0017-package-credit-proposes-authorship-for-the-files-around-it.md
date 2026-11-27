# ADR-0017 — Package credit proposes authorship for the files around it

- Status: Accepted; the order of values amended by ADR-0031
- Date: 2026-11-07
- Deciders: Harald Lapp (owner)

## Context

Releases of the BBS and demo scene, and many old software packages, carry a small text file that credits the
package: `FILE_ID.DIZ`, `DESC.SDI`, `*.NFO`, `README`. It describes the whole archive or folder it sits in,
not itself. Today Kurator reads authorship only from the text of a file (ADR-0011, ADR-0015). The credit of
a package therefore never reaches the other files in it, and files that are not text (programs, images,
music, compiled units) get no authorship at all.

A rough count on the first archive: 496 archives and folders contain such a document, they hold 5 767
contents, and 4 962 of these have no clear proposal. These include 887 programs, 363 images and 306 music
files. An AI request per file (ADR-0015) would cost far more than reading the 383 credit documents once,
and it would not reach files that are not text.

A credit document is evidence for a package, and a package can mix its own files with someone else's. The
owner must see each file the evidence would cover, and a decision of the owner always wins (ADR-0004).

## Decision

**What counts as evidence**

- Only the **authorship markings of the owner** on a credit document count: `owner` and `author` annotations
  (ADR-0011), including accepted AI suggestions (ADR-0016). The heuristic marks in a text do not, because a
  thanks line or a quoted name would spread to every file.
- The value is derived as for any marking: the owner's names and groups, `own` before `group` before
  `third_party`. It is not stored, so changing the names changes the proposal.

**What is a credit document**

- A file whose name matches a list in `kurator.toml`, `[packages] credit_files`, with the names above as
  default, compared without regard to case. The list is the archive owner's, not code (ADR-0008).

**Scope**

- A credit document inside an archive covers **everything in its folder and below, within that archive**.
  For a document at the root of the archive, that is the whole archive.
- A credit document in a loose folder covers **only the files directly in that folder**. A folder is not a
  deliberate package, and a higher folder would reach unrelated files.
- The nearest scope wins: if a nested archive or a subfolder has a credit document of its own, the outer one
  does not reach into it.
- A content that sits in several places is in several scopes. If they disagree, it is a conflict.
- Two credit documents in one scope that disagree make a conflict, and neither is offered.

**What it produces**

- A **list per credit document**, in the style of the rules (ADR-0012): the proposed value, and every content
  it would cover with its kind and name, grouped by kind, each with a checkbox. The owner confirms the
  checked ones, or removes single contents, which are remembered as exceptions per document and content.
- Confirming makes a **decision** (ADR-0004) for each content, with a note that names the credit document.
  Nothing is decided without the owner's confirmation.
- Contents that already have a decision or a marking of their own, and the credit documents themselves, are
  left out. Contents of any kind can be covered, not only text.
- The list is derived from the catalog when it is shown. Only the owner's exceptions are stored, and they
  are human input like decisions.
- A confirmation does not trigger the question of ADR-0013: its evidence is the marking on the credit
  document, which the list shows.

**Asking the AI**

- `kurator ai suggest` asks about credit documents **first**, before other files, because one answer can
  cover many files. How the credit documents are told apart is the same list as above.

**Not decided yet**

- Whether a package credit should also show as a softer proposal in the review queue, before it is confirmed.
- How to treat a credit document that is itself a version of many (the same content in many archives): it
  is one document with many scopes, and the list shows all of them.
- Decisions for contents that are not part of any lineage need a place in the interface beyond this list.

## Consequences

Positive:

- One marking or one AI answer can settle dozens of files, including programs, images and music that no
  text rule reaches.
- Far fewer AI requests: the credit documents first, then only what is left.
- Each file's authorship carries its reason: the decision note names the credit document.

Negative / costs:

- An archive can mix own and foreign files, for example a program with a third-party library. A package
  credit is then wrong for some files, and only the owner's review catches it. A habit of confirming the
  whole list defeats the check.
- Folder and archive boundaries are a heuristic. A `README` at the top of a loose folder says little about
  a deeper tree, which is why the scope there is narrow.
- Confirming makes decisions, which are heavier than proposals and survive rebuilds. A wrong bulk
  confirmation needs removing decision by decision.
- Names of credit files differ between scenes and eras. The default list will miss some.
- The first archive's counts were taken with a crude pattern. The true numbers will differ.

## Alternatives considered

- **Show it as a proposal value in the catalog.** It would reuse the review queue, but it needs new proposal
  values such as "likely third_party", it would look as certain as a notice, and it would change the
  contradictions of ADR-0013.
- **Apply it automatically.** Fast, but a wrong credit would silently decide many files, against invariant 6.
- **Spread by folder proximity without a credit document.** The existing "likely own" spreading does this
  for own code. For others it is too weak: a neighbour says nothing about who wrote a file.
- **Ask the AI about every file in the package.** Costly, and it fails for files that are not text.
- **A wide scope, for example the whole tape or source tree.** More files covered, but unrelated content
  would be swept in.
- **Store the derived proposals.** They go stale when names, markings or documents change.

## Related

- ADR-0004 (decisions beat proposals, and are keyed by content hash)
- ADR-0008 (the list of credit files belongs to the archive's configuration)
- ADR-0011 (the markings that serve as evidence)
- ADR-0012 (the list with confirm and exceptions is the same pattern)
- ADR-0013 (a confirmation here does not ask for evidence again)
- ADR-0015, ADR-0016 (the AI finds the credit in a document; credit documents are asked about first)
