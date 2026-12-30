#!/usr/bin/env python3
"""Catalog tests: the fixtures in tests/fixtures/catalog/ (one good catalog, one per problem the check must find),
building twice gives the same bytes, and the address index is the one the site and the MCP servers read.

    python -m unittest discover -s tests      (with the toolkit installed, or src/ on PYTHONPATH)
"""
import filecmp
import json
import os
import shutil
import sys
import tempfile
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    import xenograph_library  # the installed toolkit
except ImportError:
    sys.path.insert(0, os.path.join(HERE, os.pardir, "src"))
    import xenograph_library  # noqa: E402
from xenograph_library import cli, scripts  # noqa: E402
from xenograph_library.catalog import core  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "catalog")
GENERATED = ("cards", "where", "catalog.json")


def cases():
    with open(os.path.join(FIX, "cases.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def stacks_of(case):
    return {k: os.path.normpath(os.path.join(FIX, v)) for k, v in case["stacks"].items()}


def build_into(out, shelves_dir, stacks):
    for f in ("shelves.yaml", "pins.yaml", "log.jsonl"):
        shutil.copyfile(os.path.join(shelves_dir, f), os.path.join(out, f))
    argv = ["catalog", "build", "--shelves", os.path.join(out, "shelves.yaml"), "--out", out]
    for k, v in stacks.items():
        argv += ["--stacks", f"{k}={v}"]
    return cli.main(argv)


def tree(root):
    out = {}
    for d, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, root).replace(os.sep, "/")] = fh.read()
    return out


class CatalogFixtures(unittest.TestCase):
    def test_each_case_gives_exactly_its_problem(self):
        for name, case in cases().items():
            with self.subTest(case=name):
                res = core.check(os.path.join(FIX, name), stacks_of(case))
                codes = sorted({r[1] for r in res if r[0] == "problem"})
                self.assertEqual(codes, sorted(case["expect"]), res)

    def test_every_required_problem_has_a_fixture(self):
        expected = {c for case in cases().values() for c in case["expect"]}
        for code in ("duplicate-id", "card-without-record", "record-without-card", "shelf-over-limit",
                     "unknown-in-pin", "unknown-in-log"):
            self.assertIn(code, expected)

    def test_without_stacks_only_the_internal_checks_run(self):
        res = core.check(os.path.join(FIX, "record-without-card"))
        self.assertEqual([r for r in res if r[0] == "problem"], [])
        res = core.check(os.path.join(FIX, "unknown-in-log"))
        self.assertEqual(sorted({r[1] for r in res if r[0] == "problem"}), ["unknown-in-log"])

    def test_cli_exit_codes(self):
        good = cases()["good"]
        argv = ["catalog", "check", os.path.join(FIX, "good")]
        for k, v in stacks_of(good).items():
            argv += ["--stacks", f"{k}={v}"]
        self.assertEqual(cli.main(argv), 0)
        self.assertEqual(cli.main(["catalog", "check", "-q", os.path.join(FIX, "unknown-in-pin")]), 1)


class Building(unittest.TestCase):
    def test_build_twice_gives_identical_bytes_and_matches_the_fixture(self):
        good = cases()["good"]
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self.assertEqual(build_into(a, os.path.join(FIX, "good"), stacks_of(good)), 0)
            self.assertEqual(build_into(b, os.path.join(FIX, "good"), stacks_of(good)), 0)
            ta, tb = tree(a), tree(b)
            self.assertEqual(ta, tb)
            fixture = {k: v for k, v in tree(os.path.join(FIX, "good")).items()}
            self.assertEqual(sorted(ta), sorted(fixture))
            for k in ta:
                self.assertEqual(ta[k], fixture[k], k)

    def test_rebuild_removes_files_no_longer_produced(self):
        good = cases()["good"]
        with tempfile.TemporaryDirectory() as a:
            build_into(a, os.path.join(FIX, "good"), stacks_of(good))
            stray = os.path.join(a, "cards", "zz.jsonl")
            open(stray, "w").close()
            build_into(a, os.path.join(FIX, "good"), stacks_of(good))
            self.assertFalse(os.path.exists(stray))

    def test_cards_hold_no_private_name(self):
        """A person who is not public is listed by label, never by a display name."""
        rec = {"id": "witness:x", "public": False, "display": "Someone Real", "label": "a caretaker"}
        self.assertEqual(core.card_title("person", rec), "a caretaker")
        rec = {"id": "witness:y", "public": True, "display": "Named Person", "minor": True, "label": "a pupil"}
        self.assertEqual(core.card_title("person", rec), "a pupil")

    def test_address_index_is_the_format_readers_use(self):
        """where/ equals what site/split.py (the trial's front door) publishes for the same placement, apart from
        the room status the catalog adds to parts.json."""
        good = os.path.join(FIX, "good")
        sh = core.Shelves(os.path.join(good, "shelves.yaml"))
        cards, _f = [], None
        for fn in sorted(os.listdir(os.path.join(good, "cards"))):
            with open(os.path.join(good, "cards", fn), encoding="utf-8") as fh:
                cards += [json.loads(line) for line in fh]
        rooms = [s["name"] for s in sh.of_kind("room")]
        idx = {"index_version": 1, "parts": [{"name": r, "topic": "ghosts", "base": f"/{r}/"} for r in rooms],
               "records": {core.safe_id(c["id"]): rooms.index(c["room"]) for c in cards if c["room"]}}
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "index.json"), "w", encoding="utf-8") as fh:
                json.dump(idx, fh)
            sp = scripts.load("site/split.py").Split(tmp, "front", "https://example.org")
            published = dict(sp.index_files(shards=sh.address_shards))
        mine = core.address_files(sh, cards)
        for path, text in published.items():
            rel = "where/" + path.rsplit("/", 1)[-1]
            if rel == "where/parts.json":
                got = json.loads(mine[rel])
                for p in got["parts"]:
                    p.pop("status")
                self.assertEqual(got, json.loads(text))
            else:
                self.assertEqual(mine[rel], text, rel)


class MoveLog(unittest.TestCase):
    """The log is append-only; an operation counts once its latest line says done."""

    def build_with_log(self, tmp, lines):
        good = cases()["good"]
        for f in ("shelves.yaml", "pins.yaml"):
            shutil.copyfile(os.path.join(FIX, "good", f), os.path.join(tmp, f))
        with open(os.path.join(tmp, "log.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(x) + "\n" for x in lines))
        argv = ["catalog", "build", "--shelves", os.path.join(tmp, "shelves.yaml"), "--out", tmp]
        for k, v in stacks_of(good).items():
            argv += ["--stacks", f"{k}={v}"]
        self.assertEqual(cli.main(argv), 0)
        cards = {}
        for fn in os.listdir(os.path.join(tmp, "cards")):
            with open(os.path.join(tmp, "cards", fn), encoding="utf-8") as fh:
                cards.update({c["id"]: c for c in map(json.loads, fh)})
        return cards, core.check(tmp, stacks_of(good))

    def test_a_finished_move_leaves_an_earlier_location(self):
        start = {"n": 1, "date": "2026-12-28", "op": "move", "ids": ["doc-test-ghost-1"], "from": "ghosts-shared",
                 "to": "ghosts-1950s", "state": "started"}
        with tempfile.TemporaryDirectory() as tmp:
            cards, res = self.build_with_log(tmp, [start])
            self.assertEqual(cards["doc-test-ghost-1"]["earlier"], [])
            self.assertEqual([r for r in res if r[0] == "problem"], [])
        with tempfile.TemporaryDirectory() as tmp:
            cards, res = self.build_with_log(tmp, [start, {"n": 2, "ref": 1, "date": "2026-12-29", "state": "done"}])
            self.assertEqual(cards["doc-test-ghost-1"]["earlier"],
                             [{"shelf": "ghosts-shared", "until": "2026-12-29", "log": 1}])
            self.assertEqual([r for r in res if r[0] == "problem"], [])

    def test_a_withdrawn_id_keeps_its_card_and_cannot_come_back(self):
        gone = {"n": 1, "date": "2026-12-28", "op": "withdraw", "ids": ["rpt-test-ghost-404"], "state": "done",
                "cards": {"rpt-test-ghost-404": {"type": "report", "title": "A withdrawn test report"}}}
        with tempfile.TemporaryDirectory() as tmp:
            cards, res = self.build_with_log(tmp, [gone])
            self.assertEqual(cards["rpt-test-ghost-404"]["status"], "withdrawn")
            self.assertIsNone(cards["rpt-test-ghost-404"]["room"])
            self.assertEqual([r for r in res if r[0] == "problem"], [])
        back = dict(gone, ids=["rpt-test-ghost-1"], cards={})
        with tempfile.TemporaryDirectory() as tmp:
            cards, res = self.build_with_log(tmp, [back])
            self.assertIn("duplicate-id", {r[1] for r in res if r[0] == "problem"})

    def test_a_step_must_refer_to_an_operation(self):
        with tempfile.TemporaryDirectory() as tmp:
            _c, res = self.build_with_log(tmp, [{"n": 1, "ref": 7, "date": "2026-12-28", "state": "done"}])
            self.assertIn("unknown-in-log", {r[1] for r in res if r[0] == "problem"})


class Program(unittest.TestCase):
    def test_librarian_commands_are_not_catalog_subcommands(self):
        for cmd in ("add-shelf", "move", "split", "merge", "checkout", "inventory", "withdraw", "merge-ids",
                    "edition"):
            self.assertEqual(cli.main(["catalog", cmd]), 2, cmd)
        self.assertEqual(cli.main(["no-such-command"]), 2)

    def test_data_may_name_a_repository(self):
        with tempfile.TemporaryDirectory() as repo:
            os.makedirs(os.path.join(repo, "data", "reports"))
            args, r = cli.resolve_data(["--data", repo, "-q"], None)
            self.assertEqual(args, ["--data", os.path.join(os.path.abspath(repo), "data"), "-q"])
            self.assertEqual(r, repo)
            folder = os.path.join(repo, "data")
            self.assertEqual(cli.resolve_data(["--data", folder], None), (["--data", folder], None))

    def test_version(self):
        self.assertEqual(cli.main(["version"]), 0)
        self.assertEqual(xenograph_library.__version__, "0.2.11")


if __name__ == "__main__":
    unittest.main()
