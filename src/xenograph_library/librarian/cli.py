"""Arguments of the librarian commands (docs/librarian.md). Every command that changes something prints its plan
unless --apply is given; it works on local checkouts and never pushes. Exit codes: 0 done, 1 problems found,
2 refused or failed, 3 stopped until something is published (run again with --resume N)."""
import argparse
import os
import sys

from xenograph_library.librarian import common, engine

COMMANDS = {
    "add-shelf": "add a shelf to the shelf list (planned); --open NAME once it exists",
    "move": "move records to another room (with --pin) or stacks shelf, by the safe order",
    "split": "split a room in two at a date",
    "merge": "merge rooms of one topic into one",
    "checkout": "get an edition's (or the catalog's) shelves at their commits into one folder (read-only)",
    "inventory": "compare the cards with every shelf: stacks, rooms, generated repositories",
    "withdraw": "take records out of the library; the ID stays reserved and its address shows a notice",
    "merge-ids": "two records are the same: references move to the kept ID, the dropped address forwards",
    "edition": "a combined release: editions/<NAME>.json and a catalog tag",
    "reserve": "reserve a case (a date and a place, or an ID) before writing it",
    "release": "release a reservation",
    "wants": "what the archive still needs: wants add | list | close",
    "assemble": "build rooms, the front desk and the generated repositories into a folder of sites",
    "check-room": "check one built room (pages, links across the library, the pages the catalog gives it)",
    "check-library": "check every link and every permanent address across all sites",
}


def _common(ap, sites=True, ops=True, steps=True):
    ap.add_argument("--catalog", required=True, help="the catalog checkout")
    ap.add_argument("--stacks", action="append", default=[], metavar="NAME=PATH", help="a stacks checkout (repeat)")
    if sites:
        ap.add_argument("--sites", help="the published sites: a folder (front/ and one folder per site) or the "
                                        "published address")
        ap.add_argument("--work", help="work folder for staged builds (default: library-work beside the catalog)")
        ap.add_argument("--search", action="store_true", help="build rooms with their search index (Pagefind)")
        ap.add_argument("--base-url", default=common.BASE_URL)
    if ops:
        g = ap.add_mutually_exclusive_group()
        g.add_argument("--apply", action="store_true", help="act (default: print the plan only)")
        g.add_argument("--dry-run", action="store_true", help="print the plan and the log lines (the default)")
    if ops and steps:
        if steps is True:
            ap.add_argument("--resume", type=int, metavar="N", help="continue operation N")
        ap.add_argument("--undo", type=int, metavar="N", help="undo operation N")
        if steps is True:
            ap.add_argument("--until", choices=("copied", "published", "flipped", "forwarded"),
                            help="stop after this step (it is logged; go on later with --resume)")


def _lib(a):
    return common.Library(a.catalog, a.stacks, getattr(a, "sites", None), getattr(a, "work", None),
                          getattr(a, "search", False), getattr(a, "base_url", common.BASE_URL))


def _ids(a):
    ids = []
    for v in getattr(a, "ids", None) or []:
        ids += [x.strip() for x in v.split(",") if x.strip()]
    if getattr(a, "ids_from", None):
        with open(a.ids_from, encoding="utf-8") as fh:
            ids += [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    seen = []
    for x in ids:
        if x not in seen:
            seen.append(x)
    return seen


def _csv(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _run_op(OpClass, lib, a, args=None):
    until = getattr(a, "until", None)
    if a.resume is not None:
        return engine.resume(OpClass, lib, a.resume, a.apply, until)
    if a.undo is not None:
        return engine.undo(OpClass, lib, a.undo, a.apply)
    return engine.start(OpClass, lib, args or a, a.apply, until)


def cmd_add_shelf(argv):
    from xenograph_library.librarian import shelves
    ap = argparse.ArgumentParser(prog="library add-shelf", description=COMMANDS["add-shelf"])
    _common(ap, sites=False)
    ap.add_argument("--name")
    ap.add_argument("--kind", choices=("stacks", "room", "front", "generated"))
    ap.add_argument("--topic")
    ap.add_argument("--holds")
    ap.add_argument("--rule", help="rooms: FROM:TO (years or YYYY-MM; either side may be empty) or shared")
    ap.add_argument("--limit-mb", type=int)
    ap.add_argument("--limit-files", type=int)
    ap.add_argument("--alarm-mb", type=int)
    ap.add_argument("--base")
    ap.add_argument("--from", dest="source", choices=("rooms", "catalog"), help="generated: what it is built from")
    ap.add_argument("--open", metavar="NAME", help="set a planned shelf open (its repository exists and is published)")
    a = ap.parse_args(argv)
    lib = _lib(a)
    if a.open:
        return shelves.open_shelf(lib, a.open, a.apply)
    if a.resume is None and a.undo is None and not a.name:
        ap.error("--name is required")
    return _run_op(shelves.AddShelf, lib, a)


def cmd_move(argv):
    from xenograph_library.librarian import rooms, stacks
    ap = argparse.ArgumentParser(prog="library move", description=COMMANDS["move"])
    _common(ap)
    ap.add_argument("--ids", action="append", help="record IDs, comma-separated (repeatable)")
    ap.add_argument("--ids-from", help="a file with one record ID per line")
    ap.add_argument("--to", help="the target shelf (a room, or a stacks shelf)")
    ap.add_argument("--pin", action="store_true", help="rooms: pin the records to the target room (pins.yaml)")
    ap.add_argument("--reason", help="the pins' reason")
    ap.add_argument("--known-ids", action="append", default=[], help="stacks: extra known IDs for validating")
    a = ap.parse_args(argv)
    lib = _lib(a)
    lib.known_ids_files = a.known_ids
    if a.resume is not None or a.undo is not None:
        e = lib.operation(a.resume if a.resume is not None else a.undo)
        cls = stacks.MoveStacks if e.get("kind") == "stacks" else rooms.MoveRooms
        return _run_op(cls, lib, a)
    a.ids = _ids(a)
    if not a.ids or not a.to:
        ap.error("--ids (or --ids-from) and --to are required")
    kind = lib.shelf(a.to).get("kind")
    if kind == "room":
        return _run_op(rooms.MoveRooms, lib, a)
    if kind == "stacks":
        return _run_op(stacks.MoveStacks, lib, a)
    raise common.LibraryError(f"{a.to} is a {kind} shelf: records move to a room or a stacks shelf")


def cmd_split(argv):
    from xenograph_library.librarian import rooms
    ap = argparse.ArgumentParser(prog="library split", description=COMMANDS["split"])
    _common(ap)
    ap.add_argument("--shelf")
    ap.add_argument("--into", help="NEW1,NEW2")
    ap.add_argument("--at", help="YYYY or YYYY-MM: the first year (month) of NEW2")
    a = ap.parse_args(argv)
    a.into = _csv(a.into)
    lib = _lib(a)
    if a.resume is None and a.undo is None and not (a.shelf and a.into and a.at):
        ap.error("--shelf, --into and --at are required")
    return _run_op(rooms.SplitRoom, lib, a)


def cmd_merge(argv):
    from xenograph_library.librarian import rooms
    ap = argparse.ArgumentParser(prog="library merge", description=COMMANDS["merge"])
    _common(ap)
    ap.add_argument("--shelves", help="A,B[,...]")
    ap.add_argument("--into", help="a new room, one of the merged rooms, or a retired room of the topic")
    a = ap.parse_args(argv)
    a.shelves = _csv(a.shelves)
    lib = _lib(a)
    if a.resume is None and a.undo is None and not (a.shelves and a.into):
        ap.error("--shelves and --into are required")
    return _run_op(rooms.MergeRooms, lib, a)


def cmd_withdraw(argv):
    from xenograph_library.librarian import stacks
    ap = argparse.ArgumentParser(prog="library withdraw", description=COMMANDS["withdraw"])
    _common(ap)
    ap.add_argument("--ids", action="append")
    ap.add_argument("--reason")
    ap.add_argument("--privacy", action="store_true", help="a privacy request: the card's title becomes generic")
    ap.add_argument("--title", help="the card's title from now on (written here, not copied from the record)")
    ap.add_argument("--known-ids", action="append", default=[], help="extra known IDs for validating the stacks")
    a = ap.parse_args(argv)
    lib = _lib(a)
    lib.known_ids_files = a.known_ids
    a.ids = _ids(a)
    if a.resume is None and a.undo is None and not (a.ids and a.reason):
        ap.error("--ids and --reason are required")
    return _run_op(stacks.Withdraw, lib, a)


def cmd_merge_ids(argv):
    from xenograph_library.librarian import stacks
    ap = argparse.ArgumentParser(prog="library merge-ids", description=COMMANDS["merge-ids"])
    _common(ap)
    ap.add_argument("--keep")
    ap.add_argument("--drop", help="ID[,ID...]")
    ap.add_argument("--reason")
    ap.add_argument("--known-ids", action="append", default=[])
    a = ap.parse_args(argv)
    lib = _lib(a)
    lib.known_ids_files = a.known_ids
    a.drop = _csv(a.drop)
    if a.resume is None and a.undo is None and not (a.keep and a.drop and a.reason):
        ap.error("--keep, --drop and --reason are required")
    return _run_op(stacks.MergeIds, lib, a)


def cmd_checkout(argv):
    from xenograph_library.librarian import editions
    ap = argparse.ArgumentParser(prog="library checkout", description=COMMANDS["checkout"])
    _common(ap, sites=False, ops=False)
    ap.add_argument("--edition")
    ap.add_argument("--shelves", help="only these stacks shelves (A,B)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return editions.checkout(_lib(a), a.out, a.edition, _csv(a.shelves))


def cmd_inventory(argv):
    from xenograph_library.librarian import inventory
    ap = argparse.ArgumentParser(prog="library inventory", description=COMMANDS["inventory"])
    _common(ap, steps=False)
    ap.add_argument("--rooms", action="append", default=[], metavar="NAME=DIR|URL",
                    help="a room's published site or local build (default: every room folder in --sites)")
    ap.add_argument("--json", help="write the report here")
    a = ap.parse_args(argv)
    rooms = dict(x.split("=", 1) for x in a.rooms)
    return inventory.run(_lib(a), rooms, a.json, a.apply)


def cmd_edition(argv):
    from xenograph_library.librarian import editions
    ap = argparse.ArgumentParser(prog="library edition", description=COMMANDS["edition"])
    _common(ap, sites=False, steps="undo")
    ap.add_argument("--name")
    a = ap.parse_args(argv)
    lib = _lib(a)
    if a.undo is not None:
        return editions.undo_edition(lib, a.undo, a.apply)
    if not a.name:
        ap.error("--name is required")
    return editions.edition(lib, a.name, a.apply)


def _res_args(ap):
    ap.add_argument("--id")
    ap.add_argument("--date")
    ap.add_argument("--place")
    ap.add_argument("--holder", required=True, help="a neutral label: a branch or work item, never a person's name")


def cmd_reserve(argv):
    from xenograph_library.librarian import desk
    ap = argparse.ArgumentParser(prog="library reserve", description=COMMANDS["reserve"])
    _common(ap, sites=False, steps=False)
    _res_args(ap)
    ap.add_argument("--days", type=int, default=desk.RES_DAYS, help=f"expires after (default {desk.RES_DAYS})")
    ap.add_argument("--note")
    a = ap.parse_args(argv)
    lib = _lib(a)
    return desk.reserve(lib, desk.case_key(a.id, a.date, a.place), a.holder, a.days, a.note, a.apply)


def cmd_release(argv):
    from xenograph_library.librarian import desk
    ap = argparse.ArgumentParser(prog="library release", description=COMMANDS["release"])
    _common(ap, sites=False, steps=False)
    _res_args(ap)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    return desk.release(_lib(a), desk.case_key(a.id, a.date, a.place), a.holder, a.apply, a.force)


def cmd_wants(argv):
    from xenograph_library.librarian import desk
    ap = argparse.ArgumentParser(prog="library wants", description=COMMANDS["wants"])
    sub = ap.add_subparsers(dest="what", required=True)
    p = sub.add_parser("add")
    _common(p, sites=False, steps=False)
    p.add_argument("--kind", required=True, choices=desk.WANT_KINDS)
    p.add_argument("--title", required=True)
    p.add_argument("--about", help="record IDs it concerns (A,B)")
    p.add_argument("--note")
    p = sub.add_parser("list")
    _common(p, sites=False, ops=False)
    p.add_argument("--kind", choices=desk.WANT_KINDS)
    p.add_argument("--status", default="open", choices=("open", "closed", "all"))
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("close")
    _common(p, sites=False, steps=False)
    p.add_argument("id")
    p.add_argument("--note")
    a = ap.parse_args(argv)
    lib = _lib(a)
    if a.what == "add":
        return desk.want_add(lib, a.kind, a.title, _csv(a.about), a.note, a.apply)
    if a.what == "close":
        return desk.want_close(lib, a.id, a.note, a.apply)
    return desk.want_list(lib, a.kind, a.status, a.json)


def cmd_assemble(argv):
    from xenograph_library.librarian import generated
    ap = argparse.ArgumentParser(prog="library assemble", description=COMMANDS["assemble"] + ". Not an "
                                 "operation: it writes no log line. The output is what each repository publishes.")
    _common(ap, sites=False, ops=False)
    ap.add_argument("--out", required=True, help="the folder of sites to write (front/, one folder per room ...)")
    ap.add_argument("--rooms", help="the rooms to build (default: every room that is not retired)")
    ap.add_argument("--rooms-only", action="store_true", help="no front desk and no generated repositories")
    ap.add_argument("--search", action="store_true")
    ap.add_argument("--base-url", default=common.BASE_URL)
    a = ap.parse_args(argv)
    lib = common.Library(a.catalog, a.stacks, None, None, a.search, a.base_url)
    names = _csv(a.rooms) or [s["name"] for s in lib.shelves().of_kind("room") if s.get("status") != "retired"]
    os.makedirs(a.out, exist_ok=True)
    from xenograph_library.librarian import rooms as R
    built = {}
    for r in names:
        out = os.path.join(a.out, r)
        if os.path.isdir(out):
            import shutil
            shutil.rmtree(out)
        lib.build_room(r, lib.catalog, out, forwards=R.forwards_for(lib, r, lib.catalog))
        built[r] = out
        print(f"built room {r}", flush=True)
    if a.rooms_only:
        print("assembled: " + ", ".join(sorted(built)))
        return 0
    work = os.path.join(a.out, ".assemble")
    got = generated.assemble(lib, lib.catalog, built, work)
    for name, d in got.items():
        common.replace_tree(d, os.path.join(a.out, name))
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    print("assembled: " + ", ".join(sorted(list(built) + list(got))))
    return 0


def cmd_check_room(argv):
    from xenograph_library.librarian import checks
    ap = argparse.ArgumentParser(prog="library check-room", description=COMMANDS["check-room"])
    _common(ap, ops=False)
    ap.add_argument("--room", required=True)
    ap.add_argument("--site", required=True, help="the room's built folder")
    a = ap.parse_args(argv)
    lib = _lib(a)
    probs = checks.check_room(lib, a.site, a.room, lib.catalog)
    for p in probs:
        print(f"PROBLEM {p}")
    print(f"check-room {a.room}: {len(probs)} problems")
    return 1 if probs else 0


def cmd_check_library(argv):
    import json
    from xenograph_library.librarian import checks
    ap = argparse.ArgumentParser(prog="library check-library", description=COMMANDS["check-library"])
    _common(ap, ops=False)
    ap.add_argument("--json", help="write the report here")
    a = ap.parse_args(argv)
    lib = _lib(a)
    if not a.sites or a.sites.startswith("http"):
        ap.error("--sites must be a folder of sites")
    rep = checks.check_library(lib, lib.catalog, a.sites)
    print(json.dumps(rep, indent=1))
    if a.json:
        common.dump_json(a.json, rep)
    return 0 if checks.report_ok(rep) else 1


HANDLERS = {"add-shelf": cmd_add_shelf, "move": cmd_move, "split": cmd_split, "merge": cmd_merge,
            "checkout": cmd_checkout, "inventory": cmd_inventory, "withdraw": cmd_withdraw,
            "merge-ids": cmd_merge_ids, "edition": cmd_edition, "reserve": cmd_reserve, "release": cmd_release,
            "wants": cmd_wants, "assemble": cmd_assemble, "check-room": cmd_check_room,
            "check-library": cmd_check_library}


def main(cmd, argv):
    try:
        return HANDLERS[cmd](argv)
    except common.LibraryError as e:
        print(f"library {cmd}: {e}", file=sys.stderr)
        return 2
    except SystemExit as e:          # argparse: --help (0) or a usage error (2)
        return e.code if isinstance(e.code, int) else 2
