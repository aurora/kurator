# ADR-0009 — Optional AI, after rules, never for sensitive content

- Status: Accepted (principle); not implemented
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

The owner suggested AI support. Hundreds of source files have no authorship hints, and categories or
project descriptions are hard to derive by rule. The archive also holds private letters, customer data,
private photos and cracked software, which must not leave the machine. Sending all content would be
costly and a privacy risk.

## Decision

- Run all deterministic steps first. AI handles only what rules leave unclear.
- AI output is a proposal, like any rule's proposal. It never overwrites a human decision (ADR-0004).
- Content matching a sensitive path is never sent. The check must sit in code, before any request is
  possible, and be tested.
- The tool works fully without AI.
- Never use AI to reconstruct missing file content (ADR-0003).
- Not decided yet: provider, local model, cost limits, and exactly which questions AI answers.

## Consequences

Positive:

- Privacy and cost are limited by design, and results stay reproducible without AI.

Negative / costs:

- The gate is only as good as the configured patterns: an unlisted private folder would not be protected,
  so showing what will be sent before a run is required.
- Sensitive content gets no AI help unless a local model is added.
- The rule-based steps must be good enough on their own.

## Alternatives considered

- **AI-first classification of everything.** Convenient, but expensive, not reproducible, and it would
  send private data.
- **No AI at all.** Simpler, but leaves many files unexplained; can still be used in this form.

## Related

- ADR-0003 (no invented data)
- ADR-0004 (human decisions win)
- ADR-0008 (where sensitive paths are configured)
