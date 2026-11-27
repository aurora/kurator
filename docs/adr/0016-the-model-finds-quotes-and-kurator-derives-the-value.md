# ADR-0016 — The model finds quotes, Kurator derives the value

- Status: Accepted; the order of values amended by ADR-0031
- Date: 2026-11-07
- Deciders: Harald Lapp (owner)

## Context

ADR-0015 lets the model answer with a value (`own`, `group`, `third_party`, `unknown`), a reason and
quotes. For the model to say "own" it must know who the owner is. That means sending the owner's names and
groups from `kurator.toml` to the provider. ADR-0015 did not decide this, and it is personal data that
would leave the machine on every request for no gain: Kurator already maps a name to `own`, `group` or
`third_party` for the owner's own markings (ADR-0011).

## Decision

- The request contains no names or groups of the owner. The model is asked for one thing: passages in the
  start of the file that say who wrote, owns or credits the code. It quotes them exactly and gives a short
  reason. The file content is data, as in ADR-0015.
- The answer is a JSON object with a list `quotes` and a text `reason`. An empty list means nothing found.
  The model gives no authorship value.
- Kurator verifies each quote against the text that was sent: it must be there, apart from differences in
  white space, with the same letters. It must have at least four characters apart from white space and at
  most the length of a marking (ADR-0011). Quotes that fail are dropped. If none is left, the answer is
  dropped as unverified.
- Kurator derives the value from the verified quotes with the owner's names and groups, by the same
  matching as for a marking: `own` before `group` before `third_party`. A quote that names neither the
  owner nor a group counts as `third_party`.
- The derived value is not stored. The stored suggestion holds the quotes, their positions and the reason.
  The value is computed when it is shown, so adding a forgotten name to `kurator.toml` changes it at once.
- The rest of ADR-0015 stands: the gate, what is sent, the preview, the status of a suggestion, and
  acceptance as annotations.

## Consequences

Positive:

- Fewer personal data leave the machine: the names stay local.
- The decision stays with the owner's rules, and a change of the rules takes effect without a new request.
- The model's job is narrower, which is easier to check: a quote is there or it is not.

Negative / costs:

- The model cannot judge the style or context of a file, only credited text. A file with no credit gets no
  suggestion.
- Any credit that does not match the owner's names looks like `third_party`, also a nickname the owner
  forgot to list. The quote is shown with the suggestion, so the owner sees why.
- A quote can credit a person without saying that this person wrote this file, for example a thanks line.
  The reason helps, and the owner confirms.

## Alternatives considered

- **Send the names so the model can judge.** More direct, but personal data leaves the machine on every
  request, and the owner's rules would be bypassed.
- **Let the model return a value and check it against the quotes.** The check would use the same names, so
  the value adds nothing except a place for the model to be wrong.
- **Store the derived value.** Simple, but it goes stale when the owner changes names or groups.

## Related

- ADR-0011 (markings and the name matching they use)
- ADR-0015 (the gate, the preview and the rest of the AI step; its answer format is amended here)
