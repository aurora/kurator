# ADR-0022 — Text encoding is derived per content, from the owner's choice and rules

- Status: Accepted
- Date: 2026-11-19
- Deciders: Harald Lapp (owner)

## Context

Every text in Kurator is decoded as cp437. The call is spread over the code: `classify` (analysis and
lineage comparison), `scan` (names), `buildability` and `restore` (reading units and includes), `gitexport`
(conversion to UTF-8), the review previews and the diff. ADR-0014 and ADR-0018 name this as an assumption
that must become a setting, and ADR-0014 adds why it needs its own decision: annotation offsets refer to the
decoded text (ADR-0011), so changing the encoding after the owner marked evidence would shift them.

cp437 is right for the first archive, which is DOS-era. It is wrong for most other archives: Windows texts
are cp1252 or cp850, Amiga and Unix texts are latin-1, newer files are UTF-8, and Japanese or Russian
archives use multi-byte or other single-byte code pages. Even one archive mixes them: a tape holds DOS
sources next to a Windows installer text. So a setting per source is too coarse, and one global setting
is too coarse still.

What depends on the decoded text:

- **Analysis:** notices, authorship, years (ADR-0010), unit names, includes, the lines compared for lineages.
- **Annotations:** offsets, the marked text and its context (ADR-0011).
- **AI:** the head of a file is sent as text and its quotes are checked against it (ADR-0015, ADR-0016).
- **Output:** the git export writes UTF-8 (ADR-0018). A wrong encoding there writes wrong letters into a
  repository for good.

Nothing on disk changes with the encoding: the bytes, their hash and the blob store stay as they are
(invariant 2). The encoding is a way of reading.

## Decision

**One place decodes**

- A module `textcodec.py` is the only place that turns bytes of a content into text. Its function takes the
  bytes and the encoding. All current `decode("cp437")` calls for content go through it.
- The names `cp437`, `latin-1` and so on are Python codec names. A name is checked when the configuration
  is loaded or an owner's choice is stored: it must exist and be a text encoding. Anything else is an error,
  not a silent default.

**An encoding belongs to a content, and is derived**

The encoding of a content is the first of these that applies:

1. **The owner's choice** for this content, keyed by the content hash like every decision (ADR-0004).
2. **A rule** from `kurator.toml`: a pattern over the logical path, optionally limited to a source, and the
   encoding. The first matching rule in file order wins. The patterns are those of the tidy rules (ADR-0020).
3. **The default**, `[encoding] default`, which is `cp437` when nothing is set, so that existing catalogs
   and annotations stay valid.

```toml
[encoding]
default = "cp437"

[[encoding.rules]]
source = "laptop"          # optional
pattern = "WINDOWS/**"
encoding = "cp1252"
```

- A content with several places is decided by its places in the order of source and logical path: the first
  place that matches a rule decides. If matching places give different encodings, that is a **conflict**,
  listed in a report and in the review, like the conflicts of rules (ADR-0012). The first one still applies, so that
  results are stable.
- The result is stored in `blob.encoding`. It is derived data, rebuilt by `classify`. The owner's choices
  live in their own table and are part of the owner data export and import (ADR-0021).

**Kurator does not guess**

- Kurator never picks an encoding by itself. A report, `kurator encodings`, shows per source and folder how
  many texts hold bytes above 127, how many of those are valid UTF-8, and which encoding applies today. It
  proposes candidates. The owner turns a candidate into a rule or a choice.
- Valid UTF-8 with non-ASCII letters is a strong signal and is reported as such. Anything beyond it is
  not detected, because detection libraries are a dependency (ADR-0007) and guess wrong without telling.

**Annotations keep their encoding**

- An annotation stores the encoding its offsets were made under.
- When the encoding of a content changes, each annotation of it is **re-anchored**: its stored text, with its
  context before and after, is searched in the new decoding. Exactly one match gives the new offsets and the
  new encoding. No match, or several, **detaches** the annotation. A detached annotation is shown in the
  review with its old text, is not used for authorship, years or rules, and the owner removes it or marks the
  evidence again. Nothing is moved by guesswork (invariant 6).
- Markings that drive authorship and dates are derived again after re-anchoring, as after any change.

**Decoding that fails**

- Reading for analysis and preview replaces undecodable bytes, so that one bad byte does not hide a file.
- The **git export** decodes strictly. A version whose bytes are not valid in its encoding is not written, and
  the dry run and the manifest list it with the encoding (invariants 2 and 5). It is never exported with
  replacement characters.
- The DOS screen and ANSI preview (`preview.py`) keeps cp437 glyphs for the control range. That is the look of
  a DOS screen, not an encoding of text, and is not affected.

**In the review**

- The text preview shows the encoding that applies and why: owner's choice, rule number or default.
- The owner can switch it for the content from a list of the encodings in use plus a free field. The change
  shows how many annotations would be re-anchored or detached and asks for confirmation before it is stored.
- A rule made in the review shows its hits and conflicts before it is saved, as the path rules do.

**Not decided yet**

- Names inside archives (ZIP and RAR entry names, `scan._clean_name`, `salvage`). They are decoded by the
  tools or by a fixed rule and need their own decision, because they decide the logical path and so the key
  of every rule in this ADR.
- Encodings with a BOM or fixed width (UTF-16): whether a BOM is honoured without a rule.
- Line-end handling in the offsets of multi-byte texts, until the first real archive uses one.
- Shipping ready-made profiles for platforms or eras (also open in ADR-0014).

## Consequences

Positive:

- Mixed archives work: a rule settles a folder, a choice settles one file.
- The first archive keeps its results. The default is cp437, and cp437 to cp437 changes nothing.
- No annotation is silently moved, and no letter is silently invented in a repository.
- The decoding lives in one module, so the next encoding question is a change in one place.
- The owner's choices travel with the owner data export (ADR-0021).

Negative / costs:

- Every consumer of text must ask for the encoding of the content, so about ten call sites change, and
  `classify` needs the places of a content before it can decode. The order of steps in `classify` changes.
- Changing a rule can change the analysis of thousands of contents, and with it authorship and lineages.
  The review must show the effect first, and it is only as good as that summary.
- Detached annotations are work for the owner. Single-byte to single-byte changes keep the offsets but
  change the text, so a re-anchored annotation may still not match what the owner meant.
- Without detection the owner must find the encodings. The report helps, but it does not decide.
- A content with places that disagree has one encoding, and it may be wrong for some places.

## Alternatives considered

- **One global setting.** Simple, and wrong for mixed archives. It would still need this ADR for the offsets.
- **A setting per source only.** The first idea in ADR-0014. A tape or drive mixes platforms, and the
  places of one content may lie in two sources.
- **Automatic detection with a library.** Needs a dependency (ADR-0007) and guesses silently. Short DOS texts
  are indistinguishable between several code pages. A report that proposes is as far as Kurator goes.
- **Convert texts to UTF-8 in the blob store.** Changes the bytes and the hash, and loses the original
  (invariants 2 and 3). Rejected.
- **Offsets in bytes instead of characters.** Annotations would not depend on the encoding. But the review,
  the AI quote check and the highlight work on characters, so every one of them would convert at the edge.
  For single-byte encodings the two are equal, and only multi-byte texts gain. Revisit if multi-byte archives
  become common.
- **Treat everything as latin-1.** Offsets stay stable, but German umlauts and box drawing come out wrong
  for DOS text.
- **Encoding stored per annotation only.** Does not help analysis, AI or export, which need the encoding too.

## Related

- ADR-0004 (the owner's choice is a decision keyed by content hash)
- ADR-0007 (no detection library without an ADR)
- ADR-0008 (encodings and rules are the owner's configuration)
- ADR-0010 (years come from decoded notices)
- ADR-0011 (offsets refer to the decoded text, which this ADR makes selectable)
- ADR-0012 (conflicts between rules are listed)
- ADR-0014 (named the missing decision)
- ADR-0015, ADR-0016 (AI quotes are checked against the decoded text)
- ADR-0018 (git export converts to UTF-8, and named the missing setting)
- ADR-0020 (patterns over logical paths)
- ADR-0021 (owner data export and import)
