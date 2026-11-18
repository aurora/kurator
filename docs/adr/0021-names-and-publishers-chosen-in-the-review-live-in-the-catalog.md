# ADR-0021 — Names and publishers chosen in the review live in the catalog

- Status: Accepted
- Date: 2026-11-18
- Deciders: Harald Lapp (owner)

## Context

ADR-0020 proposes folders for packages and libraries from what the catalog knows. The names come from paths
(`!DEMOPACK`, `BACKUP_DISK_1_VIEWER`), and a publisher is known only if its spellings are in a list in
`kurator.toml`. The owner has to be able to rename a proposed folder, give a package a publisher, and build
the publisher list from what the markings say, without editing a configuration file by hand for each case.

Two things speak for keeping such choices in the catalog. They are the owner's input like decisions and
placements (ADR-0004) and must survive a rebuild. And `kurator.toml` is a file the owner edits and comments,
which the tool should not rewrite.

## Decision

- A **name chosen in the review** is stored in the catalog: the name of a package folder (`{package}`), the
  name of a library folder (`{library}`), and the publisher of one package. It is keyed by what it names (the
  package by its source and label, the library by its unit name), not by contents, because it names a
  group. It replaces the name that came from the path, and an unset name falls back to it.
- A name that the owner chose is never changed by the rule that tells equal names apart (ADR-0020). Two
  packages that the owner gave one name lie in one folder: that is a way to merge them on purpose.
- A name is a single folder name: not empty, at most 80 characters, no path separators, no control
  characters. Renaming does not move what is placed already. Taking back the placements and confirming
  again does.
- The **publisher list** has two sources. The entries in `[publishers]` of `kurator.toml` stay as they are.
  Entries made in the review are stored in the catalog. The list in use is both together, and a name that is
  in both has the spellings of both. The review cannot change or remove what the configuration holds.
- The review offers **candidates** for the list: the most common texts of the `owner`, `author` and `origin`
  markings (ADR-0011), cleaned of years, copyright signs and words such as "by", without those that name the
  owner or a group of the owner. Each candidate can become a publisher, or a spelling of one.
- Nothing here is sent anywhere, and nothing is derived from AI. Candidates are the owner's own markings.

**Not decided yet**

- Whether these names and entries are exported and imported with the decisions.
- Cleaning the texts further, for example joining spellings that differ by a typo.

## Consequences

Positive:

- Folders get readable names without editing files, and the owner's choice survives a rebuild.
- The publisher list grows from what the owner marked, one confirmation at a time.
- The configuration file stays the owner's.

Negative / costs:

- The list in use is spread over two places. The review shows where an entry comes from.
- A name is keyed by the label of a package. If the archive is renamed and scanned again, the name is lost.
- A cleaned text can still be wrong: "Borland International 1991" and "Borland Intl" are two candidates until
  the owner joins them.

## Alternatives considered

- **Write the choices into `kurator.toml`.** One place, but the tool would rewrite a file that the owner
  keeps by hand, with comments.
- **Only a hand-made list.** Simple, but the owner would write each spelling from memory.
- **Key a name by the contents of a package.** It would survive a renamed archive, but a package changes
  as contents are placed, and the key would change with it.
- **Let AI group the spellings.** It would join typos, but it would send the owner's markings away, and the
  owner can do it with a click.

## Related

- ADR-0004 (the owner's input lives apart from derived data)
- ADR-0008 (the configuration stays the owner's file)
- ADR-0011 (the markings that candidates come from)
- ADR-0020 (the folders and the publisher list that this refines)
