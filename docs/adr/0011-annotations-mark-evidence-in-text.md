# ADR-0011 — Annotations mark evidence in text

- Status: Accepted; how `owner` and `author` count amended by ADR-0031
- Date: 2026-11-05
- Deciders: Harald Lapp (owner)

## Context

ADR-0004 stores a decision per content hash: "this is third-party code", "author is X". The decision
says what the owner concluded, but not why. The reason is usually a few words in the file, such as
`(c) 1991 Borland International` or `by Hans Muster, public domain`. Automatic detection of third-party
code is the weakest part of the classification, and rules cannot improve from verdicts alone.

Marking the evidence in the text records the reason, and it gives later steps something to generalise
from: rules (ADR-0012), dating (ADR-0010) and, if ever, AI examples (ADR-0009).

## Decision

- An annotation marks a range of text in one content and gives it a meaning. Meanings: `owner`,
  `author`, `year`, `licence`, `origin` (where the code came from, such as a product or library).
- Marking is optional. A plain decision without annotation stays valid.
- Key an annotation by content hash plus character range. The content is immutable, so the range stays
  valid. Keep the marked text in the annotation, so it can be shown without reading the blob.
- Annotations are human decisions in the sense of ADR-0004: they survive rebuilds of derived tables.
- The UI creates an annotation by selecting text in the preview. The preview is escaped as before
  (invariant 4). The selection is sent as offsets, never as markup.
- An annotation can feed the effective value of its file: an `author` or `owner` annotation proposes
  that authorship, a `year` annotation acts as a human date for ADR-0010. The human still confirms.
- Not decided yet: whether ranges survive in preview formats that are converted (for example decoded
  from a legacy code page). First version: text files only, with the offsets of the decoded text.

## Consequences

Positive:

- The reason for a decision is visible later, and checkable by someone else.
- Evidence gets a structured form, so rules, dating and the export can use it.
- No new dependency: a table and a small piece of JavaScript.

Negative / costs:

- More effort per file than a single click. The benefit comes from ADR-0012, not from the annotation alone.
- The annotation holds archive text. The JSON export of ADR-0004 must not include it: only hash,
  range and meaning. The text can be recovered from the content if present.
- Offsets depend on how the text was decoded. A change of the decoding rules invalidates stored ranges,
  so the annotation must also keep a short context for relocation.
- The UI needs a selection tool that works with the existing CSP and escaping.

## Alternatives considered

- **Free-text notes only.** Already possible, but not machine-readable, so nothing can be derived.
- **Mark whole lines.** Simpler, but a line holds several things, such as a year, a name and a licence.
- **Store annotations in the derived tables.** They would be lost at the next rebuild, which breaks
  ADR-0004.
- **Let the tool guess the evidence line.** Possible as a suggestion, but it is what the rules do
  already, and it does not record the owner's reasoning.

## Related

- ADR-0004 (human decisions keyed by content hash)
- ADR-0010 (a `year` annotation acts as a human date)
- ADR-0012 (rules derived from annotations)
- ADR-0009 (annotations could later serve as AI examples; not decided here)
