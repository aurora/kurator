# Kurator

Kurator catalogues and curates messy personal archives: decades of backups, old software, your own
source code, letters and images, often inside nested archives.

It unpacks everything recursively and records each file with its exact origin. It proposes who wrote
what and how versions evolved, then lets you confirm in a local web UI. Your sources are only ever read.

**Status:** early, but usable end to end: cataloguing, salvage, review, AI suggestions, package credit,
git export, restore of application folders and a generated tidy archive all work. Expect rough edges and
changes. See the [implementation plan](docs/IMPLEMENTATION_PLAN.md).

## What it does

- **Finds everything:** nested ZIP, RAR, ARJ, LHA and self-extracting archives, recognised by content.
- **Keeps provenance:** identical content is stored once, with every location, such as
  `VOL2/CODE.RAR!/LIB/UTILS.PAS`.
- **Handles damage honestly:** it salvages what it can and flags damaged files. Only checksums prove
  integrity.
- **Reconstructs history:** it groups versions of a file into lineages and separates unrelated files
  that merely share a name. Pascal programs are also analysed for unit dependencies.
- **Lets you decide:** review by importance, compare versions and preview legacy formats such as PCX, TGA, IFF pictures and
  ANSI art. Your decisions survive every recalculation.
- **Proposes with evidence:** an optional AI step (any OpenAI-compatible provider, local first) quotes
  the text it relies on, and Kurator checks the quote. On request it also reads what changed between two related
  files. Sensitive paths never leave your machine.
- **Produces useful output:** a git repository per lineage, restored application folders with the
  original bytes, and a tidy folder tree generated from placements you confirm.

## Setup

The unpack tools run in a [Distrobox](https://distrobox.it/):

```bash
scripts/setup-distrobox.sh
```

`scripts/install-tools.sh` is the single list of required tools, and the setup script runs it inside the box.
`unrar` is non-free and comes from RPM Fusion, which is only enabled inside the box. On a Fedora system without
Distrobox, run `scripts/install-tools.sh` directly.

`kurator check` shows which tools are installed. If one is missing, `scan`, `salvage`, `classify` and `export-git`
say which tool and what stops working, and name the fix. CI runs the tests in a Fedora 44 container with the same
tools (`.github/workflows/tests.yml`).

Describe your archive, so the tool can recognise your own work:

```bash
cp kurator.example.toml kurator.toml
```

## Usage

Run these from the project directory, or pass `--workspace` and `--config`.

```bash
bin/kurator scan NAME=/path/to/source
```

```bash
bin/kurator classify
```

```bash
bin/kurator report
```

```bash
bin/kurator review
```

| Command | Purpose |
|---|---|
| `scan` | Catalogues sources and unpacks archives. It can resume and salvages damaged archives. |
| `salvage` | Retries recovery, for example after adding a tool. |
| `classify` | Rebuilds locations, kinds, authorship proposals and lineages without unpacking again. |
| `report` | Writes `workspace/report/report.md`. |
| `review` | Starts the web UI at <http://127.0.0.1:8737/>. |
| `where NAME` | Shows all versions and locations of a file or unit. |
| `gaps` | Report: contents the catalog could not name, grouped by extension. |
| `ai plan\|check\|suggest\|show` | Optional AI suggestions for authorship: what would be sent, test the provider, ask, open the suggestions. Needs an `[ai]` section. |
| `apps` | Report: where the units, includes and objects of each program are, and what is missing. |
| `coverage` | Report: how far kinds, authorship and credit documents settle the catalog, and where the rest lies. |
| `export-git NAME…` | Writes a git repository per lineage name, one commit per version. With `--project`, program histories with their libraries, as repositories or as one monorepo (`--layout mono`). |
| `restore NAME` | Writes one application as found, with the original bytes and a manifest. |
| `tidy rules\|packages\|libraries\|publishers\|confirm N\|undo N\|build` | The tidy archive: proposals to confirm, then a generated tree with `build --out DIR`. |
| `encodings` | Report: how texts are read, where rules disagree, and where UTF-8 is likely, with rules to copy. See `[encoding]` in `kurator.example.toml`. |
| `names` | Report: which archives hold names with bytes above 127, and how they are read. `names choose HASH ENCODING` and `names reset HASH` set the reading of one archive, `names --backfill` finds the raw bytes of names in archives unpacked before they were kept. See `[names]` in `kurator.example.toml`. |
| `decisions export FILE` | Backs up everything you decided, named or confirmed: decisions, markings, rules, placements, names, publishers, encoding choices, name choices and exceptions. Most are keyed by content hash. |
| `decisions import FILE` | Restores them, also into a rebuilt catalog. Every entry is checked, one that is not valid is skipped and counted, and importing again changes nothing. |

The [guide](docs/GUIDE.md) explains the review, markings and outputs.

Lists show a preview next to them on wide screens. Click a row or use `j` and `k` to move.

Use the year bar and filters above a list to narrow it by period, or to find files without a date and
lineages spanning several years. A `~` marks years estimated from notices in the source.

Review shortcuts: `o` own, `s` shared, `t` third-party, `n` next open lineage.

**Privacy:** `workspace/` contains all unpacked content, including private files, and must not be
published. A decisions export contains hashes, your notes, names, folder paths and the patterns of your rules, but no archive content. Treat it as private too.

## Documentation

- [Guide](docs/GUIDE.md): how to work with Kurator, from sources to reviewed authorship and output
- [AGENTS.md](AGENTS.md): how to work on this project
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md): status and next steps
- [Architecture decisions](docs/adr/README.md): what was decided and why

## License

[MIT](LICENSE)
