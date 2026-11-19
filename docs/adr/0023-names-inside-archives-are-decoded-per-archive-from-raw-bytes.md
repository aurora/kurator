# ADR-0023 — Names inside archives are decoded per archive, from raw bytes the catalog keeps

- Status: Accepted (principle); how each tool delivers names is left to a spike
- Date: 2026-11-19
- Deciders: Harald Lapp (owner)

## Context

ADR-0022 made the encoding of a text a derived, configurable property of each content. It left one thing
open on purpose: the names inside archives. A name decides the logical path of every place (ADR-0001), and
the logical path is the key of the owner's rules and patterns, so it has to be settled before more is built
on paths.

How names reach the catalog today:

- **Archive members.** An external tool unpacks into a fresh folder and writes the names it chose. Kurator
  never sees the bytes that the archive stored. It reads the names back from the file system
  (`_walk_files`) and passes each through `_clean_name`: valid UTF-8 is taken as it is, anything else is
  read as cp437. The tool decides how the stored bytes became a file name. `unar` is started with
  `-e IBM437`; `7z`, `unrar` (under a UTF-8 locale), `lha`, `arj` and `bsdtar` follow their own rules. The
  chain of ADR-0002 takes the first tool that succeeds, so the spelling of a name can depend on which tool
  that was.
- **The ZIP salvage** reads local headers and decodes every name as cp437, whether or not the archive marks
  its names as UTF-8 (general purpose flag, bit 11). The directory check of `zip_directory` follows that
  flag, and `member_key` throws away every non-ASCII character before it compares, so that two readings of a
  name still match. Names that differ only in letters above 127 are the same there.
- **Loose files** on the owner's disk go through the same `_clean_name`.
- Nothing stores the original bytes of a name, and nothing lets the owner correct a decoding.

On the first archive, 42 of 25 822 places have letters above 127. Some look right as cp437: `φ` and `█` in
demo-scene names, and a trailing no-break space, a DOS trick for a name that looks empty. Others do not:
`B÷RSE.JPG` and `L÷WE.JPG` read as cp437 give a division sign, where Windows-1252 would give "ö". That
points to archives made on Windows next to archives made on DOS. This is a reading of the data and the owner
has not confirmed it. The share is small, but the next archive may not be.

What depends on a name:

- **Patterns typed against logical paths:** `[sensitive]` patterns, `[[tidy.rules]]`, `[[encoding.rules]]`
  (ADR-0022), and the owner's patterns in the review.
- **Keys in owner data (ADR-0004, ADR-0021):** the rule of a tidy exception, the `source:label` of a package
  name, the archive paths that name packages.
- **Output:** folder and file names in the tidy tree (ADR-0020), restored folders (ADR-0019), git file names
  (ADR-0018) and the manifests.

Sensitive patterns matter most. Invariant 7 says sensitive content never leaves the machine. If a different
decoding of a name stops a pattern from matching, a content could leave an area that was protected before.

## Decision

**The catalog keeps the bytes of a name**

- Provenance includes names (invariant 2). For each member and each loose file the catalog keeps the **raw
  name bytes** as the archive or the disk stored them, in a column of their own. The logical path is
  **derived** from them with an encoding and is rebuilt by `classify`, like the other derived tables.
- Where a tool hands over only Unicode names and the stored bytes are not known, that is recorded for the
  member (`raw` is empty and the name is marked as given). Such a name is not decoded again, and the owner is
  told when a change of encoding does not reach it.

**An encoding for the names inside an archive**

The names inside one archive are decoded with the first of these that applies:

1. **The owner's choice** for this archive, keyed by the hash of the archive file (ADR-0004). It is the
   archive that has an encoding, not a path, so a choice survives when other names change.
2. **A rule** `[[names.rules]]` with a pattern over the logical path of the archive and an encoding. The
   first matching rule wins, and the patterns are those of ADR-0020. For loose files, a rule can name a
   `source`, and its pattern then matches the folder.
3. **The default**, `[names] default`. It is `auto`, which is what runs today: valid UTF-8 as it is,
   anything else as cp437. Existing catalogs stay as they are. Any codec name for text can be set instead.

A path is decoded from the outside in. The archive on the disk is named by its source, an archive inside it
by the names of the archive around it, and so on. The pattern of a rule matches a path that is already
decoded, so there is no cycle.

**What follows from a change**

- A change rebuilds the places below that archive. Placements, decisions and markings are keyed by content
  hash and do not move (invariant 6).
- Keys that are paths or patterns are matched against the decoded path in use. After a change, the review
  lists those that no longer match any place, so the owner can fix or remove them. Nothing is dropped
  silently.
- **A sensitive pattern matches the decoded path in use and the path under the default decoding.** A change
  of encoding cannot take a content out of a sensitive area.

**Names in the output**

- The tidy tree, restore and the git export keep writing UTF-8 names through `safe_rel` and `safe_filename`,
  as before. Their manifests give the raw bytes as hex for a name that is not plain ASCII, so the original
  can be recovered.
- The ZIP salvage follows the UTF-8 flag of the archive, and the encoding that applies to it otherwise.
  `member_key` compares raw bytes where they are known.

**A report, no guessing**

- `kurator names` lists archives and folders with names above 127, how many are valid UTF-8, and which
  encoding applies to them. It proposes nothing automatically. The owner makes a rule or a choice, as with
  texts (ADR-0022).

**Not decided yet**

- **How each tool delivers names.** The point is a lossless step from the stored bytes to a name on the
  disk and back. One idea is to have a tool read names as ISO-8859-1, which maps each byte to one letter and
  can be reversed exactly, and to take the stored bytes from there. That works only where the tool does not
  know better from the archive, and the tools differ. This needs a spike on `unar`, `7z`, `unrar`, `lha`,
  `arj` and `bsdtar` with archives of known names before the schema is fixed.
- **Reading names with Kurator's own code or with a package.** The standard library reads the ZIP directory.
  For RAR, ARJ and LHA headers there are two ways: parsers written here, or a package from the distribution
  that gives the stored name bytes (ADR-0024 allows it, with a section on untrusted content in the ADR that
  chooses it). The spike decides which, or whether the tools are enough.
- **Cost of a change.** If only a tool can apply an encoding, a change means unpacking that archive again.
  Whether that is acceptable, or whether the raw bytes of the first run are enough, depends on the spike.
- **Case, separators and invalid names** (backslashes from DOS tools, names that differ in case, names a
  file system cannot hold). `member_key` handles part of this today and is not changed here.

## Consequences

Positive:

- A wrong decoding can be seen and corrected for a whole archive, and the correction survives rebuilds.
- Names no longer depend on which tool unpacked an archive first.
- The original bytes are kept, so provenance covers names too, and a name can be recovered from a manifest.
- The first archive keeps its paths: `auto` is today's behaviour.
- Sensitive areas cannot shrink because of a new encoding.

Negative / costs:

- A new column and a rebuild of how paths are made touch the scan, the salvage, the unpack step and every
  consumer of a member path.
- The spike may show that some tools cannot deliver raw bytes. Those names stay "as given", and an owner's
  choice for such an archive cannot change them.
- Patterns and keys typed against a decoded path can stop matching after a change. The review lists them,
  and the owner must act on the list.
- Matching sensitive patterns twice can protect more than the owner intended after a change. That is the
  safe side, and it is visible in the report.
- More settings: another section in `kurator.toml` and another kind of owner data to export and import.

## Alternatives considered

- **Keep what the tools produce.** The simplest, and today's state. The original bytes are lost, the result
  depends on the tool that ran, and the owner cannot correct it. Rejected.
- **One global encoding for names.** It would fix one kind of archive and break the other. The first archive
  already has both.
- **A guess per name, as `_clean_name` does.** It is right for most DOS names and silently wrong for the
  rest. It stays as the default `auto` and no more.
- **Replace characters in the stored paths** (for example "÷" by "ö"). Cannot be undone, cannot tell a real
  division sign from a wrong reading, and loses the bytes. Rejected.
- **Escaped paths as the logical path** (`B%F6RSE.JPG`). Lossless and independent of any encoding, but
  unreadable in every list, and the owner thinks and types in letters. The raw bytes are kept as data
  instead.
- **Convert names in the output only.** Leaves the catalog, the rules and the review with a wrong spelling.

## Related

- ADR-0001 (logical paths and places)
- ADR-0002 (the unpack tools and their chain)
- ADR-0004 (the owner's choice is keyed by hash)
- ADR-0007, ADR-0024 (packages for header parsers: allowed under conditions)
- ADR-0008 (encodings and rules are the owner's configuration)
- ADR-0018, ADR-0019, ADR-0020 (output names and the keys that are paths)
- ADR-0021 (keys of names in owner data)
- ADR-0022 (text encoding, which left this open)
