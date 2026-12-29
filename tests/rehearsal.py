#!/usr/bin/env python3
"""A rehearsal of the library on one computer: two UFO rooms made from a checkout of the archive, the invented ghost
topic, the front desk and the generated repositories api, data and records, all published into a local folder of
sites (serve it with `library split serve --sites <out>/clean/sites`). Then, each on a copy:

  D1  move 50 records from one room to another; after every step each permanent address must reach a full page
  D2  stop a move after copied, after published and after flipped; resume it (the end state must equal an
      uninterrupted move), and in a second run undo it (the end state must equal the start, byte for byte)
  D3  split a room, merge it back, and compare with the start
  D4  withdraw one record and merge two IDs, then undo both
  D5  inventory on a library with one page deleted, one page too many and one card changed

    python tests/rehearsal.py --archive <checkout of the archive> --catalog <catalog checkout> --out <folder>
        [--only D1,D2] [--keep]

The archive is only read. "Publishing" here copies a staged build into the folder of sites, and merging a stacks
branch is a fast-forward merge in the local stacks checkout: what a reviewer and the Pages deployment would do.
Writes <out>/rehearsal.json.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    import xenograph_library  # noqa: F401
except ImportError:
    sys.path.insert(0, os.path.join(HERE, os.pardir, "src"))
from xenograph_library import cli  # noqa: E402
from xenograph_library.catalog import core  # noqa: E402
from xenograph_library.librarian import checks, common  # noqa: E402

GHOSTS = os.path.join(HERE, "split", "ghosts-data")
ROOMS = ("ufo-early", "ufo-1940s")
ENV = {"GIT_AUTHOR_NAME": "library rehearsal", "GIT_COMMITTER_NAME": "library rehearsal",
       "GIT_AUTHOR_EMAIL": "rehearsal", "GIT_COMMITTER_EMAIL": "rehearsal", "XENO_LIBRARY_DATE": "2027-01-15"}
TOP_FILES = ("AGENTS.md", "README.md", "SOURCING.md", "VERSION", "LICENSE", "DATA_LICENSE")

SHELVES = """# Rehearsal library: two UFO rooms, the ghost test topic, the front desk and the generated repositories.
card_shards: 256
address_shards: 256
shelves:
  - name: ufo-records
    kind: stacks
    topic: ufo
    holds: The UFO records of the rehearsal (those of the rooms ufo-early and ufo-1940s).
    data: data
    limit: {files: 150000, mb: 1000}
    status: open
  - name: ufo-early
    kind: room
    topic: ufo
    holds: Pages of UFO events that began up to 1939, and of the records that follow them.
    rule: {to: "1939"}
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: ufo-1940s
    kind: room
    topic: ufo
    holds: Pages of UFO events that began 1940-1949, and of the records that follow them.
    rule: {from: "1940", to: "1949"}
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: ufo-shared
    kind: room
    topic: ufo
    holds: Pages of the UFO hubs and of undated records.
    rule: shared
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: ghost-records
    kind: stacks
    topic: ghosts
    holds: Invented ghost records (test data; nothing here happened).
    data: data
    limit: {files: 1000, mb: 10}
    status: open
  - name: ghosts
    kind: room
    topic: ghosts
    holds: Pages of the invented ghost records.
    rule: shared
    limit: {mb: 100, alarm_mb: 70}
    status: open
  - name: api
    kind: generated
    serves: /api/
    from: rooms
    holds: The read-only API at /api/v1/, assembled from the rooms; the address index from the catalog.
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: data
    kind: generated
    serves: /data/
    from: rooms
    holds: The per-event JSON and ids.json at /data/, assembled from the rooms.
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: records
    kind: generated
    serves: /records/
    from: catalog
    holds: A forwarding page at every record's permanent address /records/<id>/.
    limit: {mb: 1000, alarm_mb: 700}
    status: open
  - name: xenograph-org.github.io
    kind: front
    holds: The front desk.
    status: open
  - name: catalog
    kind: catalog
    holds: The rehearsal catalog.
    status: open
"""


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, text=True,
                          env=dict(os.environ, **ENV)).stdout.strip()


def library(*argv):
    t = time.time()
    code = cli.main([str(x) for x in argv])
    return code, round(time.time() - t, 1)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- the clean library
def make_clean(archive, catalog_in, out):
    base = os.path.join(out, "clean")
    if os.path.isdir(base):
        shutil.rmtree(base, onerror=_force)
    stacks = os.path.join(base, "stacks", "ufo-records")
    ghosts = os.path.join(base, "stacks", "ghost-records")
    cat = os.path.join(base, "catalog")
    for d in (stacks, ghosts, cat):
        os.makedirs(d)
    read, _p = core.read_cards(catalog_in)
    keep = [c for c, _f, _n in read if c.get("room") in ROOMS and c.get("status") == "live"]
    for f in TOP_FILES:
        if os.path.isfile(os.path.join(archive, f)):
            shutil.copyfile(os.path.join(archive, f), os.path.join(stacks, f))
    for d in ("docs", "site", "validate"):
        if os.path.isdir(os.path.join(archive, d)):
            shutil.copytree(os.path.join(archive, d), os.path.join(stacks, d))
    for c in keep:
        src = os.path.join(archive, *c["path"].split("/"))
        dst = os.path.join(stacks, *c["path"].split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        if c["type"] == "picture":
            import yaml
            pic = yaml.safe_load(open(src, encoding="utf-8"))
            fp = (pic.get("file") or {}).get("path")
            if fp and os.path.isfile(os.path.join(archive, *fp.split("/"))):
                os.makedirs(os.path.dirname(os.path.join(stacks, *fp.split("/"))), exist_ok=True)
                shutil.copyfile(os.path.join(archive, *fp.split("/")), os.path.join(stacks, *fp.split("/")))
    git(stacks, "init", "-q", "-b", "main")
    git(stacks, "add", "-A")
    git(stacks, "commit", "-q", "-m", "Rehearsal stacks: the records of two rooms")
    shutil.copytree(GHOSTS, os.path.join(ghosts, "data"))
    for f, text in (("AGENTS.md", "# Ghost test stacks\n\nInvented test records; nothing here happened.\n"),
                    ("README.md", "# Ghost test stacks\n"), ("SOURCING.md", "# Sourcing\n\nNone: invented.\n"),
                    ("VERSION", "v0.0.1\n")):
        with open(os.path.join(ghosts, f), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    git(ghosts, "init", "-q", "-b", "main")
    git(ghosts, "add", "-A")
    git(ghosts, "commit", "-q", "-m", "Ghost test stacks")
    with open(os.path.join(cat, "shelves.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(SHELVES)
    shutil.copyfile(os.path.join(catalog_in, "pins.yaml"), os.path.join(cat, "pins.yaml"))
    open(os.path.join(cat, "log.jsonl"), "w").close()
    code, sec = library("catalog", "build", "--shelves", os.path.join(cat, "shelves.yaml"), "--stacks",
                        f"ufo-records={stacks}", "--stacks", f"ghost-records={ghosts}", "--out", cat)
    assert code == 0
    git(cat, "init", "-q", "-b", "main")
    git(cat, "add", "-A")
    git(cat, "commit", "-q", "-m", "Rehearsal catalog")
    ids = sorted([c["id"], c.get("type")] for c, _f, _n in read if c.get("status") == "live")
    common.dump_json(os.path.join(base, "known-ids.json"), ids)     # the whole archive's IDs, for validating
    t = time.time()
    code, _s = library("assemble", *args_of(base, sites=False), "--out", os.path.join(base, "sites"))
    assert code == 0
    return base, {"records_in_stacks": len(keep), "assemble_s": round(time.time() - t, 1)}


def args_of(base, sites=True):
    a = ["--catalog", os.path.join(base, "catalog"),
         "--stacks", f"ufo-records={os.path.join(base, 'stacks', 'ufo-records')}",
         "--stacks", f"ghost-records={os.path.join(base, 'stacks', 'ghost-records')}"]
    return a + (["--sites", os.path.join(base, "sites")] if sites else [])


def copy_of(clean, out, name):
    dst = os.path.join(out, name)
    if os.path.isdir(dst):
        shutil.rmtree(dst, onerror=_force)
    shutil.copytree(clean, dst)
    # the stacks copies keep their own git history; worktrees are made per operation
    return dst


def _force(func, path, _exc):
    os.chmod(path, 0o700)
    func(path)


def lib_of(base):
    return common.Library(os.path.join(base, "catalog"),
                          [f"ufo-records={os.path.join(base, 'stacks', 'ufo-records')}",
                           f"ghost-records={os.path.join(base, 'stacks', 'ghost-records')}"],
                          os.path.join(base, "sites"))


def publish(base, n):
    """What the reviewer and the Pages deployments do: copy every staged site of operation n into the sites, and
    fast-forward the stacks to the operation's branches."""
    lib = lib_of(base)
    w = common.load_json(os.path.join(base, "library-work", f"op-{n}", "waiting.json"), {})
    for name, src in (w.get("publish") or {}).items():
        common.replace_tree(src, os.path.join(base, "sites", name))
    for name in w.get("remove") or []:
        d = os.path.join(base, "sites", name)
        if os.path.isdir(d):
            shutil.rmtree(d)
    for name, path in lib.stacks.items():
        for br in (f"library/op-{n}", f"library/op-{n}-undo", f"library/op-{n}-remove"):
            if git(path, "branch", "--list", br):
                try:
                    git(path, "merge", "-q", "--ff-only", br)
                except subprocess.CalledProcessError:
                    pass


def digest(base, with_log=False):
    out = {}
    for name in sorted(os.listdir(os.path.join(base, "sites"))):
        out["sites/" + name] = common.tree_digest(os.path.join(base, "sites", name))
    cat = os.path.join(base, "catalog")
    out["catalog"] = {k: v for k, v in common.tree_digest(cat).items()
                      if with_log or k != "log.jsonl"}
    return out


def differences(a, b):
    out = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k) or {}, b.get(k) or {}
        out += [f"{k}/{f}" for f in sorted(set(x) | set(y)) if x.get(f) != y.get(f)]
    return out


def addresses_of(base, ids):
    """For each record: does its permanent address reach a full page (no JavaScript)?"""
    lib = lib_of(base)
    view = checks.View(os.path.join(base, "sites"))
    sv = checks.Sitesview(view)
    cards = lib.cards()
    bad = []
    rooms = {}
    for rid in ids:
        c = cards[rid]
        for path in common.page_paths(c):
            final, code = sv.follow(path)
            if code == 200:
                break
        ok = code == 200 and final.strip("/").split("/")[0] in view.mounts and final.rstrip("/").endswith(
            path.rstrip("/"))
        if ok:
            with open(view.resolve(final)[1], encoding="utf-8") as fh:
                ok = "<h1" in fh.read()
        if not ok:
            bad.append(f"{rid}: {path} -> {final} ({code})")
        else:
            r = final.strip("/").split("/")[0]
            rooms[r] = rooms.get(r, 0) + 1
    return {"full_pages": len(ids) - len(bad), "of": len(ids), "rooms": rooms, "bad": bad[:5]}


def drive(base, cmd, start_args, ids, until=None, check_each=True, max_rounds=12):
    """Run an operation to the end (or until a state), publishing whatever it waits for; after every logged state,
    check the permanent addresses of `ids`. Returns (n, [(state, address result)], seconds)."""
    t = time.time()
    lib = lib_of(base)
    code, _s = library(cmd, *args_of(base), *start_args, "--apply", *(["--until", until] if until else []))
    n = lib.operations()[-1][0]
    trail = []
    for _ in range(max_rounds):
        e = lib.operation(n)
        if check_each:
            trail.append((e["state"], addresses_of(base, ids)))
        if code == 0 or code == 2:
            break
        publish(base, n)
        code, _s = library(cmd, *args_of(base), "--resume", n, "--apply", *(["--until", until] if until else []))
    e = lib.operation(n)
    if check_each and (not trail or trail[-1][0] != e["state"]):
        trail.append((e["state"], addresses_of(base, ids)))
    return n, trail, round(time.time() - t, 1), code


def undo_all(base, cmd, n, max_rounds=12):
    lib = lib_of(base)
    for _ in range(max_rounds):
        code, _s = library(cmd, *args_of(base), "--undo", n, "--apply")
        if code in (0, 2):
            break
        publish(base, n)
        remove_retired_sites(base)
    return code, lib.operation(n)["state"]


def remove_retired_sites(base):
    """Sites of rooms that are no longer in the shelf list are unpublished (a local delete)."""
    lib = lib_of(base)
    names = set(lib.shelves().by_name)
    for name in os.listdir(os.path.join(base, "sites")):
        if name != common.FRONT and name not in names:
            shutil.rmtree(os.path.join(base, "sites", name))


def pick_ids(base, n=50):
    cards = lib_of(base).cards()
    plain = sorted(k for k, c in cards.items() if c.get("room") == "ufo-1940s" and c.get("type") in
                   ("report", "document", "analysis") and c.get("status") == "live")
    step = max(1, len(plain) // n)
    return plain[::step][:n]


# ---------------------------------------------------------------- D1-D5
def d1(clean, out):
    base = copy_of(clean, out, "d1")
    ids = pick_ids(base)
    before = addresses_of(base, ids)
    n, trail, sec, code = drive(base, "move", ["--ids", ",".join(ids), "--to", "ufo-early", "--pin",
                                               "--reason", "rehearsal: 50 records moved"], ids)
    rep = checks.check_library(lib_of(base), os.path.join(base, "catalog"), os.path.join(base, "sites"))
    return {"ids": len(ids), "before": before, "after_each_step": trail, "seconds": sec, "exit": code,
            "final_state": lib_of(base).operation(n)["state"],
            "check_library": {k: rep[k] for k in ("links", "addresses", "broken_sample", "hidden_front_folders")},
            "end_digest": digest(base)}, ids


def d2(clean, out, ids, reference):
    res = {}
    start = digest(clean)
    for stop in ("copied", "published", "flipped"):
        r = {}
        base = copy_of(clean, out, f"d2-{stop}-resume")
        move = ["--ids", ",".join(ids), "--to", "ufo-early", "--pin", "--reason", "rehearsal: 50 records moved"]
        n, _t, _s, _c = drive(base, "move", move, ids, until=stop, check_each=False)
        r["stopped_at"] = lib_of(base).operation(n)["state"]
        code, sec = 3, 0
        rounds = 0
        while code == 3 and rounds < 12:
            code, s = library("move", *args_of(base), "--resume", n, "--apply")
            sec += s
            rounds += 1
            if code == 3:
                publish(base, n)
        r["resumed_to"] = lib_of(base).operation(n)["state"]
        diff = differences(digest(base), reference)
        r["resume_vs_uninterrupted"] = {"differing_files": len(diff), "sample": diff[:8]}
        shutil.rmtree(base, onerror=_force)
        base = copy_of(clean, out, f"d2-{stop}-undo")
        n, _t, _s, _c = drive(base, "move", move, ids, until=stop, check_each=False)
        code, state = undo_all(base, "move", n)
        diff = differences(digest(base), start)
        r["undo"] = {"state": state, "exit": code, "differing_files_vs_clean": len(diff), "sample": diff[:8]}
        shutil.rmtree(base, onerror=_force)
        res[stop] = r
    return res


def d3(clean, out):
    base = copy_of(clean, out, "d3")
    start = digest(base)
    cards0 = {k: c.get("room") for k, c in lib_of(base).cards().items()}
    n1, _t, s1, c1 = drive(base, "split", ["--shelf", "ufo-1940s", "--into", "ufo-1940-1946,ufo-1947-1949",
                                           "--at", "1947"], [], check_each=False)
    mid = {k: c.get("room") for k, c in lib_of(base).cards().items()}
    rep_mid = checks.check_library(lib_of(base), os.path.join(base, "catalog"), os.path.join(base, "sites"))
    n2, _t, s2, c2 = drive(base, "merge", ["--shelves", "ufo-1940-1946,ufo-1947-1949", "--into", "ufo-1940s"],
                           [], check_each=False)
    end = {k: c.get("room") for k, c in lib_of(base).cards().items()}
    rep_end = checks.check_library(lib_of(base), os.path.join(base, "catalog"), os.path.join(base, "sites"))
    diff = differences(digest(base), start)
    return {"split": {"state": lib_of(base).operation(n1)["state"], "seconds": s1, "exit": c1,
                      "records_moved": sum(1 for k in cards0 if mid.get(k) != cards0[k]),
                      "check_library": {k: rep_mid[k] for k in ("links", "addresses")}},
            "merge": {"state": lib_of(base).operation(n2)["state"], "seconds": s2, "exit": c2,
                      "check_library": {k: rep_end[k] for k in ("links", "addresses")}},
            "placement_same_as_start": sum(1 for k in cards0 if end.get(k) != cards0[k]) == 0,
            "differing_files_vs_start": len(diff), "differing_by_site": _by_site(diff), "sample": diff[:12]}


def _by_site(diff):
    out = {}
    for d in diff:
        k = "/".join(d.split("/")[:2])
        out[k] = out.get(k, 0) + 1
    return out


def d4(clean, out):
    base = copy_of(clean, out, "d4")
    known = os.path.join(base, "known-ids.json")
    cards = lib_of(base).cards()
    start = digest(base)
    reports = sorted(k for k, c in cards.items() if c.get("room") == "ufo-1940s" and c.get("type") == "report")
    target = reports[len(reports) // 2]
    res = {"withdraw": {"id": target}}
    n, _t, sec, code = drive(base, "withdraw", ["--ids", target, "--reason", "rehearsal", "--privacy",
                                                "--known-ids", known], [], check_each=False)
    lib = lib_of(base)
    res["withdraw"].update({"state": lib.operation(n)["state"], "exit": code, "seconds": sec,
                            "card": lib.cards().get(target, {}).get("status")})
    code_p, body, _l = lib.sites.get(f"/records/{core.safe_id(target)}/")
    res["withdraw"]["notice"] = code_p == 200 and b"withdrawn" in body
    c, state = undo_all(base, "withdraw", n)
    lib = lib_of(base)
    res["withdraw"].update({"undo": state, "undo_exit": c, "card_after_undo": lib.cards().get(target, {}).get("status")})
    docs = sorted(k for k, c in lib.cards().items() if c.get("room") == "ufo-1940s" and c.get("type") == "person"
                  and c.get("status") == "live")
    keep, drop = docs[0], docs[1]
    res["merge_ids"] = {"keep": keep, "drop": drop}
    n, _t, sec, code = drive(base, "merge-ids", ["--keep", keep, "--drop", drop, "--reason", "rehearsal",
                                                 "--known-ids", known], [], check_each=False)
    lib = lib_of(base)
    res["merge_ids"].update({"state": lib.operation(n)["state"], "exit": code, "seconds": sec,
                             "card": lib.cards().get(drop, {}).get("status")})
    final, code_f = checks.Sitesview(checks.View(os.path.join(base, "sites"))).follow(
        f"/records/{core.safe_id(drop)}/")
    res["merge_ids"]["dropped_address_reaches"] = [final, code_f]
    c, state = undo_all(base, "merge-ids", n)
    lib = lib_of(base)
    res["merge_ids"].update({"undo": state, "undo_exit": c, "card_after_undo": lib.cards().get(drop, {}).get("status")})
    diff = differences(digest(base), start)
    res["differing_files_vs_start"] = len(diff)
    res["differing_by_site"] = _by_site(diff)
    res["sample"] = diff[:10]
    return res


def d5(clean, out):
    base = copy_of(clean, out, "d5")
    lib = lib_of(base)
    cards = lib.cards()
    sites = os.path.join(base, "sites")
    rec = sorted(k for k, c in cards.items() if c.get("room") == "ufo-early" and c.get("type") == "document")
    gone, extra, changed = rec[0], rec[1], rec[2]
    shutil.rmtree(os.path.join(sites, "ufo-early", "records", core.safe_id(gone)))
    shutil.copytree(os.path.join(sites, "ufo-early", "records", core.safe_id(extra)),
                    os.path.join(sites, "ufo-1940s", "records", core.safe_id(extra)))
    shard = os.path.join(base, "catalog", "cards", core.shard_name(core.safe_id(changed), 256) + ".jsonl")
    lines = open(shard, encoding="utf-8").read().splitlines()
    for i, ln in enumerate(lines):
        c = json.loads(ln)
        if c["id"] == changed:
            c["title"] = c["title"] + " (changed by hand)"
            lines[i] = core.dump_line(c)
    with open(shard, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    from xenograph_library.librarian import inventory
    rep = inventory.take(lib)
    found = [(p["shelf"], p["code"], p["where"]) for p in rep["problems"]]
    want = {"deleted page": any(p[1] == "missing-page" and core.safe_id(gone) in p[2] for p in found),
            "page too many": any(p[1] == "page-without-card" and core.safe_id(extra) in p[2] for p in found),
            "card changed": any(p[1] == "stale-card" and changed in p[2] for p in found)}
    return {"planted": {"deleted": gone, "extra": extra, "changed": changed}, "found": found, "all_three": want}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--archive", required=True)
    ap.add_argument("--catalog", required=True, help="a catalog of the archive (placement of every record)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="D1,D2,D3,D4,D5")
    ap.add_argument("--reuse", action="store_true", help="reuse <out>/clean if it exists")
    a = ap.parse_args(argv)
    os.environ.update(ENV)
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    resfile = os.path.join(out, "rehearsal.json")
    res = common.load_json(resfile, {})
    if a.reuse and os.path.isdir(os.path.join(out, "clean")):
        clean = os.path.join(out, "clean")
    else:
        log("building the clean library")
        clean, info = make_clean(os.path.abspath(a.archive), os.path.abspath(a.catalog), out)
        rep = checks.check_library(lib_of(clean), os.path.join(clean, "catalog"), os.path.join(clean, "sites"))
        res["clean"] = dict(info, check_library={k: rep[k] for k in ("files", "links", "addresses",
                                                                    "broken_sample", "hidden_front_folders",
                                                                    "cross_site_ok")},
                            rooms={r: checks.check_room(lib_of(clean), os.path.join(clean, "sites", r), r,
                                                        os.path.join(clean, "catalog"))[:10]
                                   for r in ("ufo-early", "ufo-1940s", "ghosts")},
                            sizes_mb={n: _mb(os.path.join(clean, "sites", n))
                                      for n in os.listdir(os.path.join(clean, "sites"))})
        common.dump_json(resfile, res)
    only = set(a.only.split(","))
    ids = None
    if "D1" in only or "D2" in only:
        log("D1")
        r, ids = d1(clean, out)
        ref = r.pop("end_digest")
        res["D1"] = r
        common.dump_json(resfile, res)
        if "D2" in only:
            log("D2")
            res["D2"] = d2(clean, out, ids, ref)
            common.dump_json(resfile, res)
        shutil.rmtree(os.path.join(out, "d1"), onerror=_force)
    for name, fn in (("D3", d3), ("D4", d4), ("D5", d5)):
        if name in only:
            log(name)
            try:
                res[name] = fn(clean, out)
            except Exception as e:          # report and go on with the next part
                import traceback
                res[name] = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]}
            common.dump_json(resfile, res)
            shutil.rmtree(os.path.join(out, name.lower()), onerror=_force)
    log("done:", resfile)
    return 0


def _mb(d):
    n = 0
    for root, _ds, fs in os.walk(d):
        n += sum(os.path.getsize(os.path.join(root, f)) for f in fs)
    return round(n / 1e6, 2)


if __name__ == "__main__":
    sys.exit(main())
