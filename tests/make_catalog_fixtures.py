#!/usr/bin/env python3
"""Write the catalog fixtures in tests/fixtures/catalog/: one good catalog and one catalog per problem the check
must find. The stacks are the invented ghost records (tests/split/ghosts-data/) and, for the duplicate, a second
stacks folder holding a copy of one of them.

    python tests/make_catalog_fixtures.py      (from the core folder; tests/test_catalog.py checks the result)

Each bad catalog is internally consistent (its address index and summary match its cards), so the check finds the
one problem it was made for and nothing else. tests/fixtures/catalog/cases.yaml lists the stacks each case is
checked against and the problem codes it must give.
"""
import copy
import json
import os
import shutil
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    from xenograph_library.catalog import core  # the installed toolkit
except ImportError:
    sys.path.insert(0, os.path.join(HERE, os.pardir, "src"))
    from xenograph_library.catalog import core  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "catalog")
GHOSTS = os.path.join(HERE, "split", "ghosts-data")
MORE = os.path.join(FIX, "stacks-more")

SHELVES = {
    "card_shards": 4,
    "address_shards": 4,
    "shelves": [
        {"name": "ghosts-records", "kind": "stacks", "topic": "ghosts", "data": ".",
         "holds": "Invented ghost records for tests.", "limit": {"files": 1000, "mb": 10}, "status": "open"},
        {"name": "ghosts-1950s", "kind": "room", "topic": "ghosts", "rule": {"from": "1950", "to": "1959"},
         "holds": "Pages of ghost events of the 1950s.", "limit": {"mb": 10, "alarm_mb": 7}, "status": "planned"},
        {"name": "ghosts-shared", "kind": "room", "topic": "ghosts", "rule": "shared",
         "holds": "Pages of ghost hubs and undated records.", "limit": {"mb": 10, "alarm_mb": 7}, "status": "planned"},
        {"name": "catalog", "kind": "catalog", "holds": "The test catalog.", "status": "open"},
    ],
}
STACKS = {"ghosts-records": "../../split/ghosts-data"}
MOVE_UNKNOWN = {"n": 1, "date": "2026-12-28", "op": "move", "ids": ["rpt-test-ghost-404"], "from": "ghosts-1950s",
                "to": "ghosts-shared", "state": "done"}


def write_case(name, shelves, stacks, pins=None, log=None, mutate=None):
    out = os.path.join(FIX, name)
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    with open(os.path.join(out, "shelves.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"# Test fixture ({name}); written by tests/make_catalog_fixtures.py.\n")
        yaml.safe_dump(shelves, fh, sort_keys=False, allow_unicode=True, width=120)
    with open(os.path.join(out, "pins.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        yaml.safe_dump({"pins": pins or []}, fh, sort_keys=False, width=120)
    with open(os.path.join(out, "log.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(e) + "\n" for e in log or []))
    sh = core.Shelves(os.path.join(out, "shelves.yaml"))
    paths = {k: os.path.normpath(os.path.join(FIX, v)) for k, v in stacks.items()}
    cards, st = core.build_cards(sh, paths, core.load_pins(os.path.join(out, "pins.yaml")),
                                 core.load_log(os.path.join(out, "log.jsonl")))
    if mutate:
        cards = mutate(cards)
    core.write_generated(out, core.generated_files(sh, cards, core.summary(sh, cards, st)))
    return {"stacks": stacks}


def main():
    os.makedirs(FIX, exist_ok=True)
    # the second stacks folder: a copy of one ghost record under the same ID
    src = os.path.join(GHOSTS, "people", "witness.test-ghost-caretaker.yaml")
    dst = os.path.join(MORE, "data", "people", "witness.test-ghost-caretaker.yaml")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    cases = {}
    cases["good"] = dict(write_case("good", SHELVES, STACKS), expect=[])

    two = copy.deepcopy(SHELVES)
    two["shelves"].insert(1, {"name": "ghosts-more", "kind": "stacks", "topic": "ghosts", "data": "data",
                              "holds": "A second ghost stacks shelf.", "limit": {"files": 1000, "mb": 10},
                              "status": "open"})
    st2 = dict(STACKS, **{"ghosts-more": "stacks-more"})
    cases["duplicate-id"] = dict(write_case("duplicate-id", two, st2), expect=["duplicate-id"])

    def add_card(cards):
        c = copy.deepcopy(next(c for c in cards if c["id"] == "rpt-test-ghost-1"))
        c["id"], c["path"] = "rpt-test-ghost-9", c["path"].replace("rpt-test-ghost-1", "rpt-test-ghost-9")
        return sorted(cards + [c], key=lambda x: x["id"])
    cases["card-without-record"] = dict(write_case("card-without-record", SHELVES, STACKS, mutate=add_card),
                                        expect=["card-without-record"])

    cases["record-without-card"] = dict(
        write_case("record-without-card", SHELVES, STACKS,
                   mutate=lambda cards: [c for c in cards if c["id"] != "doc-test-ghost-2"]),
        expect=["record-without-card"])

    small = copy.deepcopy(SHELVES)
    small["shelves"][0]["limit"] = {"files": 5, "mb": 10}
    cases["shelf-over-limit"] = dict(write_case("shelf-over-limit", small, STACKS), expect=["shelf-over-limit"])

    cases["unknown-in-pin"] = dict(
        write_case("unknown-in-pin", SHELVES, STACKS,
                   pins=[{"id": "rpt-test-ghost-404", "room": "ghosts-shared", "reason": "test: no such record"},
                         {"id": "rpt-test-ghost-1", "room": "ghosts-attic", "reason": "test: no such room"}]),
        expect=["unknown-in-pin"])

    cases["unknown-in-log"] = dict(write_case("unknown-in-log", SHELVES, STACKS, log=[MOVE_UNKNOWN]),
                                   expect=["unknown-in-log"])

    with open(os.path.join(FIX, "cases.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# Catalog check fixtures: the stacks each case is checked against (relative to this folder) and\n"
                 "# the problem codes the check must give, no more and no fewer. Written by\n"
                 "# tests/make_catalog_fixtures.py.\n")
        yaml.safe_dump(cases, fh, sort_keys=False, width=120)
    print("wrote", ", ".join(cases))


if __name__ == "__main__":
    main()
