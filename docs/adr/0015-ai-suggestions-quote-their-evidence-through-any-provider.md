# ADR-0015 — AI suggestions quote their evidence, through any provider

- Status: Accepted; answer format amended by ADR-0016, a second question added by ADR-0033
- Date: 2026-11-07
- Deciders: Harald Lapp (owner)

## Context

ADR-0009 allows AI as an optional step after the rules, never for sensitive content, and leaves four
things open: the provider, a local model, cost limits, and which questions AI answers. This ADR settles
them for a first use, and for how any provider is connected.

The owner has no local model today and would use OpenRouter. The tool is meant to be published, so other
people will bring other providers: a local model through Ollama, or OpenAI, Mistral, Gemini, Anthropic.

The first question is authorship where the rules found nothing: files without a copyright line or name.
The risk is the usual one. A model answers fluently and can be wrong, and a plausible answer without
evidence is what the tool exists to avoid (invariant 5). Archive content is also untrusted (invariant 3):
a text file can contain sentences addressed to the model.

## Decision

**Connecting providers**

- One small interface: send a system text and a user text, get a text back. It uses only the standard
  library (`urllib`, ADR-0007).
- The first protocol is the OpenAI-style chat completions API. As far as known, the same protocol serves
  a local server (Ollama, llama.cpp, LM Studio), OpenRouter, OpenAI, Mistral and the Gemini compatibility
  endpoint. Each provider's endpoint is checked when it is first tested, not assumed.
- Anthropic's own Messages API is a second protocol, added when needed. It does not change the interface.
- Providers are set in `kurator.toml` under `[ai]`: a name, the protocol, the base address, the model and
  the **name of the environment variable** that holds the key. The key itself is never in the
  configuration, a log, an export or the catalog.
- Requests go only to the configured address. It must use `https`, except for the machine itself.
  Redirects to another host are not followed.
- The first provider to try is a local model. A hosted one works the same way, and the owner starts with
  OpenRouter for lack of a local model.

**What may be sent**

- Only text contents of the kinds `source`, `text`, `document` and `config`, not damaged, and **never
  content that matches a sensitive path pattern**. This holds for every provider, a local one included.
  Using a local model for sensitive content needs its own decision and is not made here.
- Only the **start of the file** is sent (a fixed number of characters), because authorship evidence sits
  in headers. File names and paths are not sent, only the extension.
- Contents that look like personal data (e-mail addresses, phone numbers) are held back. The check runs
  in code before any request exists, and it is tested.
- Archive content is data. It goes into the request as a delimited block, and the instructions say so.
  The model gets no tools. Its answer can only become a suggestion.

**What comes back**

- The answer is a JSON object: a value (`own`, `group`, `third_party` or `unknown`), a short reason, and
  **quotes from the text** as evidence.
- Kurator checks every quote against the decoded text of the content (same whitespace handling as the
  rules). A quote that is not there is dropped. A value other than `unknown` without at least one
  verified quote is dropped as well. Nothing is repaired or guessed.
- A verified suggestion is stored with the provider, model, prompt version and time, and shown beside
  the file with the evidence highlighted. It does **not** change `blob.proposal`, a decision, or the
  decision prompt of ADR-0013.
- When the owner accepts it, the verified quotes become annotations (ADR-0011). From there the usual
  paths apply: authorship, rules, decisions. The model never writes an annotation or decision itself.

**Which contents, and what it costs**

- Only contents with no decision, no annotation, and no proposal of `own`, `group` or `third_party`.
  `likely_own` and contents without a proposal qualify.
- Nothing is sent without a preview. `kurator ai suggest` first prints the provider, the model, the
  number of contents, the amount of text and, if the configuration gives a price, an estimate. It sends
  after confirmation, or with a flag that skips it. A price estimate is only shown when the owner
  configured prices, never invented.
- Answers are kept per content, model and prompt version, so nothing is asked twice by accident. Limits
  on requests and on text per run are settings.
- Suggestions are stored in their own table. It is not derived data: a rebuild would cost money again.

**Not decided yet**

- A local model for sensitive content (see above).
- Later uses: describing versions or projects, ambiguous kinds.
- How each provider returns strict JSON, and how prices are looked up.
- The wording of the prompt. It is versioned and tested on a sample before the first real run.

## Consequences

Positive:

- Every AI suggestion carries its reason, and the reason is checked text, not the model's word.
- The owner needs no key in files and can change the provider with a few lines.
- The same code serves a local model, OpenRouter and most hosted providers.
- A wrong or hostile answer costs at most a rejected suggestion.

Negative / costs:

- **Privacy depends on the provider.** OpenRouter forwards requests to other companies, and each has its
  own data policy. The tool shows what leaves, but cannot promise what the receiver does. The owner
  chooses the provider.
- The path patterns only protect what the owner lists. An unlisted private folder is not protected. That
  is why the preview is required, and why the personal-data check exists as a second guard.
- A file can contain a made-up copyright line. The model quotes it correctly, and the quote verifies.
  The owner's review is the safeguard, as with every other proposal.
- Sending only the start misses evidence at the end of a file, for example in a trailer.
- "OpenAI-compatible" differs in detail between providers, so each needs a test.
- A fixed protocol first means Anthropic's native features are not used at the start.

## Alternatives considered

- **One SDK per provider.** More features, but many dependencies, against ADR-0007, and more to keep
  current. The protocol is small.
- **Accept the model's value directly.** Faster, but without checked evidence it is the plausible story
  the tool should not tell.
- **Let the model write annotations or decisions itself.** Less work for the owner, and against
  invariant 6 in spirit: the human decides.
- **Send whole files and paths.** More context, but more data leaves, and paths can carry private names.
- **Allow a local model for sensitive content now.** Attractive for privacy, but it changes ADR-0009 and
  invariant 7, and needs its own decision.
- **Wait for a local model.** The owner has none, and other users will mostly use hosted providers.

## Related

- ADR-0003 (never reconstruct missing content)
- ADR-0004 (a human decision beats any proposal)
- ADR-0007 (standard library only; HTTP through `urllib`)
- ADR-0008 (provider, model and limits belong to the archive's configuration)
- ADR-0009 (this ADR settles its open questions for the first use; the principles stay)
- ADR-0011 (accepted evidence becomes annotations)
- ADR-0013 (AI suggestions do not trigger the decision prompt)
