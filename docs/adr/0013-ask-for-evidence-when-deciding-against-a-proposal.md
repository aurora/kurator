# ADR-0013 — Ask for evidence when deciding against a proposal

- Status: Accepted
- Date: 2026-11-05
- Deciders: Harald Lapp (owner)

## Context

A decision always beats a proposal (ADR-0004), and it takes one click. That is right for speed, but it
loses the reason. When the owner decides differently from what the tool proposed, for example "own"
where it proposed "third_party", the tool learns nothing: the evidence that convinced the owner stays in
their head. Annotations (ADR-0011) and rules (ADR-0012) can capture that evidence, but only if the owner
thinks of marking it. In practice the marking form was easy to miss, and a decision is made in a second.

A decision against a proposal is also the most valuable signal there is. It is exactly where the
heuristic is wrong, and the owner has just looked at the file.

The prompt must not slow down the common case, and it must not take control from the owner. Some owners
want pure speed, or have no evidence to give ("I just know").

## Decision

- A decision **contradicts the proposal** when, for any content it covers, `blob.proposal` is set and
  differs from the chosen value. The proposal `likely_own` is agreed with by `own` only. Contents without
  a proposal never trigger the prompt. Clearing a
  decision never does.
- When a decision contradicts the proposal, the UI shows one intermediate step before saving. It names
  the proposal and the chosen value, shows the number of contents that differ, and offers:
  1. mark evidence: open the file with the marking form (ADR-0011), then decide again;
  2. decide without evidence: save as chosen, one click;
  3. cancel.
- The decision is only saved by the owner's explicit choice. The prompt never changes it by itself.
- Evidence is any annotation of the meaning `owner`, `author`, `origin` or `licence` on any content the
  decision covers. A `year` marking does not explain an authorship decision. If such an annotation
  already exists, the prompt does not appear.
- A decision without evidence is still a full decision. It is not marked in the data. "No evidence" is
  derived: a decision that differs from the proposal and has no such annotation. A list of these
  decisions is a later step, not part of this ADR.
- The prompt is a setting in `kurator.toml`, `[review] require_evidence`. It is **on by default**, because
  an option nobody finds does not collect evidence. When it is off, nothing changes compared with today.
- The prompt offers keyboard shortcuts for its choices, like the decision buttons do.

## Consequences

Positive:

- Each correction of the tool can become a marking and then a rule, with little extra effort.
- The owner is reminded at the moment they know the reason.
- Nothing is forced. Deciding without evidence costs one more click, and the setting can remove that.

Negative / costs:

- One more click for every decision against a proposal. In a batch of similar files this adds up. Rules
  (ADR-0012) reduce it, because a confirmed rule changes the proposal.
- A prompt on a family decision can show a mixed picture: some members differ, others do not. The text
  must state the number clearly.
- The prompt can train the owner to click "decide without evidence" by reflex, and then it only costs
  time.
- Evidence on one member counts for the whole decision, although other members may differ. That is a
  deliberate simplification.

## Alternatives considered

- **Save the decision at once and ask afterwards.** Faster, but the question is easy to ignore, and the
  moment of insight is gone. This is a reasonable fallback if the intermediate step proves too
  disruptive.
- **Require evidence and do not allow skipping.** It guarantees the data, but it takes control from the
  owner, and some decisions have no markable evidence. It contradicts the idea that the human decides.
- **Prompt on every decision.** Too slow; a decision that agrees with the proposal carries no new
  information.
- **Store a flag "without evidence" on the decision.** It duplicates something that can be derived and
  can go stale when an annotation is added later.

## Related

- ADR-0004 (a decision beats a proposal; it stays one click)
- ADR-0011 (annotations are the evidence)
- ADR-0012 (rules turn evidence into proposals for other files)
