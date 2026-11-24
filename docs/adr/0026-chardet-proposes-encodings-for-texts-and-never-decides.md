# ADR-0026 — chardet proposes encodings for texts and never decides

- Status: Accepted
- Date: 2026-11-24
- Deciders: Harald Lapp (owner)

## Context

ADR-0022 made the encoding of a text the owner's decision, with rules and a default, and left detection out:
a detection library is a dependency (ADR-0007) and guesses wrong without telling. `kurator encodings` proposes
rules from one signal only, texts that are valid UTF-8. ADR-0024 then allowed packages in the distrobox under
conditions, and ADR-0025 settled names, so detection for texts is the one open question that ADR-0022 named.

A spike tried `chardet` 7.7.0 and `charset-normalizer` 3.5.3 in a throwaway virtual environment. Nothing was
added to the project. What it showed:

- **Prose in other encodings.** Twenty-two texts of about 400 bytes in German, French, Polish, Russian, Greek,
  Japanese and Turkish, written in cp437, cp850, cp852, cp866, cp1250 to cp1254, KOI8-R, Shift-JIS, EUC-JP and
  UTF-8. `chardet` named 20 correctly (19 with 150 bytes). The two misses were cp850 read as cp437, which
  decode the same for texts with German or French accents. `charset-normalizer` named 14. Confidence for
  these texts was between 0.34 and 1.0, median 0.63.
- **The first archive.** Of 2 462 texts with bytes above 127, `chardet` said cp437 for 1 377, gave no answer for
  213 and named encodings such as tis-620, cp862 and iso8859-3 for the rest. The samples looked at are clearly
  cp437 (box drawing, ANSI art, umlauts). Confidence was low: a mean of 0.16 for the cp437 verdicts and below
  0.1 for the others. From 0.5 up, 381 verdicts remain: 213 "no answer", 139 cp437, 4 UTF-8 (5 texts are valid
  UTF-8), and a few others (7 UTF-16, 6 Latin-1, 4 cp866) that nobody has checked. `charset-normalizer` named
  cp932 for 393 of these DOS texts.
- **File names.** Names are too short. `B\xF6RSE.JPG` came out as cp424 with confidence 0.01, and all names
  together as Windows-1251 with 0.02.
- **Licence.** chardet 7.x declares 0BSD, `charset-normalizer` MIT. chardet 7 is a rewrite that carries the
  name of the older LGPL project, and how that rewrite was relicensed has been disputed publicly. That is a
  point to watch, not a legal opinion.

So on prose in another encoding `chardet` works, and on the DOS archive, which this tool was made for, a
verdict with low confidence is noise. That fits a proposal, which the owner reads, and does not fit a decision.

## Decision

- **chardet is a source of proposals in `kurator encodings`, nothing else.** It never sets an encoding, never
  runs in `classify`, the review or the git export, and is never used for names (ADR-0023, ADR-0025).
- **What it looks at.** The first 64 KB of each text, as `kurator encodings` samples today. Only a verdict with
  a confidence of 0.5 or more counts. The verdict is taken as the canonical codec name.
- **When a proposal appears.** For a group of texts (an archive or folder near the top, as today) when at
  least three texts carry the same verdict, those make up at least 80 % of the texts with a verdict of 0.5 or
  more, and the verdict differs from the encoding in use. UTF-8 stays on the existing, stricter check: valid
  bytes, not a statistical verdict. The proposal is a `[[encoding.rules]]` block to copy, as for UTF-8, and it
  names the verdict as "chardet's guess" with the number of texts and the mean confidence.
- **The owner sees what changes.** Each proposal shows a line of one text decoded under the encoding in use and
  under the proposed one, so the choice does not rest on a name alone.
- **The package.** It comes under ADR-0024: installed by `scripts/setup-distrobox.sh`, pinned to an exact
  version with hashes, with the reason in a comment. The distribution's own package is, as far as known, an
  older release under the LGPL, and was not tested here. The exact way the installed package reaches
  `python3 -I` (a virtual environment in the box, whose interpreter `bin/kurator` and the test commands use) is
  settled when this is built.
- **Untrusted content, as ADR-0024 asks.** It gets at most 64 KB of bytes and returns a name and a number. It
  opens no files, writes nothing and runs nothing from the content. Run time is bounded by the sample size:
  the spike took 5.6 s for 2 462 texts. It runs under `-I`.
- **`charset-normalizer` is not used.** It was worse on every test here.
- **No proposals are shown if the package is missing.** The setup script is the one list of tools, and a
  missing package is an error at the start of `kurator encodings`, not a silent change of the report.

**Not decided yet**

- **The thresholds** (0.5, three texts, 80 %) come from one DOS archive and from synthetic texts. They are a
  guess until the test with an archive from another era or platform, which was set aside (plan, M6). Until
  then the proposals are unproven for what they are for.
- **Which wheel** (pure Python or compiled) is installed. The result must not depend on it, and a test with
  the spike's texts guards that.
- **UTF-16 and other verdicts** that are not an 8-bit encoding. They are probably not proposed as rules,
  since a rule for them reads whole texts differently. This is left until real cases exist.

## Consequences

Positive:

- Archives from other countries and eras get proposals for rules that Kurator could not make before, such as
  cp1251 or Shift-JIS, without reading every text by hand.
- The owner stays the one who decides, as in ADR-0022, and sees both readings before a rule is written.
- On the first archive almost nothing is proposed, which is right, since the default is correct there.

Negative / costs:

- A dependency that reads untrusted bytes, with a supply-chain risk, and a version pinned by hash that has to
  be updated by hand.
- A proposal can be wrong. The thresholds reduce that and cannot remove it, and cp437 against cp850 cannot be
  told apart for texts with few distinguishing letters.
- chardet 7 is new and its history is disputed. If it goes away or changes licence, the proposals go, and
  nothing else in Kurator depends on it.
- The way `python3 -I` finds the package adds a step to the launch script and to the test commands.
- More to explain in the README: a proposal says "guess", and the confidence is not a probability.

## Alternatives considered

- **Leave detection out.** Keeps the code self-contained, and keeps the owner writing rules for foreign
  archives by hand. Not wrong, and chosen again if the test with a foreign archive shows no value.
- **`charset-normalizer` (MIT).** Simpler licence, but 14 of 22 on the synthetic texts and cp932 for DOS texts.
- **Apply the verdict automatically above a confidence.** The first archive shows verdicts that look
  confident enough in a few cases and are wrong. A wrong encoding changes markings, analysis and lineages
  (ADR-0022). Rejected.
- **Detection for names.** Too short, and the archive's own evidence (ADR-0025) is better. Rejected.
- **Own statistics for a few code pages.** Would need tables for each language and era, which is what the
  library already has. Rejected.
- **The distribution's package.** Kept as an option if its version is recent enough. Not tested.

## Related

- ADR-0022 (text encoding is the owner's choice; this adds proposals and keeps that rule)
- ADR-0024 (the package comes under its conditions: the box, a pin, a section on untrusted content)
- ADR-0007 (the rule on packages that ADR-0024 relaxed)
- ADR-0023, ADR-0025 (names: detection is not used there)
