# ADR-0001 — Content-addressed catalog with full provenance

- Status: Accepted
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

Personal archives hold many copies. In the reference archive, 13,035 files contain only 7,885 distinct
contents, and the same library sits in dozens of folders and archives, sometimes unchanged and sometimes
edited. The owner needs both views: each find mapped back to its original location, and a new, clean
structure. A plain folder copy or a per-path database cannot express "one content, many locations", and
archives can be nested inside archives.

## Decision

- Store each distinct content once under its SHA-256 in a blob store.
- Keep `occurrence` for files directly in a source, and `archive_member` for files inside an archive. The
  latter is keyed by the archive's hash, so a duplicate archive is unpacked only once.
- Derive a `location` table that expands every path, written as `VOL2/CODE.RAR!/LIB/UNIT.PAS`.
- Use SQLite as the catalog. Everything lives in a `workspace` directory.
- Treat sources as strictly read-only.

## Consequences

Positive:

- Duplicate detection comes with the data model and is exact.
- An exact location for every find is always available, even with the source unmounted.
- Runs can resume, and rerunning is idempotent because each archive is committed once processed.
- Curated output can be regenerated without touching the sources again.

Negative / costs:

- The workspace holds a full copy of all unique content: about the size of the source, and private.
- Exact hashing treats a one-byte difference as a new content. Similarity needs a separate step (ADR-0005).
- The expanded `location` table can grow quickly with heavily duplicated archives.

## Alternatives considered

- **Index paths only and unpack on demand.** Saves disk, but needs the source mounted and repeated
  unpacking, and damaged-archive handling would run on every access.
- **Copy into a deduplicating file system or git-annex.** Solves storage, not the nested provenance
  queries that are the actual requirement, and adds a dependency.

## Related

- ADR-0005 (builds lineages on these contents)
- ADR-0004 (decisions are keyed by this content hash)
