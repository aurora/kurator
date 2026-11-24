# ADR-0025 — Raw name bytes come from a listing under two encodings

- Status: Accepted
- Date: 2026-11-24
- Deciders: Harald Lapp (owner)

## Context

ADR-0023 decided that the catalog keeps the raw bytes of names and left open how each unpack tool delivers
them. A spike answered that with archives of known names: five real archives from the first catalog (RAR 1.5,
ARJ, a damaged ZIP) and synthetic ones built byte by byte (ZIP with and without the UTF-8 flag, LHA, ARJ, TAR
in `ustar` and `pax`, 7z). Each was listed and unpacked with `unar` and `lsar` (with `-e IBM437` and
`-e ISO-8859-1`), `unrar`, `7z`, `arj`, `lha` and `bsdtar`, and the bytes of the names on disk were compared.

What the spike found:

- **The first archive holds names of two kinds.** `PICS7.RAR` stores `B\xF6RSE.JPG`. That byte is "ö" in
  Windows-1252 and "÷" in cp437. `OTHER7.RAR` stores `--\xF8A\xF8--.COM`, which is "°" in cp437 (a DOS name)
  and "ø" in Windows-1252. The catalog shows "B÷RSE" because every name was read as cp437. So one catalog
  holds archives that need different encodings, as ADR-0023 assumed. The host system field in the RAR header
  says "MS-DOS" for all of them, so it is no evidence for either.
- **Tools that write bytes unchanged.** `unrar`, `arj`, `lha`, `7z` (for names the format stores as bytes:
  ZIP without the flag, ARJ, LHA, TAR) and `bsdtar` (TAR, ZIP) put the stored bytes on disk, independent of
  the locale (`LC_ALL=C` and `C.UTF-8` gave the same). `7z` and `unar` decode names that the format marks as
  Unicode (ZIP with bit 11, 7z, pax headers).
- **`unar` decodes names itself.** With `-e X` it decodes names whose encoding the format does not give. With
  `-e ISO-8859-1` each byte becomes one letter, so the original bytes can be had back with
  `name.encode("latin-1")`. For names that the format gives as Unicode, `unar` ignores `-e`. Without `-e` it
  guesses, and writes private-use characters for names it cannot place.
- **A listing under two encodings tells the two kinds apart.** `lsar -j` gives the name of each entry. If the
  name is the same under `-e IBM437` and `-e ISO-8859-1`, the format gave Unicode (or the name is ASCII). If
  it differs, the name is stored as bytes and `-e ISO-8859-1` is a lossless view of them. This held for every
  archive tried: the real RAR, ARJ and ZIP, and the synthetic ZIP (with the flag, without it and with raw
  bytes), LHA, ARJ and both TAR formats. A ZIP with UTF-8 bytes but no flag came out as raw bytes `42 C3 B6 …`,
  and "auto" (UTF-8 if valid) reads it correctly as "ö", where `-e IBM437` gave "├╢" today.
- **`lsar -j` also gives format flags** such as `ZipFlags` (2048 is the UTF-8 flag), a second witness for ZIP.
- **Tools differ in other ways.** `lha` lowercased a name that `unar` kept (a synthetic LHA with a generic
  system byte). `unrar`'s listing, unlike its extraction, shows unplaceable bytes as `U+FFFE` plus `U+E0xx`.
  `7z` gives the bytes `U+EF00+byte` for names it could not place (a 7z made from a raw-byte file name), and
  writes them back as raw bytes. `7z` cannot open RAR 1.5. `bsdtar` lists RAR 1.5 names with octal escapes and
  fails to extract it.

## Decision

- **Where the raw bytes come from.** Before an archive is unpacked, Kurator lists it twice with `lsar -j`,
  under `-e IBM437` and under `-e ISO-8859-1`. An entry whose name differs is **stored as bytes**: its raw
  name is the ISO-8859-1 name encoded as Latin-1. An entry whose name is the same is **given** as Unicode, and
  its raw bytes are not known (ADR-0023: not decoded again). The listing is the only source of this
  classification, and it does not depend on which tool unpacks.
- **Which file on disk belongs to which entry.** For files written by `unar`, the name on disk is the ISO
  name, so the entry is found by that name. For files written by another tool, the disk name is the raw bytes
  of a stored entry, or the UTF-8 form of a given entry. Both are looked up the same way. A file that matches
  no entry (the listing failed, a damaged archive) keeps today's behaviour: bytes on disk that are valid UTF-8
  are taken as they are, other bytes are read as cp437, and the raw bytes are recorded as what the disk gave.
- **`unar` is started with `-e ISO-8859-1`** instead of `-e IBM437`. Names on disk are then the lossless view.
  The logical path is derived afterwards from the raw bytes with the encoding of ADR-0023, whose default
  `auto` reads valid UTF-8 as it is and anything else as cp437.
- **The ZIP salvage** reads the UTF-8 flag of each local header. A flagged name is Unicode, other names are
  raw bytes, so the salvage agrees with the listing.
- **The rest of ADR-0023 stands:** an encoding per archive (the owner's choice, rules, `auto`), the
  derived logical path, sensitive patterns matched under two decodings, raw bytes as hex in manifests, and
  `kurator names`.
- **No package, no new parser.** The classification needs only `lsar`, which is in the box (ADR-0024 is not
  needed for it).
- **A change of encoding does not unpack again.** The raw bytes are in the catalog, so the logical path and
  everything below it are rebuilt from them. Only entries that are given as Unicode cannot change.

**Not decided yet**

- **Two listings per archive** cost time on the largest archives. A measurement on the first catalog comes
  before the code is merged. Solid archives are the case to watch (`-jss` skips solid information).
- **Case and separators.** `lha` can change case, and DOS archives may carry backslashes. This ADR leaves
  both as they are.
- **Private-use characters** that `7z` or `unrar` write for bytes they could not place are not mapped back.
  They appear only in a listing from the tool itself, not in the `lsar` listing the classification rests on.

## Consequences

Positive:

- The raw bytes of every name that an archive stores as bytes are known without parsing a header ourselves.
- Archives made on DOS and on Windows can be read in different encodings in one catalog, per archive.
- A ZIP with UTF-8 bytes but no flag is read correctly with the default `auto`.
- The decision does not depend on which tool of the chain succeeds.

Negative / costs:

- One more run of `lsar` per archive, twice, before unpacking. `lsar` is the tool whose output we parse.
- Parsing JSON from `lsar` makes the name classification depend on that tool's output format, which can
  change in a new version. Tests with the archives of this spike guard it.
- Existing catalogs change for some archives: ZIPs with UTF-8 names but no flag get another path than before.
  Rebuilding the paths shows which, and decisions keyed by hash stay.
- Entries given as Unicode keep no raw bytes, so a name that `unar` decoded wrongly cannot be corrected.

## Alternatives considered

- **Our own parsers for RAR, ARJ, LHA and ZIP headers.** Exact, and independent of tools, at the price of
  four parsers for old formats. The listing under two encodings gives the same bytes, so this stays a fallback.
- **A package for headers (ADR-0024).** Possible, but no package found in this spike gives more than `lsar`.
  Nothing was evaluated beyond that.
- **Take raw bytes only from the tools that write them** (`unrar`, `arj`, `lha`, `7z`). Needs a fixed order of
  tools and cannot tell a given name from a stored one, for example a flagged ZIP from one without the flag.
- **Leave `unar` on `-e IBM437`.** Keeps today's paths, and loses the raw bytes for everything `unar` unpacks.

## Related

- ADR-0023 (this fills in what it left open)
- ADR-0002 (the chain of tools: unchanged; `unar` first)
- ADR-0024 (packages: not needed here)
- ADR-0022 (the same principle for texts: the owner decides the encoding, Kurator does not guess)
