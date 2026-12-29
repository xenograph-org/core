#!/usr/bin/env python3
"""The librarian commands on a tiny library made of the invented ghost records (tests/split/ghosts-data): two rooms,
the front desk and the generated repositories api, data and records, published into a local folder of sites (what
the local Pages server serves). A "publish" here is a copy of the staged build into that folder.

    python -m unittest discover -s tests      (with the toolkit installed, or src/ on PYTHONPATH)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    import xenograph_library  # the installed toolkit
except ImportError:
    sys.path.insert(0, os.path.join(HERE, os.pardir, "src"))
    import xenograph_library  # noqa: E402
from xenograph_library import cli  # noqa: E402
from xenograph_library.librarian import checks, common, desk, generated  # noqa: E402

GHOSTS = os.path.join(HERE, "split", "ghosts-data")
GOOD = os.path.join(HERE, "fixtures", "catalog", "good")
GIT_ENV = {"GIT_AUTHOR_NAME": "library test", "GIT_COMMITTER_NAME": "library test",
           "GIT_AUTHOR_EMAIL": "test", "GIT_COMMITTER_EMAIL": "test", "XENO_LIBRARY_DATE": "2027-01-15"}

SHELVES = """# Test library (ghost topic): two rooms, the front desk and the generated repositories.
card_shards: 4
address_shards: 4
shelves:
  - name: ghosts-records
    kind: stacks
    topic: ghosts
    data: data
    holds: Invented ghost records for tests.
    limit: {files: 1000, mb: 10}
    status: open
  - name: ghosts-1950s
    kind: room
    topic: ghosts
    rule: {from: '1950', to: '1959'}
    holds: Pages of ghost events of the 1950s.
    limit: {mb: 10, alarm_mb: 7}
    status: open
  - name: ghosts-shared
    kind: room
    topic: ghosts
    rule: shared
    holds: Pages of ghost hubs and undated records.
    limit: {mb: 10, alarm_mb: 7}
    status: open
  - name: api
    kind: generated
    serves: /api/
    from: rooms
    holds: The API at /api/.
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: data
    kind: generated
    serves: /data/
    from: rooms
    holds: The per-event JSON at /data/.
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: records
    kind: generated
    serves: /records/
    from: catalog
    holds: The forwarding pages at /records/<id>/.
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: catalog
    kind: catalog
    holds: The test catalog.
    status: open
"""


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, text=True,
                          env=dict(os.environ, **GIT_ENV)).stdout.strip()


def library(*argv):
    return cli.main(list(argv))


class Lib:
    """A small library in a temporary folder."""

    def __init__(self, tmp):
        self.tmp = tmp
        self.catalog = os.path.join(tmp, "catalog")
        self.stacks = os.path.join(tmp, "stacks")
        self.sites = os.path.join(tmp, "sites")
        os.makedirs(self.catalog)
        shutil.copytree(GHOSTS, os.path.join(self.stacks, "data"))
        for f, text in (("AGENTS.md", "# Ghost test stacks\n\nInvented test records; nothing here happened.\n"),
                        ("README.md", "# Ghost test stacks\n\nInvented test records.\n"), ("VERSION", "v0.0.1\n"),
                        ("SOURCING.md", "# Sourcing\n\nInvented test records have no sources.\n")):
            with open(os.path.join(self.stacks, f), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        git(self.stacks, "init", "-q", "-b", "main")
        git(self.stacks, "add", "-A")
        git(self.stacks, "commit", "-q", "-m", "ghost records")
        with open(os.path.join(self.catalog, "shelves.yaml"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(SHELVES)
        shutil.copyfile(os.path.join(GOOD, "pins.yaml"), os.path.join(self.catalog, "pins.yaml"))
        open(os.path.join(self.catalog, "log.jsonl"), "w").close()
        assert library("catalog", "build", "--shelves", os.path.join(self.catalog, "shelves.yaml"),
                       "--stacks", f"ghosts-records={self.stacks}", "--out", self.catalog) == 0
        git(self.catalog, "init", "-q", "-b", "main")
        git(self.catalog, "add", "-A")
        git(self.catalog, "commit", "-q", "-m", "catalog")
        assert library("assemble", *self.args(sites=False), "--out", self.sites) == 0

    def args(self, sites=True):
        a = ["--catalog", self.catalog, "--stacks", f"ghosts-records={self.stacks}"]
        return a + (["--sites", self.sites] if sites else [])

    def lib(self):
        return common.Library(self.catalog, [f"ghosts-records={self.stacks}"], self.sites)

    def publish_staged(self, n):
        """Publish what operation n waits for (its waiting.json): a copy into the sites (a deployment)."""
        w = common.load_json(os.path.join(self.tmp, "library-work", f"op-{n}", "waiting.json"), {})
        for name, src in (w.get("publish") or {}).items():
            common.replace_tree(src, os.path.join(self.sites, name))
        for name in w.get("remove") or []:
            shutil.rmtree(os.path.join(self.sites, name), ignore_errors=True)

    def digest(self):
        out = {}
        for name in sorted(os.listdir(self.sites)):
            out[name] = common.tree_digest(os.path.join(self.sites, name))
        for f in ("shelves.yaml", "pins.yaml", "catalog.json"):
            out[f] = common.sha1_file(os.path.join(self.catalog, f))
        out["cards"] = common.tree_digest(os.path.join(self.catalog, "cards"))
        out["where"] = common.tree_digest(os.path.join(self.catalog, "where"))
        return out


def differences(a, b):
    """Paths whose bytes differ between two digests of the library."""
    out = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if isinstance(x, dict) and isinstance(y, dict):
            out += [f"{k}/{f}" for f in sorted(set(x) | set(y)) if x.get(f) != y.get(f)]
        elif x != y:
            out.append(k)
    return out


class Environment(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in GIT_ENV}
        os.environ.update(GIT_ENV)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class Library_(Environment):
    def test_assembled_library_checks_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            L = Lib(tmp)
            self.assertEqual(sorted(os.listdir(L.sites)),
                             ["api", "data", "front", "ghosts-1950s", "ghosts-shared", "records"])
            rep = checks.check_library(L.lib(), L.catalog, L.sites)
            self.assertEqual(rep["links"].get("broken", 0), 0, rep["broken_sample"])
            self.assertEqual(rep["addresses"].get("fail", 0), 0, rep["address_failures"])
            self.assertEqual(rep["hidden_front_folders"], [])
            self.assertTrue(os.path.isfile(os.path.join(L.sites, "api", "v1", "where", "00.json")))
            self.assertFalse(os.path.exists(os.path.join(L.sites, "front", "api")))
            for room in ("ghosts-1950s", "ghosts-shared"):
                self.assertEqual(checks.check_room(L.lib(), os.path.join(L.sites, room), room, L.catalog), [])

    def test_rooms_only_and_forwarders_of_ids_ended_before_the_library(self):
        """One room alone (the shared one has no dated records, so no front desk can be made of it), and the pages
        of IDs that ended before the library existed: log lines of finished merges and withdrawals."""
        with tempfile.TemporaryDirectory() as tmp:
            L = Lib(tmp)
            one = os.path.join(tmp, "one")
            self.assertEqual(library("assemble", *L.args(sites=False), "--rooms", "ghosts-shared", "--rooms-only",
                                     "--out", one), 0)
            self.assertEqual(os.listdir(one), ["ghosts-shared"])
            cards = L.lib().cards()
            evt = next(i for i, c in sorted(cards.items()) if c["type"] == "event")
            rpt = next(i for i, c in sorted(cards.items()) if c["type"] == "report")
            lines = [{"n": 1, "op": "merge-ids", "ids": ["evt-test-old-name"], "into": evt, "state": "done",
                      "date": "2026-12-29", "cards": {"evt-test-old-name": {"type": "event", "title": "Old"}}},
                     {"n": 2, "op": "merge-ids", "ids": ["rpt-test-old-name"], "into": rpt, "state": "done",
                      "date": "2026-12-29", "cards": {"rpt-test-old-name": {"type": "report", "title": "Old"}}},
                     {"n": 3, "op": "withdraw", "ids": ["evt-test-gone"], "state": "done", "date": "2026-12-29",
                      "cards": {"evt-test-gone": {"type": "event", "title": "Gone"}}}]
            with open(os.path.join(L.catalog, "log.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write("".join(json.dumps(x) + "\n" for x in lines))
            self.assertEqual(library("catalog", "build", "--shelves", os.path.join(L.catalog, "shelves.yaml"),
                                     "--stacks", f"ghosts-records={L.stacks}", "--out", L.catalog), 0)
            self.assertEqual(library("assemble", *L.args(sites=False), "--out", L.sites), 0)
            rep = checks.check_library(L.lib(), L.catalog, L.sites)
            self.assertEqual(rep["addresses"].get("ended_ok"), 3, rep["address_failures"])
            with open(os.path.join(L.sites, "front", "events", "test-old-name", "index.html"), encoding="utf-8") as fh:
                self.assertIn("url=/events/" + evt[4:] + "/", fh.read())

    def test_pictures_keep_their_address_on_the_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            for room, fn in (("a", "one.jpg"), ("b", "two.jpg")):
                os.makedirs(os.path.join(tmp, room, "assets", "pictures"))
                open(os.path.join(tmp, room, "assets", "pictures", fn), "w").close()
            os.makedirs(os.path.join(tmp, "c"))
            rooms = {r: os.path.join(tmp, r) for r in "abc"}
            self.assertEqual(generated.keep_picture_addresses(rooms, os.path.join(tmp, "front")), 2)
            self.assertEqual(sorted(os.listdir(os.path.join(tmp, "front", "assets", "pictures"))), ["one.jpg", "two.jpg"])

    def test_move_by_the_safe_order_then_undo_a_second_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            L = Lib(tmp)
            lib = L.lib()
            cards = lib.cards()
            rid = "rpt-test-ghost-1"
            src = cards[rid]["room"]
            dst = "ghosts-shared" if src == "ghosts-1950s" else "ghosts-1950s"
            # dry run writes nothing
            self.assertEqual(library("move", *L.args(), "--ids", rid, "--to", dst, "--pin"), 0)
            self.assertEqual(lib.log(), [])
            # apply: copied, then waits for the target room to be published
            self.assertEqual(library("move", *L.args(), "--ids", rid, "--to", dst, "--pin", "--apply"), 3)
            self.assertEqual(lib.operation(1)["state"], "copied")
            # a second operation is refused while this one is open
            self.assertEqual(library("move", *L.args(), "--ids", "rpt-test-ghost-2", "--to", dst, "--pin",
                                     "--apply"), 2)
            states = []
            for _ in range(8):
                L.publish_staged(1)
                code = library("move", *L.args(), "--resume", "1", "--apply")
                states.append(lib.operation(1)["state"])
                rep = checks.check_library(lib, L.catalog, L.sites)
                self.assertEqual(rep["addresses"].get("fail", 0), 0, (states, rep["address_failures"]))
                if code == 0:
                    break
            self.assertEqual(lib.operation(1)["state"], "done", states)
            card = lib.cards()[rid]
            self.assertEqual(card["room"], dst)
            self.assertEqual(card["earlier"][0]["shelf"], src)
            final, code = checks.Sitesview(checks.View(L.sites)).follow(f"/{src}/records/{rid}/")
            self.assertEqual((final, code), (f"/{dst}/records/{rid}/", 200))
            self.assertEqual(library("catalog", "check", L.catalog, "--stacks", f"ghosts-records={L.stacks}"), 0)
            # a second move, stopped after `published`, then undone: back to the same bytes
            before = L.digest()
            rid2 = "rpt-test-ghost-2"
            src2 = lib.cards()[rid2]["room"]
            dst2 = "ghosts-shared" if src2 == "ghosts-1950s" else "ghosts-1950s"
            self.assertEqual(library("move", *L.args(), "--ids", rid2, "--to", dst2, "--pin", "--apply"), 3)
            n = lib.open_operations()[0][0]
            L.publish_staged(n)
            library("move", *L.args(), "--resume", str(n), "--apply")
            self.assertIn(lib.operation(n)["state"], ("published", "flipped"))
            for _ in range(6):
                code = library("move", *L.args(), "--undo", str(n), "--apply")
                if code == 0:
                    break
                L.publish_staged(n)
            self.assertEqual(lib.operation(n)["state"], "undone")
            self.assertEqual(differences(L.digest(), before), [])

    def test_withdraw_shows_the_notice_then_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            L = Lib(tmp)
            lib = L.lib()
            rid = "rpt-test-ghost-2"
            before = L.digest()
            head = git(L.stacks, "rev-parse", "HEAD")
            summary_before = common.load_json(os.path.join(L.catalog, "catalog.json"))
            known = os.path.join(tmp, "known.json")
            common.dump_json(known, [["doc-elsewhere-1", "document"]])     # the [id, type] form is accepted

            def run(first, again):
                code, argv = None, first
                for _ in range(8):
                    code = library("withdraw", *L.args(), *argv, "--apply")
                    if code != 3:
                        return code
                    L.publish_staged(1)
                    for br in ("library/op-1", "library/op-1-undo"):    # a reviewer merges the stacks branch
                        if git(L.stacks, "branch", "--list", br):
                            git(L.stacks, "merge", "-q", "--ff-only", br)
                    argv = again
                return code

            ghost_known = os.path.join(HERE, "split", "known-ids.json")       # archive IDs the ghost records cite
            more = ("--known-ids", known, "--known-ids", ghost_known)
            self.assertEqual(run(("--ids", rid, "--reason", "test", "--privacy") + more, ("--resume", "1") + more), 0)
            self.assertEqual(lib.operation(1)["state"], "done")
            card = lib.cards()[rid]
            self.assertEqual((card["status"], card["title"]), ("withdrawn", "A withdrawn record"))
            code, body, _l = lib.sites.get(f"/records/{rid}/")
            self.assertEqual(code, 200)
            self.assertIn(b"withdrawn", body)
            self.assertFalse(os.path.exists(os.path.join(L.stacks, "data", "reports", "document", "1952",
                                                         rid + ".yaml")))
            rep = checks.check_library(lib, L.catalog, L.sites)
            self.assertEqual(rep["links"].get("broken", 0), 0, rep["broken_sample"])
            self.assertEqual(run(("--undo", "1") + more, ("--undo", "1") + more), 0)
            self.assertEqual(lib.operation(1)["state"], "undone")
            self.assertEqual(lib.cards()[rid]["status"], "live")
            self.assertEqual(git(L.stacks, "diff", "--stat", head, "HEAD"), "")
            # the same bytes everywhere, except that catalog.json names the stacks commit, now the revert commit
            self.assertEqual(differences(L.digest(), before), ["catalog.json"])
            summary = common.load_json(os.path.join(L.catalog, "catalog.json"))
            self.assertNotEqual(summary["shelves"]["ghosts-records"].pop("commit"),
                                summary_before["shelves"]["ghosts-records"].pop("commit"))
            self.assertEqual(summary, summary_before)

    def test_merge_ids_forwards_the_dropped_address_then_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            L = Lib(tmp)
            lib = L.lib()
            keep, drop = "doc-test-ghost-1", "doc-test-ghost-2"
            before = L.digest()
            more = ("--known-ids", os.path.join(HERE, "split", "known-ids.json"))
            undo = ("--undo", "1") + more
            for argv, again in ((("--keep", keep, "--drop", drop, "--reason", "test") + more, ("--resume", "1") + more),
                                (undo, undo)):
                for _ in range(8):
                    code = library("merge-ids", *L.args(), *argv, "--apply")
                    if code != 3:
                        break
                    L.publish_staged(1)
                    for br in ("library/op-1", "library/op-1-undo"):
                        if git(L.stacks, "branch", "--list", br):
                            git(L.stacks, "merge", "-q", "--ff-only", br)
                    argv = again
                self.assertEqual(code, 0)
                if again[0] == "--resume":
                    self.assertEqual(lib.operation(1)["state"], "done")
                    card = lib.cards()[drop]
                    self.assertEqual((card["status"], card["merged_into"]), ("merged", keep))
                    final, fcode = checks.Sitesview(checks.View(L.sites)).follow(f"/records/{drop}/")
                    self.assertEqual(fcode, 200)
                    self.assertTrue(final.endswith(f"/records/{keep}/"), final)
                    self.assertEqual(library("catalog", "check", L.catalog, "--stacks",
                                             f"ghosts-records={L.stacks}"), 0)
            self.assertEqual(lib.operation(1)["state"], "undone")
            self.assertEqual(lib.cards()[drop]["status"], "live")
            self.assertEqual(differences(L.digest(), before), ["catalog.json"])

    def test_add_shelf_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            L = Lib(tmp)
            text = open(os.path.join(L.catalog, "shelves.yaml"), encoding="utf-8").read()
            self.assertEqual(library("add-shelf", *L.args(sites=False), "--name", "events", "--kind", "room",
                                     "--topic", "ghosts", "--holds", "x", "--rule", "1960:", "--apply"), 2)
            self.assertEqual(library("add-shelf", *L.args(sites=False), "--name", "ghosts-1960s", "--kind",
                                     "room", "--topic", "ghosts", "--holds", "Ghost pages of the 1960s.", "--rule",
                                     "1960:1969", "--apply"), 2)      # it would take a record of another room
            self.assertEqual(library("add-shelf", *L.args(sites=False), "--name", "ghosts-2030s", "--kind",
                                     "room", "--topic", "ghosts", "--holds", "Ghost pages of the 2030s.", "--rule",
                                     "2030:2039", "--apply"), 0)
            self.assertIn("ghosts-2030s", open(os.path.join(L.catalog, "shelves.yaml"), encoding="utf-8").read())
            self.assertEqual(library("add-shelf", *L.args(sites=False), "--undo", "1", "--apply"), 0)
            self.assertEqual(open(os.path.join(L.catalog, "shelves.yaml"), encoding="utf-8").read(), text)
            # the name stays used
            self.assertEqual(library("add-shelf", *L.args(sites=False), "--name", "ghosts-2030s", "--kind",
                                     "room", "--topic", "ghosts", "--holds", "x", "--rule", "2030:2039"), 2)


class Desk(Environment):
    def test_two_reservations_of_one_case_cannot_both_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            origin = os.path.join(tmp, "origin.git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
            seed = os.path.join(tmp, "seed")
            os.makedirs(seed)
            for f in ("shelves.yaml", "pins.yaml", "log.jsonl"):
                shutil.copyfile(os.path.join(GOOD, f), os.path.join(seed, f))
            git(seed, "init", "-q", "-b", "main")
            git(seed, "add", "-A")
            git(seed, "commit", "-q", "-m", "seed")
            git(seed, "push", "-q", origin, "main")
            a, b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
            subprocess.run(["git", "clone", "-q", origin, a], check=True)
            subprocess.run(["git", "clone", "-q", origin, b], check=True)
            case = ["--date", "1952-11-03", "--place", "Testshire Hall"]
            self.assertEqual(library("reserve", "--catalog", a, *case, "--holder", "branch-a", "--apply"), 0)
            self.assertEqual(library("reserve", "--catalog", b, *case, "--holder", "branch-b", "--apply"), 0)
            git(a, "push", "-q", "origin", "main")
            r = subprocess.run(["git", "-C", b, "push", "-q", "origin", "main"], capture_output=True)
            self.assertNotEqual(r.returncode, 0)                 # refused: not fast-forward
            r = subprocess.run(["git", "-C", b, "pull", "-q", "--rebase", "origin", "main"], capture_output=True,
                               env=dict(os.environ, **GIT_ENV))
            self.assertNotEqual(r.returncode, 0)                 # add/add conflict on the reservation file
            subprocess.run(["git", "-C", b, "rebase", "--abort"], check=True)
            git(b, "reset", "-q", "--hard", "origin/main")
            self.assertEqual(library("reserve", "--catalog", b, *case, "--holder", "branch-b", "--apply"), 2)
            # a different case goes through after a pull
            self.assertEqual(library("reserve", "--catalog", b, "--date", "1960", "--place", "Elsewhere",
                                     "--holder", "branch-b", "--apply"), 0)

    def test_stale_and_double_reservations_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            cat = os.path.join(tmp, "cat")
            shutil.copytree(GOOD, cat)
            key = desk.case_key(date="1952-11-03", place="Testshire Hall")
            common.dump_json(desk.res_file(cat, key), {"key": key, "holder": "x", "since": "2026-12-01",
                                                       "expires": "2026-12-10"})
            common.dump_json(os.path.join(cat, "reservations", "copy.json"),
                             {"key": "case:1952-11-03:Testshire  hall", "holder": "y", "since": "2027-01-01",
                              "expires": "2027-02-01"})
            res = desk.check_reservations(cat, set(), today="2027-01-15")
            codes = sorted({r[1] for r in res})
            self.assertEqual(codes, ["bad-reservation", "double-reservation", "stale-reservation"])

    def test_wants_add_list_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            cat = os.path.join(tmp, "cat")
            shutil.copytree(GOOD, cat)
            self.assertEqual(library("wants", "add", "--catalog", cat, "--kind", "pages", "--title",
                                     "Pages 3-4 of the caretaker's statement", "--about", "doc-test-ghost-1",
                                     "--apply"), 0)
            self.assertEqual(library("wants", "add", "--catalog", cat, "--kind", "pages", "--title", "x",
                                     "--about", "no-such-id", "--apply"), 2)
            wid = desk.read_wants(cat)[0]["id"]
            self.assertEqual(library("wants", "close", "--catalog", cat, wid, "--note", "found", "--apply"), 0)
            self.assertEqual(desk.read_wants(cat)[0]["status"], "closed")
            self.assertEqual(library("wants", "list", "--catalog", cat, "--status", "all"), 0)


class Program(unittest.TestCase):
    def test_every_librarian_command_is_built(self):
        from xenograph_library.librarian import cli as lcli
        self.assertEqual(sorted(lcli.COMMANDS), sorted(lcli.HANDLERS))
        for cmd in lcli.COMMANDS:
            self.assertEqual(cli.main([cmd, "--help"]), 0, cmd)
            self.assertEqual(cli.main(["catalog", cmd]), 2, cmd)
        for cmd in ("add-shelf", "move", "split", "merge", "checkout", "inventory", "withdraw", "merge-ids",
                    "edition", "reserve", "release", "wants"):
            self.assertIn(cmd, lcli.COMMANDS)

    def test_split_partition_still_reaches_the_script(self):
        self.assertEqual(cli._match(["split", "partition", "assign"]), ("split", "partition"))
        self.assertEqual(cli._match(["split", "--shelf", "x"]), ("split",))


if __name__ == "__main__":
    unittest.main()


assert json
