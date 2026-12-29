"""library catalog build | check"""
import argparse
import json
import os
import sys
import time

from xenograph_library.catalog import core


def _room_bytes(path):
    """Per-record bytes from `library split partition measure` (optional; otherwise rooms are estimated)."""
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        recs = json.load(fh).get("records") or {}
    return {rid: sum(v.values()) for rid, v in recs.items()}


def build(argv):
    ap = argparse.ArgumentParser(prog="library catalog build",
                                 description="Write the catalog's generated files: cards/, where/ and catalog.json.")
    ap.add_argument("--shelves", required=True, help="the shelf list (shelves.yaml)")
    ap.add_argument("--stacks", action="append", default=[], metavar="NAME=PATH",
                    help="a stacks repository checkout (repeat for each open stacks shelf)")
    ap.add_argument("--out", required=True, help="the catalog folder to write")
    ap.add_argument("--pins", help="hand-placed records (default: pins.yaml beside the shelf list)")
    ap.add_argument("--log", help="the move log (default: log.jsonl beside the shelf list)")
    ap.add_argument("--room-sizes", help="per-record sizes from `library split partition measure` (optional)")
    a = ap.parse_args(argv)
    t = time.time()
    here = os.path.dirname(os.path.abspath(a.shelves))
    try:
        shelves = core.Shelves(a.shelves)
        pins = core.load_pins(a.pins or os.path.join(here, "pins.yaml"))
        log = core.load_log(a.log or os.path.join(here, "log.jsonl"))
        bad_log = [f"log line {n}: {err}" for n, _e, err in log if err]
        if bad_log:
            raise core.CatalogError("; ".join(bad_log))
        cards, stacks = core.build_cards(shelves, core.parse_stacks(a.stacks), pins, log)
        summ = core.summary(shelves, cards, stacks, _room_bytes(a.room_sizes))
    except core.CatalogError as e:
        print(f"library catalog build: {e}", file=sys.stderr)
        return 2
    files = core.generated_files(shelves, cards, summ)
    core.write_generated(a.out, files)
    live = summ["by_status"].get("live", 0)
    print(f"catalog: {len(cards)} cards ({live} live) in {shelves.card_shards} shards, "
          f"{sum(1 for k in files if k.startswith('where/')) - 1} address shards; {time.time() - t:.0f} s")
    return 0


def check(argv):
    ap = argparse.ArgumentParser(prog="library catalog check",
                                 description="Check a catalog. Problems: an ID in two places, a card without a "
                                             "record and a record without a card (these two need --stacks), a shelf "
                                             "over its limit, a pin or log entry naming something unknown, generated "
                                             "files that do not match the cards.")
    ap.add_argument("catalog", help="the catalog folder")
    ap.add_argument("--stacks", action="append", default=[], metavar="NAME=PATH",
                    help="stacks checkouts: also check that the cards are exactly what the records give")
    ap.add_argument("--room-sizes", help="per-record sizes from `library split partition measure` (optional)")
    ap.add_argument("-q", "--quiet", action="store_true", help="print problems and the summary line only")
    a = ap.parse_args(argv)
    t = time.time()
    try:
        res = core.check(a.catalog, core.parse_stacks(a.stacks), _room_bytes(a.room_sizes))
    except core.CatalogError as e:
        print(f"library catalog check: {e}", file=sys.stderr)
        return 2
    probs = [r for r in res if r[0] == "problem"]
    warns = [r for r in res if r[0] == "warning"]
    for level, code, where, msg in res:
        if level == "problem" or not a.quiet:
            print(f"{level.upper():8}{code} {where}: {msg}")
    n = 0
    cards_dir = os.path.join(a.catalog, "cards")
    if os.path.isdir(cards_dir):
        for fn in os.listdir(cards_dir):
            with open(os.path.join(cards_dir, fn), encoding="utf-8") as fh:
                n += sum(1 for line in fh if line.strip())
    print(f"catalog check: {n} cards, {len(probs)} problems, {len(warns)} warnings"
          + (" (with the stacks)" if a.stacks else " (without the stacks: cards not compared with records)")
          + f"; {time.time() - t:.0f} s")
    return 1 if probs else 0


def main(cmd, argv):
    return {"build": build, "check": check}[cmd](argv)
