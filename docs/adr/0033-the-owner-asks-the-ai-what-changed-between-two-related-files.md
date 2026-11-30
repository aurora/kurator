# ADR-0033 — The owner asks the AI what changed between two related files

- Status: Accepted
- Date: 2026-11-29
- Deciders: Harald Lapp (owner)

## Context

ADR-0032 proposes pairs of related lineages, and the owner judges them. Each proposal now says by rules what
differs between the two most alike versions: only the name, only comments or quoted texts, or which lines and
Pascal routines. That answers whether a file was only renamed. It does not answer what a change does. The
owner often finds a corrected error or another step of the work in a difference, no longer knows what it was
for, and asked whether AI could help.

Measured on the catalog of the first archive, without sending anything, for the 772 proposals touching own
code:

- 19 differ only by name, 1 is too large to compare. 752 are left to ask about.
- Of those, 14 have a file in a sensitive place, and 127 more show what looks like personal data in the
  lines that differ or surround them. 34 further pairs have such data only elsewhere in a file.
- For the 611 others, the differences with three lines around them are about 4 000 characters in the
  median, 12 600 or less in nine of ten, and about 80 000 at most. 546 are at most 12 000 characters, 2.2
  million characters together.

ADR-0015 settles one question, who wrote a file, and sends only the start of that file. ADR-0016 lets the
model do no more than find quotes, and Kurator derives the value. What a change does cannot be derived from
quotes. It is the model's reading.

## Decision

**One pair, asked on demand**

- A proposal card offers **Ask AI what changed**, on the list, the lineage page and the search, if a
  provider is set and the two files differ in more than their names. It asks about the two versions that the
  card compares.
- One click sends one request. No command asks about many pairs, and nothing asks by itself.
- A confirmation comes first. It names the host and the amount of text, and an estimated price if prices are
  configured.

**What is sent**

- The lines that differ with three lines around them, each marked as only in the first file, only in the
  second, or in both. Nothing else: no file or lineage names, paths, dates, authorship or names of the owner.
  The lines themselves go as they are, with any name written in the code or a comment.
- The gate of ADR-0015 applies to **both** contents: an allowed kind, not damaged, and **no location of either
  content in a sensitive path**, checked before a text is read. The check for personal data runs on all lines
  that would be sent, without their markers, and holds the whole request back.
- A request has a size limit, a setting with a default of 12 000 characters. A larger difference is not sent,
  and the card says so. It is never cut: a reading of a part would look like a reading of the whole.
- The provider, the protocol and the handling of the key are those of ADR-0015. The lines are a delimited
  block of data, the model gets no tools, and its answer is only ever shown.

**What comes back**

- A JSON object with a list of points. Each has the side (first or second file), a quote from it, and one
  sentence on what changed and, if the code shows it, what that does.
- Kurator verifies each quote against the text that was sent: it stands in the lines of that side, apart from
  white space, with the same letters, within the lengths of ADR-0016, and **includes at least part of a line
  that only that side has**. A point that fails is dropped. If none is left, the answer is stored as
  unverified and nothing of it is shown.
- There is no free summary. Nothing the model says is shown without a verified quote.
- The model is not asked which relation to choose, nor who wrote anything.

**A reading, which changes nothing**

- The card shows the points with their quotes and the model's name, marked as the model's reading of which
  only the quotes are checked. It is escaped like all archive content.
- It is stored in its own table, keyed by the two content hashes in the order sent, the model and the prompt
  version. It survives `classify`, and nothing is asked twice. The owner can dismiss it.
- It makes no choice, proposal, marking or decision. It does not enter an export, a commit message, a report
  or the owner data export.

## Consequences

Positive:

- The owner learns what a difference does without reading all of it first, and each statement leads to a line
  that exists.
- Only what is asked about is sent and paid for.
- The proposals and their kinds stay rules (ADR-0032) and work the same without AI.

Negative / costs:

- **A verified quote shows that the line differs, not that the sentence about it is true.** A wrong reading
  beside a correct quote looks convincing.
- How well models read old Pascal and assembler for old hardware is untested.
- More leaves the machine than for authorship: code from any place in two files, third-party code in a mixed
  pair included. With a hosted provider it goes to another company.
- Names of persons in code or comments are not detected, as for authorship.
- In the first archive about a quarter of the pairs cannot be asked about: the gate holds back 141 of 752, and
  65 more exceed the limit.
- The files do not record why something was changed. The model describes code and cannot say what its author
  intended.
- A rebuilt catalog loses the readings, and asking again costs again.
- A second kind of question means a second prompt, answer check, table and card to keep.

## Alternatives considered

- **Rules only.** They are exact and free, but they name what differs and not what it does.
- **Ask about all pairs in one run.** Readings would be there when a card is opened, but it sends some two
  million characters for the first archive, much of it for cards that need no reading.
- **Let the model suggest the relation.** That depends on dates and on which programs use each name, which it
  does not get, and a ready answer invites confirming without looking. The thresholds of ADR-0032 are to come
  from the owner's own judgement.
- **Show a free summary.** It reads best, but nothing ties it to the files.
- **Send both files whole.** More context, but much more data and cost.
- **Cut a large difference to the limit.** More pairs could be asked about, with readings that silently miss
  changes.
- **Check both whole files for personal data.** Stricter, but it holds back 34 more pairs for text that never
  leaves.

## Not decided

- The wording of the prompt, the number of points, and the language of the answer. The prompt is tried on a
  sample before real use.
- Whether a reading may later be proposed as part of a commit message. That is publication and needs its own
  decision.
- Readings of neighbouring versions within one lineage, which the same means could give.
- A local model for sensitive content, open since ADR-0015.

## Related

- ADR-0004 (owner input; a reading is not one)
- ADR-0009 (optional AI, never for sensitive content; unchanged)
- ADR-0015 (amended: a second question, which sends differing lines from anywhere in two
  files; gate, providers and preview otherwise as there)
- ADR-0016 (quote check; for this question the model's own sentence is shown, since no value can be derived)
- ADR-0032 (the pairs; its proposals stay free of AI)
