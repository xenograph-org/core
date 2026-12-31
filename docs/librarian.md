# Librarian commands (stage 2)

Status: **built** (toolkit 0.2.12). This document gives each command's arguments, the safe order, how an operation is
undone and how a half-finished one is picked up again. Where the built commands differ from the first specification,
the section says so under "Differences from the first specification" at the end.

## Rules every command keeps

1. **A permanent address never names a repository.** `https://xenograph.org/records/<id>/` (and `/events/<slug>/`,
   `/collections/<slug>/` ...) stays the same whatever moves. The catalog decides where it leads: the card says which
   shelf holds the record, and the address index (`where/`) says which reading room shows it.
2. **One ID, once, in the whole library.** A withdrawn or merged ID keeps its card and is never given to a new record.
3. **Cards are generated.** No command edits a card. Commands change the records, `shelves.yaml`, `pins.yaml` and the
   log, then run `library catalog build`; `library catalog check` must give 0 problems before anything is published.
4. **Links between topics use permanent addresses**, so moving one topic's records never makes another topic's
   pages stale. A room links its own records inside the room and every other record by its permanent address; the
   front desk links permanent addresses only.
5. **Nothing is published by the command itself.** Commands work on local checkouts and never push. A step that needs
   a push or a deployment stops (exit code 3), prints what to publish and writes it to `<work>/op-<n>/waiting.json`
   (`publish`: site name to staged folder; `remove`: sites to take down); `--resume N --apply` confirms it and goes on.
6. **Dry run by default.** Every command prints its plan and the log lines it would write; `--apply` acts.
7. **One operation at a time.** A new operation is refused while another is not `done` or `undone`.

Exit codes: 0 done, 1 problems found, 2 refused or failed, 3 stopped until something is published.

Common options: `--catalog DIR` (the catalog checkout), `--stacks NAME=PATH` for each stacks checkout,
`--sites DIR|URL` (the published sites: a folder holding `front/` and one folder per room or generated repository,
or the published address), `--work DIR` (staged builds; default `library-work` beside the catalog), `--search` (build
rooms with their search index), `--apply`, `--resume N`, `--undo N`, `--until STATE` (stop after that step; it is
logged; go on with `--resume`). `XENO_LIBRARY_DATE=YYYY-MM-DD` fixes the date written in log lines (for rehearsals).

| | stacks shelf | room shelf |
|---|---|---|
| copy | the change is committed on a branch `library/op-<n>` in a worktree of the stacks checkout | the receiving room is built from the proposed catalog |
| check | `library validate` on the branch, with the catalog's other IDs (and `--known-ids` files) as known IDs: the change may add no error (errors already on the commit the branch starts from are reported, not blamed on it) | `library check-room` on the build; every moved page present |
| publish | the branch is merged into the checkout's branch | the room's Pages deployment |
| confirm | the checkout's branch holds the branch's commit | every moved page answers at the room's address |
| forwarder | a line per record in the old repository's `MOVED.md`; raw file links cannot redirect | a forwarding page at each old room address (all moved records, not only hubs) |
| remove | the files are deleted from the old repository | the old room is rebuilt without them |

## Shelves of kind `generated`

Besides `stacks`, `room`, `front` and `catalog`, `shelves.yaml` knows `generated`: a repository built from the
others, served as a project site under the library's address.

```yaml
- {name: api, kind: generated, status: open, serves: /api/, from: rooms, holds: "...", limit: {mb: 1000, alarm_mb: 700}}
```

- `serves` must be `/<name>/`; `from` is `rooms` (built from the rooms' records) or `catalog`.
- A room or generated shelf may not be named like a folder of the front desk (`events`, `search`, `browse` ...):
  a project site and an organization-site folder of the same name collide. `library catalog check` refuses it.
- `catalog.json` gives each generated shelf an estimated size (`api` about 4,500 bytes per live card, `data` about
  3,050, `records` about 760); `library inventory` measures the real one and warns above `alarm_mb`.
- When a generated shelf is open, `where/parts.json` names it (`"generated"`) and gives the record address
  (`/api/v1/records/{file_id}.json`); rooms then leave `/api/` and `/data/` links as they are.

The three generated repositories: `api` (the front desk's `/api/`, each room's `api/v1/records/`, the catalog's
`where/` as `v1/where/`), `data` (the JSON under `/data/` from the front desk and the rooms) and `records` (a forwarding
page at `/records/<id>/` for every live record that has no page of its own on the front desk, the notice page of
withdrawn records, the forwarders of merged ones, and the `/records/` index).

## The log

`log.jsonl` in the catalog is append-only. Each line is one step:

```json
{"n": 12, "date": "2027-02-03", "op": "move", "ids": ["doc-x", "rpt-y"], "from": "ufo-1940s", "to": "ufo-shared", "state": "started"}
{"n": 13, "ref": 12, "date": "2027-02-03", "state": "copied", "moving": {"doc-x": "ufo-shared"}, "build": {"ufo-shared": "<tree digest>"}}
{"n": 14, "ref": 12, "date": "2027-02-04", "state": "published", "url": {"ufo-shared": "<room address>"}}
{"n": 15, "ref": 12, "date": "2027-02-04", "state": "flipped"}
{"n": 16, "ref": 12, "date": "2027-02-04", "state": "forwarded"}
{"n": 17, "ref": 12, "date": "2027-02-05", "state": "done"}
```

- `n` increases by one per line. A step line has `ref` = the `n` of the operation's first line and adds only what the
  step learned; the operation's state is that of its latest line.
- States, in order: `started`, `copied`, `published`, `flipped`, `forwarded`, `done`; or `undoing` (one line when an
  undo starts, with `reached`, then one per undo step with `step`) and `undone`.
- A move, split or merge affects the cards from `flipped` on (the card names the new shelf; the old one is in
  `earlier`). A withdraw or merge-ids ends the card (status `withdrawn` / `merged`) from `flipped` on.
- The flip's log line and the edited `shelves.yaml` / `pins.yaml` are committed to the catalog together.

## The safe order

Every command that moves records runs these steps, each one logged before the next starts:

1. **Copy and check** (`copied`). Build or commit the records at the target; check it. The old copy stays live and
   the address still leads to it.
2. **Publish and confirm** (`published`). Stop until the target is published; the next run confirms that every
   moved record is there. Until then nothing points at the target.
3. **Flip** (`flipped`). Edit `shelves.yaml` / `pins.yaml`, write the log line, rebuild the cards and check them
   (0 problems), commit the catalog.
4. **Publish the address index and leave forwarders** (`forwarded`). Rebuild the front desk and the generated
   repositories from the new catalog and stop until they are published: from now on the permanent address leads to
   the target. Then rebuild the room(s) the records left, with a forwarding page at each old address, and stop
   until that is published. For rooms, the forwarders and the removal of the old pages are one build.
5. **Confirm and log** (`done`). Confirm the old pages are gone and the forwarders answer; log `done`; rebuild the
   catalog.

At every step a reader reaches a full page at every permanent address: before the front desk is republished at the
old place, after it at the new one; the old room keeps its pages until the forwarders replace them.

## Picking up a half-finished operation

`library <op> --resume <n> --apply` checks the postcondition of the last logged step (for `copied`: the staged build
is still there; for stacks, the branch still holds the logged commit; for `published`: the pages answer at the target; for `flipped`: the cards lead
to the target) and runs the next step. If the postcondition no longer holds, it stops and says so; nothing is
repeated blindly. Each step is idempotent.

## Undoing

`library <op> --undo <n> --apply` walks back from the reached state, logging each undo step:

| reached | undo steps |
|---|---|
| `started`, `copied` | drop the staged builds or the branch (`work-removed`); nothing was published |
| `published` | republish the receiving rooms as they were (`targets-restored`), drop the work |
| `flipped`, `forwarded` | restore the source rooms (`sources-restored`), restore `shelves.yaml` / `pins.yaml` and rebuild the cards, front desk and generated repositories (`catalog-restored`), restore the targets, drop the work |
| `done` | not undone in place: run the inverse operation (a move back, a merge for a split) as a new operation. Withdraw, merge-ids, add-shelf and edition are the exceptions: they are undone in place |

Stacks undos revert on a branch `library/op-<n>-undo` (merged like any other change); nothing in the history is
rewritten. A stacks undo restores the cards, then the rooms, then the front desk and generated repositories (which
are built from the rooms). The end state after an undo is the same, byte for byte, as never having started, except
that `catalog.json` names the stacks commit it was built from, which is now the revert commit (and the log, which
only grows).

## Commands

### add-shelf

`library add-shelf --name NAME --kind stacks|room|front|generated --topic TOPIC --holds TEXT [--rule FROM:TO |
--rule shared] [--limit-mb N] [--limit-files N] [--alarm-mb N] [--base PATH] [--from rooms|catalog]`

Adds a shelf with status `planned` to the end of `shelves.yaml` (room codes in `where/` are positions: never insert or
reorder). Refuses a name used before (in `shelves.yaml` or in the log), a name of a front-desk folder, and a new room
whose rule would take records that other rooms hold (use `split`). `library add-shelf --open NAME` sets a planned
shelf `open` once its repository exists and is published. Undo: removes the entry while it is `planned`.

### move

`library move (--ids ID[,ID...] | --ids-from FILE) --to SHELF [--pin --reason TEXT] [--known-ids FILE]`

Moves records to another shelf of the same kind and topic. Between rooms it needs `--pin` (a pin in `pins.yaml`,
because the rule would put the records back). Between stacks shelves the files move (with their write-ups and hosted
pictures): the target gets them on a branch, and at `done` the source loses them and gains `MOVED.md` lines.

### split

`library split --shelf ROOM --into NEW1,NEW2 --at YYYY[-MM]`

Splits a room in two at a date: NEW1 takes the years before `--at`, NEW2 the rest. The new rooms are added, the old
one becomes `retired` at the flip, and every card gets the old room in `earlier`. Needed only above the room limits
in `shelves.yaml` (1,000 MB, alarm at 700 MB).

### merge

`library merge --shelves A,B[,...] --into NAME`

The inverse of split for rooms: the rooms become one (a new room, one of them, or a retired room of the topic). The
sources are retired at the flip.

### checkout

`library checkout [--edition NAME] [--shelves A,B] --out DIR`

Gets the stacks an edition (or the current catalog) names, at the commits it records, into one folder, with the
catalog at the edition's tag. Read-only: it writes no log line.

### inventory

`library inventory [--rooms NAME=DIR|URL ...] [--json OUT]`

Stocktaking: compares the cards with every shelf. Catalog and stacks: `catalog check --stacks` (a card that differs
from what the records give is found). Rooms (local builds, or a sample of a published room): every live card's page
exists in its room, no room holds a full page of a record it does not own, sizes against the limits. Generated
repositories: within their limits, and `records` has a page at every permanent address under `/records/` that needs
one. With `--apply` it writes an `inventory` log line with the counts; it changes nothing else.

### withdraw

`library withdraw --ids ID[,ID...] --reason TEXT [--privacy | --title TEXT] [--known-ids FILE]`

Takes records out of the library (a privacy or legal request, a record entered by mistake). The records and every
reference to them are removed from the stacks on a branch (the validator must pass), the rooms are rebuilt without
their pages, and the card stays with status `withdrawn`; the ID stays reserved. The permanent address shows a short
notice, never the old content. `--privacy` gives the card a generic title; `--title` sets it. Undo (also after
`done`): reverts the stacks change and rebuilds; the card is live again with the same ID.

### merge-ids

`library merge-ids --keep ID --drop ID[,ID...] --reason TEXT [--known-ids FILE]`

Two records turn out to be the same thing. Every reference to a dropped ID is rewritten to the kept one and the
dropped records are removed (one stacks commit, validated). Each dropped card gets status `merged` and
`merged_into`; its permanent address forwards to the kept record. What the dropped record said that the kept one
does not is a normal, reviewed record edit before the merge. Undo (also after `done`): reverts the commit.

### edition

`library edition --name NAME`

A combined release: writes `editions/<NAME>.json` (the core version, each stacks shelf's commit, the catalog commit)
and tags the catalog `NAME` locally. Refused while an operation is open. Undo: deletes the tag and the file; once
published, an edition is permanent.

### reserve, release

`library reserve (--id ID | --date YYYY-MM-DD --place TEXT) --holder LABEL [--days N] [--note TEXT]`,
`library release ... --holder LABEL [--force]`

Before a case is written up, it is reserved so two contributors do not write the same one: a file
`reservations/<key>.json` in the catalog (`key`, `holder`, `since`, `expires`; 14 days by default). The holder is a
neutral label (a branch or work item), never a person's name. Reserving commits the file; two reservations of the
same case made at the same time both add the same new file, so the second push is refused by the remote and its
rebase stops on the conflict. `library catalog check` reports expired reservations and two of the same case.

### wants

`library wants add --kind pages|source|case|check|other --title TEXT [--about ID,ID] [--note TEXT]`,
`library wants list [--kind K] [--status open|closed|all] [--json]`, `library wants close WANT-ID [--note TEXT]`

What the archive still needs: one file per want, `wants/want-<slug>.json`. `catalog check` checks their form and that `about`
names cards.

### assemble, check-room, check-library

- `library assemble --out DIR [--rooms A,B] [--rooms-only]` builds the rooms, the front desk and the generated repositories from the
  catalog into a folder of sites (what each repository publishes). Not an operation: no log line.
  `--rooms-only` stops after the rooms (what a reading room's own workflow needs).
- `library check-room --room NAME --site DIR` checks one room's build: the site's one-page checks, the pages the
  catalog gives the room (all present, no strays) and every link from it across the library.
- `library check-library --sites DIR` checks every link in every site (rooms, front desk, generated repositories) and
  that every permanent address of every card reaches a full page (or the withdrawn notice, or the merged forwarder).

The front desk is built from the rooms' records: `library build site --from-room DIR` (repeatable) reads each room's
`api/v1/records/`, so no stacks checkout of the records is needed (a checkout still gives `AGENTS.md`, `SOURCING.md`,
`VERSION`, `README.md` and the docs).

## Differences from the first specification

- Cards change at `flipped`, not at `done`; a withdrawn or merged card ends at the flip, so the address and the card
  agree from that moment.
- For rooms, steps 4 and 5 publish one build of the old room (forwarders in place of the moved pages): a second
  deployment would only remove what the first replaced.
- Every moved record gets a forwarding page in its old room, not only hubs and events: room pages are static, and a
  404 lookup would need the old room to know the new one anyway.
- Split and merge are built for rooms only. A stacks shelf can give records to another with `move` (a list of IDs,
  one source shelf at a time); a rule-based stacks split is not built.
- The undo walk is logged step by step (`undoing`), so an undo that stops can be resumed too.
- A stacks change must add no validation error rather than leave 0 errors: a shelf that already has errors (records
  that cite another shelf's write-ups, say) must still be able to withdraw a record for a privacy request.
- `generated` shelves, reservations, wants, `assemble`, `check-room` and `check-library` are new.
