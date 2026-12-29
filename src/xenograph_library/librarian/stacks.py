"""Operations that change the stacks: withdraw, merge-ids, and move between stacks shelves.

The stacks are git repositories. "Copy" is a commit on a branch `library/op-<n>` (made in a worktree in the work
folder, so the checkout itself is not touched) that passes `library validate` with the catalog's other IDs as known
IDs; "publish" is that branch merged into the checkout's branch (the reviewed pull request); the flip is the log line
and the rebuilt cards; then the generated repositories and the rooms are rebuilt and published.
"""
import json
import os
import re
import shutil

import yaml

from xenograph_library.catalog import core
from xenograph_library.librarian import common, engine, rooms
from xenograph_library.librarian.engine import Done, Wait

ID_CHARS = r"A-Za-z0-9:._-"


def token_rx(rid):
    return re.compile(r"(?<![" + ID_CHARS + r"])" + re.escape(rid) + r"(?![A-Za-z0-9:_-]|\.[A-Za-z0-9])")


def record_files(root):
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x != ".git")
        for f in sorted(files):
            if f.endswith((".yaml", ".yml")):
                out.append(os.path.join(d, f))
    return out


def remove_references(text, rid):
    """Remove `rid` from YAML lists (block items and flow lists). Returns (text, [lines that still name it])."""
    rx = token_rx(rid)
    if not rx.search(text):
        return text, []
    lines = text.split("\n")
    out, left = [], []
    for ln in lines:
        if not rx.search(ln):
            out.append(ln)
            continue
        m = re.match(r"^(\s*)-\s+['\"]?" + re.escape(rid) + r"['\"]?\s*$", ln)
        if m:
            continue                                     # a block list item
        m = re.match(r"^(.*?\[)(.*)(\].*)$", ln)
        if m and rx.search(m.group(2)):
            items = [x.strip() for x in m.group(2).split(",")]
            kept = [x for x in items if x.strip("'\"") != rid]
            if len(kept) != len(items):
                out.append(m.group(1) + ", ".join(kept) + m.group(3))
                continue
        out.append(ln)
        left.append(ln.strip())
    return "\n".join(out), left


def rewrite_references(text, old, new):
    return token_rx(old).sub(new, text)


class StacksOperation(engine.Operation):
    describe_steps = {
        "copied": "commit the change on a branch library/op-<n> of the stacks (in a worktree); validate it with the "
                  "catalog's other IDs as known IDs (0 errors)",
        "published": "wait until the branch is merged into the stacks checkout's branch",
        "flipped": "log the flip and rebuild the cards (the catalog check must give 0 problems)",
        "forwarded": "rebuild the front desk, api, data and records and wait until they are published; rebuild "
                     "the rooms whose pages change and wait until they are published",
        "done": "confirm every address; log done",
    }

    def describe(self, state):
        return self.describe_steps.get(state, state)

    # -------------------------------------------------- the branch
    def stacks_name(self):
        return self.e["stacks"]

    def stacks_path(self):
        name = self.stacks_name()
        if name not in self.lib.stacks:
            raise common.LibraryError(f"give the checkout of the stacks {name}: --stacks {name}=PATH")
        return self.lib.stacks[name]

    def branch(self, suffix=""):
        return f"library/op-{self.n}{suffix}"

    def worktree(self, suffix=""):
        return os.path.join(self.lib.op_dir(self.n), f"stacks{suffix}")

    def make_branch(self, suffix, change, message):
        """Create the branch in a worktree, apply change(root), commit. Returns the commit."""
        path = self.stacks_path()
        wt = self.worktree(suffix)
        br = self.branch(suffix)
        if os.path.isdir(wt):
            head = common.git(wt, "rev-parse", "HEAD")
            if common.git(wt, "log", "-1", "--format=%s") == message:
                return head
            common.git(path, "worktree", "remove", "--force", wt)
        if common.git(path, "status", "--porcelain", "--untracked-files=no"):
            raise common.LibraryError(f"the stacks checkout {self.stacks_name()} has uncommitted changes")
        if common.git(path, "rev-parse", "--verify", "--quiet", br, check=False):
            common.git(path, "branch", "-D", br)
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        common.git(path, "worktree", "add", "-q", "-b", br, wt, "HEAD")
        change(wt)
        common.git(wt, "add", "-A")
        common.git(wt, "commit", "-q", "-m", message)
        return common.git(wt, "rev-parse", "HEAD")

    def drop_branch(self, suffix=""):
        path = self.stacks_path()
        wt = self.worktree(suffix)
        if os.path.isdir(wt):
            common.git(path, "worktree", "remove", "--force", wt, check=False)
        common.git(path, "worktree", "prune", check=False)
        common.git(path, "branch", "-D", self.branch(suffix), check=False)

    def merged(self, commit):
        path = self.stacks_path()
        r = common.git(path, "merge-base", "--is-ancestor", commit, "HEAD", check=False)
        return r is not None

    def validate(self, root, unknown_ok=()):
        """library validate on a worktree; the catalog's other live IDs are known IDs."""
        ids = set()
        for c in self.lib.cards().values():
            if c.get("status") == "live" and c.get("stacks") != self.stacks_name():
                ids.add(c["id"])
        for extra in self.lib.known_ids_files:
            ids |= read_known_ids(extra)
        kf = os.path.join(self.lib.op_dir(self.n), "known-ids.json")
        common.dump_json(kf, sorted(ids - set(unknown_ok)))     # the validator's format: a JSON list of IDs
        sub = (self.lib.shelf(self.stacks_name()).get("data") or "data").split("/")

        def errors(tree):
            code, out = common.run_library_status(["--repo", tree, "validate", "--data", os.path.join(tree, *sub),
                                                   "-q", "--known-ids", kf])
            return code, out, {ln.strip() for ln in out.splitlines() if ln.startswith("ERROR")}

        code, out, after = errors(root)
        if code == 0:
            return out
        # The branch has errors. Refuse only those the change adds: errors the stacks already had at the commit the
        # branch starts from (a shelf validated against records it does not hold, say) are not this operation's.
        base = os.path.join(self.lib.op_dir(self.n), "stacks-base")
        if os.path.isdir(base):
            common.git(root, "worktree", "remove", "--force", base, check=False)
        common.git(root, "worktree", "add", "-q", "--detach", base, "HEAD~1")
        try:
            _c, _o, before = errors(base)
        finally:
            common.git(root, "worktree", "remove", "--force", base, check=False)
        new = sorted(after - before)
        if new or not after:
            raise common.LibraryError("the stacks branch does not validate (errors this change adds):\n  "
                                      + "\n  ".join((new or [out[-1500:]])[:20]))
        print(f"validate: {len(after)} errors on the branch, all already present before the change "
              f"({len(before)} before); none added")
        return out

    def cards_of_paths(self, rels):
        """IDs of the records at these stacks paths (data-relative or repository-relative)."""
        by_path = {c.get("path"): c["id"] for c in self.lib.cards().values()
                   if c.get("stacks") == self.stacks_name() and c.get("path")}
        return sorted({by_path[r] for r in rels if r in by_path})

    # -------------------------------------------------- shared steps
    def step(self, state):
        lib = self.lib
        if state == "copied":
            commit = self.make_branch("", self.change, self.message())
            changed = common.git(self.worktree(), "diff", "--name-only", "HEAD~1", "HEAD").splitlines()
            self.validate(self.worktree(), unknown_ok=self.gone_ids())
            return Done(commit=commit, changed=self.cards_of_paths(changed))
        if state == "published":
            if not self.merged(self.e["commit"]):
                return Wait(f"merge the branch {self.branch()} into the stacks {self.stacks_name()} and push "
                            f"(local: git -C {self.stacks_path()} merge --ff-only {self.branch()})")
            return Done()
        if state == "flipped":
            self.check_flip()
            return Done()
        if state == "forwarded":
            staged = rooms.stage_world(self, lib.catalog, "flip")
            w = rooms.wait_for(lib, staged, check=self.addresses_ok)
            if w:
                return w
            staged = {r: rooms.stage_room(self, r, lib.catalog, "rooms") for r in self.affected_rooms()}
            w = rooms.wait_for(lib, staged, check=self.rooms_ok)
            return w or Done()
        if state == "done":
            ok, why = self.addresses_ok()
            if not ok:
                return Wait(why)
            return Done(removed_commit=self.e.get("commit"))
        raise ValueError(state)

    def check_flip(self):
        """Build the cards as they will be after the flip, in the work folder, before anything changes."""
        n = self.n

        def edit(cat):
            with open(os.path.join(cat, "log.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps({"n": 10 ** 9, "ref": n, "date": common.today(), "state": "flipped"}) + "\n")
        self.lib.stage_catalog(n, edit)

    def after_flipped(self):
        _f, probs = self.lib.build_catalog()
        if probs:
            raise common.LibraryError("catalog check after the flip: " + "; ".join(
                f"{c} {w}: {m}" for _l, c, w, m in probs[:5]) + f" (undo with --undo {self.n})")
        self.lib.commit_catalog(f"library: operation {self.n} ({self.op}): the cards after the flip")

    def after_done(self):
        self.lib.build_catalog()
        self.lib.commit_catalog(f"library: operation {self.n} ({self.op}) done")

    def affected_rooms(self):
        """Rooms that showed a removed record or a record whose file changed."""
        before = self.e.get("rooms") or {}
        cards = self.lib.cards()
        out = set(before.values())
        for rid in self.e.get("changed") or []:
            r = (cards.get(rid) or {}).get("room")
            if r:
                out.add(r)
        return sorted(x for x in out if x and self.lib.sites.site_dir(x) and os.path.isdir(self.lib.sites.site_dir(x)))

    def rooms_ok(self):
        for rid, room in (self.e.get("rooms") or {}).items():
            c = {"id": rid, "type": (self.e.get("cards") or {}).get(rid, {}).get("type")}
            path = rooms.room_base(self.lib, self.lib.catalog, room).rstrip("/") + common.page_path(c)
            if rooms.full_page(self.lib, path):
                return False, f"{path} still shows the record"
        return True, ""

    def holds(self, state):
        if state == "copied":
            ok = os.path.isdir(self.worktree())
            return (ok, "" if ok else "the branch's worktree is gone")
        if state in ("published", "flipped", "forwarded"):
            ok = self.merged(self.e["commit"])
            return (ok, "" if ok else "the stacks no longer hold the merged commit")
        return True, ""

    # -------------------------------------------------- undo
    def undo_steps(self, reached):
        order = core.STEP_ORDER
        at = order.index(reached) if reached in order else 0
        steps = []
        if at >= order.index("published"):
            steps.append(("stacks-restored", self.undo_stacks))
        if at >= order.index("flipped"):
            # the cards first, then the rooms, then what is built from the rooms (front desk, api, data, records)
            steps.append(("catalog-restored", self.undo_catalog))
            steps.append(("rooms-restored", self.undo_rooms))
            steps.append(("world-restored", self.undo_world))
        steps.append(("work-removed", self.undo_work))
        return steps

    def undo_stacks(self):
        commit = self.e["commit"]
        rev = self.make_branch("-undo", lambda wt: common.git(wt, "revert", "--no-commit", commit),
                               f"Undo library operation {self.n} ({self.op})")
        if not self.merged(rev):
            return Wait(f"merge the branch {self.branch('-undo')} into the stacks {self.stacks_name()} and push "
                        f"(local: git -C {self.stacks_path()} merge --ff-only {self.branch('-undo')})")
        return Done(undo_commit=rev)

    def undo_catalog(self):
        lib = self.lib
        _f, probs = lib.build_catalog()
        if probs:
            raise common.LibraryError("catalog check after the undo: " + "; ".join(
                f"{c} {w}: {m}" for _l, c, w, m in probs[:5]))
        lib.commit_catalog(f"library: undo of operation {self.n} ({self.op}): cards restored")
        return Done()

    def undo_world(self):
        staged = rooms.stage_world(self, self.lib.catalog, "undo-flip")
        return rooms.wait_for(self.lib, staged) or Done()

    def undo_rooms(self):
        staged = {r: rooms.stage_room(self, r, self.lib.catalog, "undo-rooms") for r in self.affected_rooms()}
        return rooms.wait_for(self.lib, staged) or Done()

    def undo_work(self):
        self.drop_branch("")
        self.drop_branch("-undo")
        shutil.rmtree(self.lib.op_dir(self.n), ignore_errors=True)
        return Done()

    def addresses_ok(self):
        return True, ""

    def gone_ids(self):
        return ()


class Withdraw(StacksOperation):
    op = "withdraw"

    def plan(self, a):
        lib = self.lib
        cards = lib.cards()
        if not (a.reason or "").strip():
            raise common.LibraryError("say why (--reason)")
        stacks = set()
        info = {}
        for rid in a.ids:
            c = cards.get(rid)
            if not c or c.get("status") != "live":
                raise common.LibraryError(f"{rid}: no live card")
            stacks.add(c["stacks"])
            title = a.title or ("A withdrawn record" if a.privacy else c.get("title"))
            info[rid] = {"type": c.get("type"), "title": title}
        if len(stacks) != 1:
            raise common.LibraryError("withdraw records of one stacks shelf at a time")
        return {"ids": list(a.ids), "stacks": stacks.pop(), "reason": a.reason, "cards": info,
                "rooms": {rid: cards[rid].get("room") for rid in a.ids},
                "paths": {rid: cards[rid].get("path") for rid in a.ids}}

    def message(self):
        return f"Withdraw {', '.join(self.e['ids'])} (library operation {self.n})"

    def gone_ids(self):
        return tuple(self.e["ids"])

    def change(self, root):
        for rid in self.e["ids"]:
            p = os.path.join(root, *self.e["paths"][rid].split("/"))
            if os.path.isfile(p):
                os.remove(p)
        left = []
        for f in record_files(root):
            with open(f, encoding="utf-8", newline="") as fh:
                text = fh.read()
            new = text
            for rid in self.e["ids"]:
                new, rest = remove_references(new, rid)
                left += [f"{os.path.relpath(f, root)}: {x}" for x in rest if ":" in x.split("#")[0]
                         and re.match(r"^[\w-]+:\s*['\"]?" + re.escape(rid) + r"['\"]?\s*$", x)]
            if new != text:
                with open(f, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new)
        if left:
            raise common.LibraryError("these fields name the record and cannot simply be removed; edit them first "
                                      "(a normal reviewed change), then withdraw:\n  " + "\n  ".join(left[:20]))

    def addresses_ok(self):
        for rid in self.e["ids"]:
            c = {"id": rid, "type": self.e["cards"][rid]["type"]}
            code, body, _l = self.lib.sites.get(common.page_path(c))
            if code != 200 or b"withdrawn" not in body:
                return False, f"{common.page_path(c)} does not show the withdrawal notice yet"
        return True, ""


class MergeIds(StacksOperation):
    op = "merge-ids"

    def plan(self, a):
        lib = self.lib
        cards = lib.cards()
        if not (a.reason or "").strip():
            raise common.LibraryError("say why (--reason)")
        keep = cards.get(a.keep)
        if not keep or keep.get("status") != "live":
            raise common.LibraryError(f"{a.keep}: no live card")
        info = {}
        for rid in a.drop:
            c = cards.get(rid)
            if not c or c.get("status") != "live":
                raise common.LibraryError(f"{rid}: no live card")
            if c.get("type") != keep.get("type"):
                raise common.LibraryError(f"{rid} is a {c.get('type')}, {a.keep} a {keep.get('type')}")
            if c.get("stacks") != keep.get("stacks"):
                raise common.LibraryError("merge records of one stacks shelf")
            info[rid] = {"type": c.get("type"), "title": c.get("title")}
        return {"ids": list(a.drop), "into": a.keep, "stacks": keep["stacks"], "reason": a.reason, "cards": info,
                "rooms": {rid: cards[rid].get("room") for rid in a.drop},
                "paths": {rid: cards[rid].get("path") for rid in a.drop}}

    def message(self):
        return f"Merge {', '.join(self.e['ids'])} into {self.e['into']} (library operation {self.n})"

    def gone_ids(self):
        return tuple(self.e["ids"])

    def change(self, root):
        for rid in self.e["ids"]:
            p = os.path.join(root, *self.e["paths"][rid].split("/"))
            if os.path.isfile(p):
                os.remove(p)
        for f in record_files(root):
            with open(f, encoding="utf-8", newline="") as fh:
                text = fh.read()
            new = text
            for rid in self.e["ids"]:
                new = rewrite_references(new, rid, self.e["into"])
            if new != text:
                new = _dedupe_block_lists(new)
                with open(f, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new)

    def affected_rooms(self):
        out = set(super().affected_rooms())
        r = (self.lib.cards().get(self.e["into"]) or {}).get("room")
        if r and self.lib.sites.site_dir(r) and os.path.isdir(self.lib.sites.site_dir(r)):
            out.add(r)
        return sorted(out)

    def addresses_ok(self):
        kept = self.lib.cards().get(self.e["into"])
        want = common.page_path(kept)
        for rid in self.e["ids"]:
            c = {"id": rid, "type": self.e["cards"][rid]["type"]}
            code, body, _l = self.lib.sites.get(common.page_path(c))
            if code != 200 or want.encode() not in body:
                return False, f"{common.page_path(c)} does not forward to {want} yet"
        return True, ""


def _dedupe_block_lists(text):
    """After a rewrite, a block list may name the kept ID twice: keep the first."""
    out, seen, indent = [], set(), None
    for ln in text.split("\n"):
        m = re.match(r"^(\s*)-\s+(\S+)\s*$", ln)
        if m:
            if indent != m.group(1):
                indent, seen = m.group(1), set()
            if m.group(2) in seen:
                continue
            seen.add(m.group(2))
        else:
            indent, seen = None, set()
        out.append(ln)
    return "\n".join(out)


class MoveStacks(StacksOperation):
    """Records move between two stacks shelves (repositories) of one topic. The copy is a branch of the target
    repository; the old files leave the source in a second branch at `done` (MOVED.md lists where they went)."""
    op = "move"
    describe_steps = dict(StacksOperation.describe_steps, copied="commit the records to a branch of the target "
                          "stacks (worktree) and validate the target with the catalog's other IDs as known IDs",
                          published="wait until the branch is merged into the target stacks",
                          done="remove the files from the source stacks on a branch, with a line per record in "
                               "MOVED.md; wait until merged; log done")

    def plan(self, a):
        lib = self.lib
        cards = lib.cards()
        to = lib.shelf(a.to)
        src = set()
        for rid in a.ids:
            c = cards.get(rid)
            if not c or c.get("status") != "live":
                raise common.LibraryError(f"{rid}: no live card")
            src.add(c["stacks"])
        if len(src) != 1:
            raise common.LibraryError("move records of one stacks shelf at a time")
        frm = src.pop()
        if frm == a.to:
            raise common.LibraryError(f"the records are in {a.to} already")
        if lib.shelf(frm).get("topic") != to.get("topic"):
            raise common.LibraryError("stacks shelves of one topic only (a record keeps its topic)")
        return {"ids": list(a.ids), "from": frm, "to": a.to, "kind": "stacks", "stacks": a.to,
                "paths": {rid: cards[rid]["path"] for rid in a.ids},
                "rooms": {}, "cards": {rid: {"type": cards[rid].get("type")} for rid in a.ids}}

    def message(self):
        return f"Receive {len(self.e['ids'])} records from {self.e['from']} (library operation {self.n})"

    def change(self, root):
        src_root = self.lib.stacks[self.e["from"]]
        sdata = self.lib.shelf(self.e["from"]).get("data") or "data"
        tdata = self.lib.shelf(self.e["to"]).get("data") or "data"
        for rid, rel in self.e["paths"].items():
            inner = rel[len(sdata) + 1:] if sdata not in ("", ".") and rel.startswith(sdata + "/") else rel
            dst = os.path.join(root, *([tdata] if tdata not in ("", ".") else []), *inner.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(src_root, *rel.split("/")), dst)

    def stacks_path(self):
        return self.lib.stacks[self.e["to"]]

    def step(self, state):
        if state == "copied":
            if self.e["from"] not in self.lib.stacks or self.e["to"] not in self.lib.stacks:
                raise common.LibraryError("give both stacks checkouts with --stacks")
            commit = self.make_branch("", self.change, self.message())
            self.validate(self.worktree())
            return Done(commit=commit, changed=[])
        if state == "forwarded":
            staged = rooms.stage_world(self, self.lib.catalog, "flip")
            return rooms.wait_for(self.lib, staged) or Done()
        if state == "done":
            src = self.lib.stacks[self.e["from"]]
            wt = os.path.join(self.lib.op_dir(self.n), "stacks-source")
            br = f"library/op-{self.n}-remove"
            if not os.path.isdir(wt):
                common.git(src, "worktree", "add", "-q", "-b", br, wt, "HEAD")
                lines = []
                for rid, rel in sorted(self.e["paths"].items()):
                    p = os.path.join(wt, *rel.split("/"))
                    if os.path.isfile(p):
                        os.remove(p)
                    lines.append(f"| {rid} | {self.e['to']} | {rel} |\n")
                mp = os.path.join(wt, "MOVED.md")
                head = "" if os.path.isfile(mp) else ("# Records that moved to another repository\n\n"
                                                      "| Record | Now in | Was at |\n|---|---|---|\n")
                with open(mp, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(head + "".join(lines))
                common.git(wt, "add", "-A")
                common.git(wt, "commit", "-q", "-m", f"Records moved to {self.e['to']} (library operation {self.n})")
            commit = common.git(wt, "rev-parse", "HEAD")
            if common.git(src, "merge-base", "--is-ancestor", commit, "HEAD", check=False) is None:
                return Wait(f"merge the branch {br} into the stacks {self.e['from']} and push "
                            f"(local: git -C {src} merge --ff-only {br})")
            return Done(removed_commit=commit)
        return super().step(state)

    def undo_steps(self, reached):
        order = core.STEP_ORDER
        at = order.index(reached) if reached in order else 0
        steps = []
        if at >= order.index("flipped"):
            steps.append(("catalog-restored", self.undo_flip))
        if at >= order.index("published"):
            steps.append(("stacks-restored", self.undo_stacks))
        steps.append(("work-removed", self.undo_work))
        return steps

    def undo_flip(self):
        # with the operation undoing, the source copy counts again (catalog/core.py in_transit)
        lib = self.lib
        _f, probs = lib.build_catalog()
        if probs:
            raise common.LibraryError("catalog check after the undo: " + "; ".join(
                f"{c} {w}: {m}" for _l, c, w, m in probs[:5]))
        lib.commit_catalog(f"library: undo of operation {self.n} (move): cards restored")
        staged = rooms.stage_world(self, lib.catalog, "undo-flip")
        return rooms.wait_for(lib, staged) or Done()


def read_known_ids(path):
    """IDs from a known-IDs file: a JSON list of IDs, of [id, type] pairs, or {"ids": ...} (the front door's ids.json)."""
    with open(path, encoding="utf-8") as fh:
        k = json.load(fh)
    if isinstance(k, dict):
        k = k.get("ids") or []
    return {x[0] if isinstance(x, (list, tuple)) else x for x in k}



assert yaml  # (pyyaml is a dependency of the package)
