# ADR-0024 — Third-party packages are allowed, installed only by the setup script into the distrobox

- Status: Accepted
- Date: 2026-11-19
- Deciders: Harald Lapp (owner)

## Context

ADR-0007 chose "Python only, with SQLite and no third-party packages", for two reasons: the tool should be
easy to install, and the web UI should have a small attack surface. AGENTS.md turned that into a rule:
standard library only, and a package needs a new ADR. Later ADRs lean on it: no detection library for file
types (ADR-0014), none for text encodings (ADR-0022), one HTTP client over `urllib` instead of provider SDKs
(ADR-0015), and no parsers for RAR, ARJ or LHA headers (ADR-0023).

The first reason has lost most of its weight. Kurator already cannot run without the distrobox: `unar`,
`lsar`, `7z`, `unrar`, `lha`, `arj`, `bsdtar`, `file` and `git` are installed there by
`scripts/setup-distrobox.sh`, which is the only list of required tools, and `bin/kurator` runs inside it.
"Nothing to install beyond Python" is already false. The usual cost of a dependency, a clash of versions
with whatever else is on the machine, does not arise in a box that holds exactly what the setup script
puts in and is rebuilt from that script.

The second reason, attack surface, still holds, and it is the part that needs care. Kurator reads hostile
bytes: archive headers, names, file contents. A parser for such bytes is a risk whoever wrote it, and a
package is code that Kurator's owner did not write and may not read. The web UI is the other exposed part.

What the standard-library rule costs today: Kurator would have to write and maintain its own parsers for old
archive formats (ADR-0023), and it does without detection tables that others keep up to date.

## Decision

**Packages are allowed. The rule changes from "none" to "only from the box, by the script, with a reason."**

- A third-party Python package may be used when it is installed by `scripts/setup-distrobox.sh` into the
  distrobox, like the external tools. Nothing is installed anywhere else, and Kurator does not run outside
  the box.
- **Source and version.** A package comes from the distribution (`dnf`, `python3-*`) where one exists. Only
  where none does, it is installed with `pip` into a virtual environment inside the box, pinned to an
  exact version and with hashes. The script is the one list, and each entry has a comment with the reason.
- **No optional dependencies.** A package that is used is required. There are no code paths for "package
  missing", because those are never tested.
- **A package that reads untrusted content** (archive members, names, file bytes) needs a section in the ADR
  of the feature that uses it: what it is given, what it can do with it, and why it is safer than the
  alternative. It runs under the rules of invariant 3: never executes content, no symlinks, limits on size
  and time where it opens files, and Python with `-I`. Where the format allows, such a package gets bytes
  and returns data. It does not write to disk by itself.
- **Other packages** (for example a database helper or a text codec table) need only the entry in the script
  with its reason, and a licence compatible with MIT. A package under another licence is used as a separate
  piece installed in the box. It is never copied into the repository.
- **The web server stays on `http.server`.** The decisions of ADR-0007 about the UI (127.0.0.1 only, Host and
  origin checks, strict CSP, escaping) do not change, and no web framework is added on the strength of this
  ADR.
- **The core stays generic** (AGENTS.md): no package is chosen for one archive.
- ADR-0007 remains in force except for its first bullet's "no third-party packages". Its status line points
  here.

**Not decided yet**

- Which package, if any, for archive headers (ADR-0023): a candidate has to be evaluated against the spike
  there. Nothing is chosen here.
- Whether the tests run against the exact set of packages the script installs, or against a lock file. The
  first is simpler and enough while there are few packages.

## Consequences

Positive:

- Kurator can read what a mature library reads, instead of growing its own parsers for formats of the 1990s.
- ADR-0023 gets a way to raw name bytes that does not mean writing and testing three header parsers.
- A dependency is visible: one script, one line, one reason.
- Reproducible: the box is rebuilt from the script, so a clash with the machine's own Python cannot happen.

Negative / costs:

- More code that nobody here has read parses hostile input. A bug in it is a bug in Kurator, and an old
  parser is an old attack surface. The rule about untrusted content only makes the choice conscious.
- A supply-chain risk that did not exist. Distribution packages and pinned hashes reduce it. They do not
  remove it.
- The stack gets heavier, and the Fedora version of the box now decides which versions Kurator runs with.
  An upgrade of the box can change a package under it. The setup script and the tests are the guard.
- A package can disappear or fall unmaintained. Kurator then has to take over, replace it or drop the
  feature that needs it.
- The README must say so: "needs only Python" is no longer true, and it has not been true since the tools.

## Alternatives considered

- **Keep the standard library only.** Keeps the attack surface small and the code self-contained, at the
  price of own parsers for every old format. The tools in the box already parse these formats, so the rule
  protects less than it did. Rejected.
- **Vendor packages into the repository.** Independent of the box, but the owner then maintains copies and
  has to follow their security fixes by hand. Rejected.
- **Allow packages without a rule** ("it is the box, anything goes"). It would be fast, and it would drop the
  one real cost of a dependency, which is who reads the code that parses untrusted bytes. Rejected.
- **Allow `pip install` of whatever is latest.** Not reproducible, and a new release of a package could
  change results between two runs. Rejected: distribution packages, or exact pinned versions.
- **One ADR for every package.** Too heavy for a small codec table, and the real decision is the one for
  packages that touch untrusted content, which this ADR already asks an ADR for.

## Related

- ADR-0007 (the rule for the standard library, which this ADR relaxes; the UI decisions stay)
- ADR-0002 (the unpack tools: the box is already required)
- ADR-0014, ADR-0015, ADR-0022 (decisions that avoided a package because of ADR-0007; each may be revisited)
- ADR-0023 (names inside archives: header parsing is the first reason for this change)
