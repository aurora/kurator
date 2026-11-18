# ADR-0020 — The tidy archive is a generated tree from confirmed placements

- Status: Accepted
- Date: 2026-11-18
- Deciders: Harald Lapp (owner)

## Context

The owner cannot keep order on a disk, and does not want to. The plan has a milestone for a tidy archive of
all contents: own projects, libraries, third-party code, music, graphics, documents, system files.

`kurator coverage` measured the first archive. Of 13 826 contents, 10 268 have no authorship (credit
documents apart): 4 151 lie in the scope of a credit document (ADR-0017), 6 117 do not. Those 6 117 lie in 796
archives and folders, and the biggest are trees that belong together, such as a FreeDOS tree with over 800
contents. 4 804 contents lie in more than one place, and the file names of different contents collide in
every kind: `TEST.PAS` stands for 38 contents, `MWORDS.TPU` for 27 versions. The whole catalog is 0.48 GiB when
each content is stored once.

Three outputs now exist or are planned: git repositories for reading the history (ADR-0018), restored
application folders for building (ADR-0019), and this tidy archive for keeping and browsing.

## Decision

**The order lives in the catalog**

- The tidy archive is a **generated tree**. It is built from the catalog, can be rebuilt at any time, and is
  never edited by hand. Sources are not touched (invariant 1).
- The owner keeps no order on disk. New material goes anywhere, `scan` takes it in, the review proposes where
  it belongs, the owner confirms, and the tree is generated again.
- The owner does not work in this tree. Code that is developed further moves to a git repository at the
  cut-over point of ADR-0006.

**A placement belongs to a content**

- Each content has at most one **placement**: a category, and the fields that category needs, such as a
  project, a publisher, a package. It is keyed by the content hash and stored like a decision (ADR-0004),
  because it is the owner's input. It survives every rebuild.
- Each content lies **once** in the tree, at its placement. The manifest names all its original places
  (invariant 2). Contents with the same bytes are one file.
- Inside a package the original layout is kept, as `restore` does (ADR-0019). Applications are put together
  again with `restore`, not copied into the tidy tree.
- A package whose contents belong to different categories is split by content. The owner's decision for a
  content beats a rule, and a rule beats a proposal.

**Categories**

- A category is a path with fields: `Own/Projects/{project}`, `Own/Libraries/{library}`,
  `Third-party/{publisher}/{package}`, `Music/{package}`, `Graphics/{package}`, `Documents/{package}`,
  `System/{product}`, `Private`, `_Unsorted`, `_Backups`. These names are the default. The owner changes
  names and layout in `kurator.toml`, in any language (ADR-0008).
- Versions of one lineage (ADR-0005) are placed in a folder per version, `<name>/<number>/`, so that files
  with the same name do not collide. The readable history is the job of the git export.

**How a placement is proposed**

- **By authorship and kind.** Own source becomes part of a project or a library. Third-party contents go to
  `Third-party`. Music, images and documents go by their package.
- **By package.** A list per package, in the style of ADR-0017: the proposed category, every content with a
  checkbox, confirm and remove.
- **By path.** A rule in `kurator.toml` or made in the review: a pattern over the logical path and the
  category it suggests, for example everything below `FDOS/` as `System/FreeDOS`. Before it is saved, it shows
  how many contents it covers and a sample. Its hits are proposals until confirmed, and the owner can remove
  single contents, which are remembered as exceptions (ADR-0012).
- Nothing is placed without the owner's confirmation. Contents with no placement go to `_Unsorted`.

**Projects and libraries**

- A project is proposed from an application snapshot (ADR-0019) and is named after its program. A unit that
  several programs use is proposed as a library. The owner confirms and renames.

**Publishers**

- A publisher is a name. It comes from the owner's markings (`owner`, `origin`) and credit documents. Different
  spellings of one name are joined by a list in `kurator.toml`: the name, and the spellings that belong to it.
  Without a publisher, third-party contents go to `Third-party/_unknown/{package}`.

**The output**

- `kurator tidy --out DIR` writes the tree. It copies the original bytes, checks each against its hash and
  never converts anything. `--link` makes hard links where the file system allows it.
- A manifest lists every file: hash, target path, category and its original places. A dry run shows the
  tree, the counts, collisions and what is left out, and writes nothing.
- The target must be empty or missing. A tidy run never changes an existing folder.
- If two different contents would get the same path, both are written, the second with the start of its hash
  in the name, and the manifest says so. Nothing is overwritten.
- Damaged contents are not written (invariant 5). **Contents under a sensitive path are left out**, because
  the tree may be published (invariant 7). With `--include-private` they are written to `Private/` and marked
  in the manifest.

**Not decided yet**

- How the list of publishers is built: from the most common marking texts in a review list, or by hand.
- Whether compiled output (`.TPU`, `.OBJ`) and backups stay with their package or go to `_Backups`.
- Whether placements are exported and imported with the decisions, and how a placement for contents that
  are not yet in a catalog is carried over.
- Which of the version folders of a library belong in the tree when a lineage is long.

## Consequences

Positive:

- The owner confirms proposals and keeps no order. A new import changes only what is new.
- One path rule can settle whole trees, such as the FreeDOS tree, where the report shows most of the 6 117
  contents without authorship.
- Every file in the tree carries its origin and hash, and the tree can be checked and rebuilt.
- Applications are not copied into the tree, so a content has one home and nothing is duplicated.

Negative / costs:

- The owner must make many confirmations at first. Rules and package lists reduce it, but the unknown part is
  large.
- "Each content once" means a package no longer lies complete in one folder. Whoever wants to build needs
  `restore`, not a copy of the folder.
- A placement is human input and survives rebuilds. A wrong rule that was confirmed has to be undone content
  by content, or by an exception.
- The names of publishers and projects are the owner's work. A wrong merge of two publishers is easy to make.
- The version folders make the tree deeper and less friendly for browsing than a flat folder.

## Alternatives considered

- **Keep packages whole and copy shared files into each.** Complete folders, but the same content many times
  and no tidy overview. The restore command already assembles packages.
- **Let the owner order the real disk.** The problem the owner described, and no rebuild.
- **Place by kind only.** Simple, but names collide in every kind and the origin is lost.
- **Place automatically.** Fast, but a wrong rule would silently move thousands of files, against invariant 6.
- **Fixed categories in the code.** Easier to build, but they would be one person's order (ADR-0008).
- **A database view without a tree.** The review already is one. The owner wants folders.

## Related

- ADR-0001 (contents, places and the manifest)
- ADR-0004 (placements are human input, keyed by content hash)
- ADR-0005 (lineages and their versions)
- ADR-0006 (git repositories for further development, and the cut-over)
- ADR-0008 (categories, publishers and rules are the owner's configuration)
- ADR-0012 (rules and their lists to confirm)
- ADR-0017 (packages and their scope)
- ADR-0019 (restore assembles applications)
