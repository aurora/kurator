# ADR-0031 — An owner outranks an author, and foreign names beside yours stay open

- Status: Accepted
- Date: 2026-11-27
- Deciders: Harald Lapp (owner)

## Context

Kurator proposes authorship from the names it finds: in notices it recognises in a file, or in the `owner`
and `author` markings of the owner, which replace the notices (ADR-0011). Each text counts as `own`,
`group` or foreign, by the names in the settings, and then `own` outranks `group`, which outranks
`third_party`. ADR-0016 and ADR-0017 use the same order for AI quotes and credit documents.

So one mention of the owner is enough. A file with a company marked as `owner` and the owner of the archive
as `author` is proposed as `own`, although the rights may lie with the company. The same holds for a file
that names the owner and a stranger. Both `own` and `group` are exported to git (ADR-0018).

Measured on the first archive: 38 files have notices that name the owner and someone else. Two of them
carry a marking and are proposed as third-party already. The other 36 are proposed as `own` without a
decision, and 32 of those are source code, so they can be exported today as own code. 45 files name the
owner and a group of theirs. 9 name a group and someone else, and all 9 carry a marking, which replaces the
notices. None of the 27 markings names the owner or a group.

The notices are noisy. Among the 22 distinct lines counted as foreign in those 38 files, some spell the
owner's name in a way the settings do not know, some name nobody (the name stands elsewhere or is missing),
one is a comment about a compiler's banner, and several credit a component that an own program uses.

## Decision

**Which texts count**

- Markings replace notices, as before.
- If a content has an `owner` marking, only its `owner` markings count. `author` markings then change
  nothing. Without an `owner` marking, the `author` markings count.
- Without either marking, all notices count. A notice does not say whether it names an owner or an author.

**The value**

| The counted texts name | Proposal |
|---|---|
| only the owner of the archive | `own` |
| only a group of theirs, or the owner and a group | `group` |
| only others | `third_party` |
| the owner or a group, and also others | `mixed` |

**What `mixed` means**

- It is a proposal and never a decision. The owner decides `own`, `group` or `third_party` as before, or
  marks the text that settles it.
- The review shows it as "Mixed names", and a lineage with such an open version is in state Conflict.
- It is not exported. The export names the reason: names of the owner and of others, not decided.
- It does not make neighbours "probably own", and it is not turned into "probably own" by them.
- A decision against it does not ask for evidence (ADR-0013): there is no side to contradict.
- The proposals of the tidy archive count it neither as own nor as third-party code.

**The same rule everywhere**

- Notices, markings, credit documents (ADR-0017) and the quotes of AI suggestions (ADR-0016) use it. A
  credit document whose value is `mixed` proposes nothing and is listed with the conflicts. Accepting an AI
  suggestion makes `author` markings, so an `owner` marking still outranks it.
- Decisions are not touched. Proposals change at the next `classify`.

## Consequences

Positive:

- A company or other rights holder, once marked as `owner`, is no longer overruled by the author's name.
- Code that names strangers beside the owner is not published without a decision.

Negative / costs:

- More to decide. On the first archive 36 files open up, and several of them for no good reason: an unknown
  spelling of a name, a notice without a name, a credit for a used component. A new name in the settings, a
  marking or a decision settles each.
- 45 files move from "Own" to "Shared". They are still exported.
- Export results change after the next `classify`: contents leave the repositories, and commit hashes change.
- A single text that names both counts as the owner's: the names in it are not separated.
- Another authorship value to show, report and test.

## Alternatives considered

- **Keep `own` first.** No work, but it publishes code whose rights may lie elsewhere.
- **Others first (`third_party`).** Safe, but it labels own programs that credit a component as someone
  else's, and hides them where nobody looks for open questions.
- **Propose `group` for a mix.** It names a joint work, but `group` is exported, which is what needs a
  decision.
- **Apply the rule to markings only.** It spares the noise of the notices, and leaves the 32 source files
  exportable, which are the cases that exist.
- **Read "(c)" as owner and "written by" as author.** A guess about wording in many languages and habits,
  that would silently decide which name counts.
- **Leave out notices that name nobody.** Telling a name from other words is not reliable.

## Not decided

- Recognising notices that name nobody, and separating several names in one text.
- Telling owners from authors in notices.

## Related

- ADR-0011 (amended: `owner` and `author` no longer count alike)
- ADR-0016, ADR-0017 (amended: the order of values)
- ADR-0013 (evidence), ADR-0018 (what is exported)
