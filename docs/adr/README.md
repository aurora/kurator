# Architecture Decision Records

Binding decisions for Kurator. Each ADR is immutable once accepted; to change a decision, add a new ADR
that supersedes the old one (and mark the old one `Superseded by ADR-XXXX`).

Template: Status · Context · Decision · Consequences · Alternatives · Related.

File and folder names quoted from the first archive are invented stand-ins. They replaced the real names before
publication; no decision changed.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-content-addressed-catalog-with-provenance.md) | Content-addressed catalog with full provenance | Accepted |
| [0002](0002-external-unpack-tools-treating-archives-as-untrusted.md) | External unpack tools, archives treated as untrusted | Accepted |
| [0003](0003-only-checksums-prove-integrity.md) | Only checksums prove integrity; salvage per file | Accepted |
| [0004](0004-human-decisions-separate-from-derived-data.md) | Human decisions separate from derived data | Accepted |
| [0005](0005-version-lineages-from-content.md) | Version lineages from content, not from names or media labels | Accepted; amended by ADR-0010 and ADR-0032 |
| [0006](0006-generate-git-repositories-and-defer-layout.md) | Generate git repositories; defer monorepo or multirepo | Accepted (principle); layout amended by ADR-0029 |
| [0007](0007-local-web-ui-on-the-standard-library.md) | Local web UI on the Python standard library | Accepted; rule on packages amended by ADR-0024 |
| [0008](0008-generic-core-with-per-archive-configuration.md) | Generic core with per-archive configuration | Accepted |
| [0009](0009-optional-ai-after-rules-and-never-for-sensitive-content.md) | Optional AI, after rules, never for sensitive content | Accepted (principle); not implemented |
| [0010](0010-notice-years-as-marked-date-estimates.md) | Notice years as marked date estimates | Accepted |
| [0011](0011-annotations-mark-evidence-in-text.md) | Annotations mark evidence in text | Accepted; amended by ADR-0031 |
| [0012](0012-rules-from-annotations-propose-in-bulk.md) | Rules from annotations propose in bulk | Accepted |
| [0013](0013-ask-for-evidence-when-deciding-against-a-proposal.md) | Ask for evidence when deciding against a proposal | Accepted |
| [0014](0014-file-type-detection-is-data-and-modules.md) | File type detection is data and modules, not fixed code | Accepted |
| [0015](0015-ai-suggestions-quote-their-evidence-through-any-provider.md) | AI suggestions quote their evidence, through any provider | Accepted; amended by ADR-0016 and ADR-0033 |
| [0016](0016-the-model-finds-quotes-and-kurator-derives-the-value.md) | The model finds quotes, Kurator derives the value | Accepted; amended by ADR-0031 |
| [0017](0017-package-credit-proposes-authorship-for-the-files-around-it.md) | Package credit proposes authorship for the files around it | Accepted; amended by ADR-0031 |
| [0018](0018-git-export-one-commit-per-lineage-version.md) | Git export: one commit per lineage version | Accepted; amended by ADR-0032 |
| [0019](0019-restore-an-application-folder-with-the-original-bytes.md) | Restore an application folder with the original bytes | Accepted |
| [0020](0020-the-tidy-archive-is-a-generated-tree-from-confirmed-placements.md) | The tidy archive is a generated tree from confirmed placements | Accepted |
| [0021](0021-names-and-publishers-chosen-in-the-review-live-in-the-catalog.md) | Names and publishers chosen in the review live in the catalog | Accepted |
| [0022](0022-text-encoding-is-derived-per-content-from-owner-choice-and-rules.md) | Text encoding is derived per content, from the owner's choice and rules | Accepted |
| [0023](0023-names-inside-archives-are-decoded-per-archive-from-raw-bytes.md) | Names inside archives are decoded per archive, from raw bytes the catalog keeps | Accepted (principle); tool handling left to a spike |
| [0024](0024-third-party-packages-are-allowed-inside-the-distrobox.md) | Third-party packages are allowed, installed only by the setup script into the distrobox | Accepted |
| [0025](0025-raw-name-bytes-come-from-a-listing-under-two-encodings.md) | Raw name bytes come from a listing under two encodings | Accepted |
| [0026](0026-chardet-proposes-encodings-for-texts-and-never-decides.md) | chardet proposes encodings for texts and never decides | Accepted |
| [0027](0027-git-export-of-projects-snapshots-per-program-version-libraries-apart.md) | Git export of projects: a snapshot per program version, libraries as repositories of their own | Accepted; amended by ADR-0028, ADR-0029, ADR-0030 and ADR-0032 |
| [0028](0028-programs-without-a-header-are-exported-as-projects-and-marked.md) | Programs without a header are exported as projects, and marked | Accepted |
| [0029](0029-the-layout-of-the-project-export-is-chosen-per-export.md) | The layout of the project export is chosen per export: repositories or a monorepo | Accepted; amended by ADR-0032 |
| [0030](0030-the-owner-names-or-excludes-projects-on-the-lineage-page.md) | The owner names or excludes a project on the lineage page | Accepted |
| [0031](0031-an-owner-outranks-an-author-and-mixed-names-stay-open.md) | An owner outranks an author, and foreign names beside yours stay open | Accepted |
| [0032](0032-related-lineages-are-proposed-and-the-owner-confirms-them.md) | Related lineages are proposed, and the owner confirms how they are related | Accepted |
| [0033](0033-the-owner-asks-the-ai-what-changed-between-two-related-files.md) | The owner asks the AI what changed between two related files | Accepted |

## Numbering

`NNNN-kebab-title.md`, zero-padded, monotonically increasing. Do not reuse numbers. Status values:
`Proposed`, `Accepted`, `Deprecated`, `Superseded by ADR-XXXX`. Compound values such as
`Accepted (principle); implementation deferred` are fine when plain `Accepted` would overstate it.
