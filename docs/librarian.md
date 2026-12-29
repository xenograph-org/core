# Librarian commands (stage 2): the interface

Status: **specification only.** None of these commands is built yet, and none of them is part of the `library`
program: `library move ...` answers "unknown command". This document fixes their arguments, their safe order, how each
is undone and how a half-finished operation is picked up again, so the code can be written against it. What exists
today is `library catalog build` and `library catalog check` (see the catalog's README for the formats).

## Rules every command keeps

1. **A permanent address never names a repository.** `https://xenograph.org/records/<id>/` (and `/events/<slug>/`,
   `/collections/<slug>/` ...) stays the same whatever moves. The catalog decides where it leads: the card says which
   shelf holds the record, and the address index (`where/`) says which reading room shows it.
2. **One ID, once, in the whole library.** A withdrawn or merged ID keeps its card and is never given to a new record.
3. **Cards are generated.** No command edits a card. Commands change the records, `shelves.yaml`, `pins.yaml` and the
   log, then run `library catalog build`; `library catalog check` must give 0 problems before anything is published.
4. **Stacks and rooms are treated alike.** A split, merge or move takes a shelf of either kind and runs the same steps;
   only what "copy", "publish" and "forwarder" mean differs (table below).
5. **Links between topics use permanent addresses**, so moving one topic's records never makes another topic's
   pages stale.
6. **Nothing is published by the command itself.** A step that needs a push or a deployment stops and prints what to
   publish; the next run confirms it and goes on.

| | stacks shelf | room shelf |
|---|---|---|
| copy | the record files (and their write-ups and hosted media) are committed to the target repository, on a branch | the target room is built with the records (`library build site --split-index <catalog>/where --part <room>`) |
| check | `library validate` on the target (with `--known-ids` from the catalog for other shelves' IDs) | the site checks on the target build; every moved page present |
| publish | the branch is merged on the target's `main` | the target room's Pages deployment |
| confirm | the target's `main` holds the files at the logged commit | every moved page answers 200 at the room's address (sampled: all hubs and events, 200 others) |
| forwarder | a line per record in the old repository's `MOVED.md` (record ID, new repository and path); raw file links cannot redirect | the 404 lookup through `where/`, plus a forwarding page for hubs and events at the old room address |
| remove | the files are deleted from the old repository | the old room is rebuilt without them (or retired) |

## The log

`log.jsonl` in the catalog is append-only. Each line is one step:

```json
{"n": 12, "date": "2027-02-03", "op": "move", "ids": ["doc-x", "rpt-y"], "from": "ufo-1940s", "to": "ufo-shared", "state": "started", "by_rule": null}
{"n": 13, "ref": 12, "date": "2027-02-03", "state": "copied", "commit": "<target commit>"}
{"n": 14, "ref": 12, "date": "2027-02-04", "state": "published", "url": "<where it is live>"}
{"n": 15, "ref": 12, "date": "2027-02-04", "state": "flipped", "catalog_commit": "<catalog commit>"}
{"n": 16, "ref": 12, "date": "2027-02-04", "state": "forwarded"}
{"n": 17, "ref": 12, "date": "2027-02-05", "state": "done", "removed_commit": "<old shelf commit>"}
```

- `n` increases by one per line. A step line has `ref` = the `n` of the operation's first line and adds only what the
  step learned; the operation's state is that of its latest line.
- States, in order: `started`, `copied`, `published`, `flipped`, `forwarded`, `done`; or `undone`.
- An operation affects the cards only when it is `done` (earlier locations) or, for withdraw and merge-ids, when it
  is `done` (the card's status). `library catalog check` refuses a step whose `ref` names no operation, IDs without a
  card and shelves not in `shelves.yaml`.

## The safe order of a move

Every command that moves records (move, split, merge, and the record side of add-shelf) runs these steps, each one
logged before the next starts:

1. **Copy and check** (`copied`). Copy the records to the target shelf; check the target (validate or site checks).
   The old copy stays live and the address still leads to it.
2. **Publish and confirm** (`published`). The target is published (a merge or a deployment); the next run confirms that every moved
   record is there (table above). Until then nothing points at the target.
3. **Flip the card and the permanent address** (`flipped`). Update `shelves.yaml` / `pins.yaml` if the rule changed,
   run `library catalog build` and `library catalog check` (0 problems), publish the catalog and the front desk's
   address index. From now on the permanent address leads to the target.
4. **Leave a forwarder** (`forwarded`). The old location forwards (table above), so old links and bookmarks still
   arrive.
5. **Remove the old copy and log it** (`done`). Delete the records from the old shelf, publish that, and write the
   `done` line with the commit. The cards now carry the old shelf in `earlier`.

At every step both copies are complete, so a reader always reaches a full page: before step 3 at the old place,
after it at the new one.

## Picking up a half-finished operation

Any librarian command first reads the log. If an operation is not `done` or `undone`, the command refuses to start a
new one and says which is open. `library <op> --resume <n>` continues operation `n`: it checks the postcondition of the
last logged step (for `copied`: the target commit holds the records and passes its check; for `published`: the
records answer at the target; for `flipped`: the catalog's `where/` leads to the target; for `forwarded`: the
forwarders answer) and runs the next step. If the postcondition no longer holds (the target was reverted), it
stops and says so; nothing is repeated blindly. Each step is idempotent: running it twice gives the same state.

## Undoing

`library <op> --undo <n>` walks back from the operation's latest state and logs `undone`:

| reached | undo |
|---|---|
| `started`, `copied` | delete the target branch or build; nothing was published |
| `published` | unpublish or leave the target copy unused; the address still leads to the old copy |
| `flipped`, `forwarded` | restore `shelves.yaml` / `pins.yaml`, rebuild and publish the catalog (the address leads back), drop the forwarders, then remove the target copy |
| `done` | not undone in place: run the inverse operation (a move back, a merge for a split) as a new operation, so the history stays readable |

## Commands

All commands take `--catalog DIR` (the catalog checkout), `--stacks NAME=PATH` for each stacks shelf they touch, and
`--dry-run` (print the plan and the log lines it would write; the default when `--apply` is not given).

### add-shelf

`library add-shelf --catalog DIR --name NAME --kind stacks|room|front --topic TOPIC --holds TEXT
[--rule FROM:TO | --rule shared] [--limit-mb N] [--limit-files N] [--alarm-mb N] [--base PATH]`

Adds a shelf with status `planned` to the end of `shelves.yaml` (room codes in `where/` are positions: never insert or
reorder). Refuses a name used before (in `shelves.yaml` or in the log). Then, when the repository exists and is
published: `--open NAME` sets status `open`. A new room whose rule takes records from other rooms is followed by a
`split` (the records move by the safe order above). Undo: remove the entry while it is `planned`; once `open`, retire
it (status `retired`, kept for its old addresses).

### move

`library move --catalog DIR (--ids ID[,ID...] | --ids-from FILE) --to SHELF [--pin]`

Moves records to another shelf of the same kind and topic. A move between rooms needs `--pin` (it becomes a pin in
`pins.yaml`, because the rule would put the records back); a move between stacks shelves changes where the files
live. Logged with `ids`, `from`, `to`. Undo: the table above; after `done`, a move back.

### split

`library split --catalog DIR --shelf NAME --into NEW1[,NEW2...] (--at YYYY[-MM] | --rule-file FILE)`

Splits one shelf into two or more. Rooms are cut by date (`--at 1947` gives `..-1946` and `1947-..`). Stacks are
split by a rule over the records (`--rule-file`: a topic, a date range or a list of record folders); the same rule
format is accepted for rooms. The new shelves are added (`add-shelf`), the old one becomes `retired` at `done`. Logged
with `from` = the old shelf and `into` = the new ones; the build gives every card in the new shelves the old one in
`earlier`. Only needed above the limits in `shelves.yaml` (rooms 1,000 MB, alarm at 700 MB; stacks 150,000 files or
1 GB).

### merge

`library merge --catalog DIR --shelves A,B[,...] --into NAME`

The inverse of split: several shelves of one kind and topic become one (a new shelf, or one of them). The sources are
retired at `done`. Logged with `from` = the list and `into`. Undo: after `done`, a split.

### checkout

`library checkout --catalog DIR [--edition NAME] [--shelves A,B] --out DIR`

Gets the shelves an edition (or the current catalog) names, at the commits it records, into one working folder:
core at its pinned version, the stacks checkouts, the catalog. Read-only: it writes no log line and moves nothing; it
gives everything needed to build or check one topic. Undo: delete the folder.

### inventory

`library inventory --catalog DIR [--stacks NAME=PATH ...] [--rooms URL|DIR ...] [--json OUT]`

Stocktaking: compares the cards with what is on every shelf. Stacks: `catalog check --stacks`. Rooms (published sites
or local builds): every live card's page exists in its room, no room holds a page of a record it does not own, sizes
against the limits (the measured size replaces the estimate in `catalog.json` when given with `--room-sizes`). Writes
a report and an `inventory` log line with the counts; changes nothing else.

### withdraw

`library withdraw --catalog DIR --ids ID[,ID...] --reason TEXT`

Takes a record out of the library (a privacy or legal request, a record entered by mistake). Steps: remove the
record from its stacks shelf (and every reference to it, or the validator refuses the stacks), rebuild the room
without its page, then log `done` with `cards: {id: {type, title}}` so the card stays with status `withdrawn` and the
ID stays reserved. The permanent address shows a short notice page ("this record was withdrawn"), never the old
content. A withdrawal for privacy keeps the card's title generic (`cards.<id>.title` is written by the command, not
copied from the record). Undo: restore the record from history and log `undone`; the card is live again with the same
ID.

### merge-ids

`library merge-ids --catalog DIR --keep ID --drop ID[,ID...] --reason TEXT`

Two records turn out to be the same thing. The kept record takes over what the dropped ones said (as a normal record
edit, reviewed); every reference to a dropped ID is rewritten to the kept one; the dropped records are removed. Logged
`done` with `into` = the kept ID: each dropped card gets status `merged` and `merged_into`, and its permanent address
forwards to the kept record. Undo: restore the dropped records and references from history, log `undone`.

### edition

`library edition --catalog DIR --name NAME`

A combined release of the library: writes `editions/<NAME>.json` in the catalog with the core version, each shelf's
commit or tag (stacks and rooms) and the catalog commit, and tags the catalog `NAME`. Citations
`xenograph:<id>@<release>` keep working: old citations name a tag of the UFO stacks repository (its tags stay with
it); new ones may name a topic's own tag or an edition. Refused while an operation is open. Undo: delete the tag and
the file before they are published; a published edition is permanent.

## What stage 2 needs from stage 1

- `library catalog build` and `library catalog check` (with `--stacks`) as they are; the formats in the catalog
  README (format 1).
- `site/split.py` reading the catalog's `where/` folder as the build index, so a room is built from the catalog
  (`library build site --split-index <catalog>/where --part <room>`).
- Per-part `check_site` and the cross-part link check (`library split check-trial` is the start of one).
- The front desk built from part summaries (planned in the trial's plan, section 4.4; not built yet).
