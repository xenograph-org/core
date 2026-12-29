"""Operations on reading rooms: move (with a pin), split (by date) and merge. A room holds built pages; "copy" builds
the target room with the proposed catalog, "publish" is its Pages deployment, the flip publishes the catalog, the
address index (api), the forwarding pages (records, front desk), and the forwarder is the old room rebuilt with a
forwarding page at each old address."""
import json
import os
import shutil

from xenograph_library.catalog import core
from xenograph_library.librarian import common, engine, generated, shelfedit
from xenograph_library.librarian.engine import Done, Wait


# ---------------------------------------------------------------- the published world
def active_rooms(lib, catalog):
    return [s["name"] for s in lib.shelves(catalog).of_kind("room") if s.get("status") != "retired"]


def room_base(lib, catalog, room):
    for p in generated.where_parts(catalog)["parts"]:
        if p["name"] == room:
            return p["base"]
    return f"/{room}/"


def published_rooms(lib, catalog, overrides=None):
    """{room: folder} of the rooms that are built: the published folders, with staged ones in their place."""
    out = {}
    for r in active_rooms(lib, catalog):
        d = (overrides or {}).get(r) or lib.sites.site_dir(r)
        if d and os.path.isdir(d):
            out[r] = d
    return out


def forwards_for(lib, room, catalog, extra=None):
    """{file id: room} of records that were in this room and are now elsewhere (the cards' earlier locations), plus
    the records an open operation is moving out."""
    out = {}
    for c in lib.cards(catalog).values():
        if c.get("status") == "live" and c.get("room") != room and any(
                x.get("shelf") == room for x in c.get("earlier") or []):
            out[core.safe_id(c["id"])] = c["room"]
    out.update(extra or {})
    return dict(sorted(out.items()))


def _digest_text(obj):
    import hashlib
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def where_digest(catalog):
    return _digest_text(common.tree_digest(os.path.join(catalog, "where")))


def stage_room(op, room, catalog, tag, extra_forwards=None):
    """Build a room into the work folder (skipped when the same catalog and forwards were built already)."""
    lib = op.lib
    out = os.path.join(lib.op_dir(op.n), tag, room)
    fw = forwards_for(lib, room, catalog, extra_forwards)
    key = _digest_text({"where": where_digest(catalog), "forwards": fw, "search": lib.search})
    mark = out + ".built"
    if os.path.isdir(out) and os.path.isfile(mark) and open(mark).read() == key:
        return out
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    lib.build_room(room, catalog, out, forwards=fw)
    with open(mark, "w") as fh:
        fh.write(key)
    return out


def stage_world(op, catalog, tag, rooms_override=None):
    """The front desk and the generated repositories for a catalog, assembled from the rooms (published, with
    staged ones in their place). Returns {site: folder}."""
    lib = op.lib
    rooms = published_rooms(lib, catalog, rooms_override)
    out_root = os.path.join(lib.op_dir(op.n), tag)
    key = _digest_text({"where": where_digest(catalog), "cards": _digest_text(common.tree_digest(
        os.path.join(catalog, "cards"))), "rooms": {r: _digest_text(common.tree_digest(d)) for r, d in rooms.items()}})
    mark = os.path.join(out_root, ".assembled")
    names = [common.FRONT] + sorted(generated.generated_shelves(lib.shelves(catalog)))
    if os.path.isfile(mark) and open(mark).read() == key and all(os.path.isdir(os.path.join(out_root, n))
                                                                 for n in names):
        return {n: os.path.join(out_root, n) for n in names}
    os.makedirs(out_root, exist_ok=True)
    got = generated.assemble(lib, catalog, rooms, out_root)
    with open(mark, "w") as fh:
        fh.write(key)
    return got


def unpublished(lib, staged, removed=()):
    """The sites whose published copy differs from the staged one ([] when all are published)."""
    if lib.sites.is_url or not lib.sites.where:
        return None        # cannot compare files; the caller checks addresses instead
    out = []
    for name, d in sorted(staged.items()):
        pub = lib.sites.site_dir(name)
        if not os.path.isdir(pub) or common.tree_digest(pub) != common.tree_digest(d):
            out.append(name)
    for name in removed:
        if os.path.isdir(lib.sites.site_dir(name)):
            out.append(name)
    return out


def publish_lines(lib, staged, names, removed=()):
    lines = []
    for n in names:
        if n in removed:
            lines.append(f"retire the site {n}: unpublish it (local: delete {lib.sites.site_dir(n)})")
        else:
            lines.append(f"{n}: replace the repository's contents with {staged[n]} and deploy it "
                         f"(local: copy it to {lib.sites.site_dir(n)})")
    return lines


def wait_for(lib, staged, removed=(), check=None):
    """None when everything staged is published (and `check()` passes), else a Wait."""
    names = unpublished(lib, staged, removed)
    if names is None:
        ok, why = check() if check else (True, "")
        return None if ok else Wait(*(publish_lines(lib, staged, sorted(staged)) + [f"(not yet: {why})"]),
                                    publish=staged, remove=removed)
    if names:
        return Wait(*publish_lines(lib, staged, names, removed),
                    publish={n: staged[n] for n in names if n in staged}, remove=[n for n in names if n in removed])
    if check:
        ok, why = check()
        if not ok:
            return Wait(f"published, but: {why}")
    return None


def page_of(lib, catalog, rid):
    cards = lib.cards(catalog)
    c = cards.get(rid)
    return common.page_path(c) if c else None


def full_page(lib, path):
    """The published address answers 200 with a page that is not a forwarding page."""
    code, body, _loc = lib.sites.get(path)
    return code == 200 and b'http-equiv="refresh"' not in body


def check_addresses(lib, catalog, ids, room):
    """Every permanent address leads, without JavaScript, to a full page in `room`."""
    base = room_base(lib, catalog, room)
    cards = lib.cards(catalog)
    for rid in ids:
        c = cards.get(rid)
        for path in common.page_paths(c):
            final, code, body = lib.sites.follow(path)
            if code == 200:
                break
        if code != 200 or not final.startswith(base) or b'http-equiv="refresh"' in body:
            return False, f"{path} leads to {final} ({code}), not a full page in {room}"
    return True, ""


# ---------------------------------------------------------------- shared steps of room operations
class RoomOperation(engine.Operation):
    """Records change rooms: `targets()` names the rooms that receive records, `sources()` those that lose them,
    `edit(catalog)` changes the lists, `moved()` gives {id: new room} once the proposed catalog exists."""
    describe_steps = {
        "copied": "build the receiving room(s) with the proposed catalog; check them; every moved page present",
        "published": "wait until the receiving room(s) are published; every moved page answers there",
        "flipped": "change the catalog's lists with the log line, rebuild the cards and check them (0 problems), "
                   "commit the catalog",
        "forwarded": "rebuild the front desk, api, data and records from the new catalog; wait until published (each "
                     "permanent address leads to the new room); then rebuild the room(s) the records left, with a "
                     "forwarding page at each old address; wait until published",
        "done": "confirm the old pages are gone (forwarders in their place); log done; rebuild the catalog",
    }

    def describe(self, state):
        return self.describe_steps.get(state, state)

    def proposed(self):
        return self.lib.stage_catalog(self.n, self.edit)

    def moved(self, catalog):
        """{id: room} of records whose room differs between the catalog now and the proposed one."""
        before = {k: c.get("room") for k, c in self.lib.cards().items() if c.get("status") == "live"}
        after = {k: c.get("room") for k, c in self.lib.cards(catalog).items() if c.get("status") == "live"}
        return {k: v for k, v in sorted(after.items()) if before.get(k) != v}

    def moving(self):
        return self.e.get("moving") or {}

    # The rooms that receive and lose records are the declared ones plus any the placement change reaches: a split
    # can send records that follow events now in both new rooms to the shared room, and a merge can take them back.
    def targets(self, moving=None):
        moving = self.moving() if moving is None else moving
        return sorted(set(self.declared_targets()) | set(moving.values()))

    def left_from(self):
        """{id: room it leaves}: the plan's old rooms, completed by the copied step's `left_from`."""
        return dict(self.e.get("old_rooms") or {}, **(self.e.get("left_from") or {}))

    def sources(self):
        lf = self.left_from()
        return sorted(set(self.declared_sources()) | {lf[k] for k in self.moving() if lf.get(k)})

    def step(self, state):
        lib = self.lib
        if state == "copied":
            cat = self.proposed()
            moving = self.moved(cat)
            if not moving:
                raise common.LibraryError("nothing would change room")
            before = {k: c.get("room") for k, c in lib.cards().items() if c.get("status") == "live"}
            staged = {r: stage_room(self, r, cat, "copy") for r in self.targets(moving)}
            from xenograph_library.librarian import checks
            for r, d in staged.items():
                ids = [k for k, v in moving.items() if v == r]
                probs = checks.check_room(lib, d, r, cat, required=ids)
                if probs:
                    raise common.LibraryError(f"room {r} as built for this operation has problems:\n  "
                                              + "\n  ".join(probs[:20]))
            return Done(moving=moving, left_from={k: before.get(k) for k in moving},
                        build={r: _digest_text(common.tree_digest(d))[:12]
                                              for r, d in staged.items()})
        if state == "published":
            cat = os.path.join(lib.op_dir(self.n), "catalog")
            if not os.path.isdir(cat):
                cat = self.proposed()
            staged = {r: stage_room(self, r, cat, "copy") for r in self.targets()}
            w = wait_for(lib, staged, check=lambda: self.moved_pages_answer(cat))
            return w or Done(url={r: lib.base_url + room_base(lib, cat, r) for r in self.targets()})
        if state == "flipped":
            # the lists change with the `flipped` line, in one catalog commit; after_flipped rebuilds the cards
            self.edit(lib.catalog)
            return Done()
        if state == "forwarded":
            # first the flip must be published (catalog, address index, forwarding pages), then the old rooms
            staged = stage_world(self, lib.catalog, "flip")
            ids = sorted(self.moving())
            w = wait_for(lib, staged, check=lambda: self.addresses_lead(ids))
            if w:
                return w
            staged = self.stage_sources("forward")
            w = wait_for(lib, staged, self.removed_sites(), check=lambda: self.old_addresses_forward())
            return w or Done()
        if state == "done":
            ok, why = self.old_addresses_forward()
            if not ok:
                return Wait(f"the old room(s) still show the moved pages: {why}")
            return Done(removed_commit=None)
        raise ValueError(state)

    def after_flipped(self):
        _files, probs = self.lib.build_catalog()
        if probs:
            raise common.LibraryError("catalog check after the flip: " + "; ".join(
                f"{c} {w}: {m}" for _l, c, w, m in probs[:5]) + f" (undo with --undo {self.n})")
        self.lib.commit_catalog(f"library: operation {self.n} ({self.op}): the cards after the flip")

    def after_done(self):
        self.lib.build_catalog()          # the cards now carry the old rooms in `earlier`
        self.lib.commit_catalog(f"library: operation {self.n} ({self.op}) done")

    def removed_sites(self):
        return ()

    def stage_sources(self, tag):
        moving = self.moving()
        left = self.left_from()
        staged = {}
        for r in self.sources():
            if r in self.removed_sites():
                continue
            # forwarding pages only for the records that left this room
            extra = {core.safe_id(k): v for k, v in moving.items() if left.get(k) == r}
            staged[r] = stage_room(self, r, self.lib.catalog, tag, extra)
        return staged

    def moved_pages_answer(self, cat):
        moving = self.moving() or self.moved(cat)
        cards = self.lib.cards(cat)
        for rid, room in moving.items():
            b = room_base(self.lib, cat, room).rstrip("/")
            if not any(full_page(self.lib, b + p) for p in common.page_paths(cards[rid])):
                return False, f"{b}{common.page_path(cards[rid])} is not published"
        return True, ""

    def addresses_lead(self, ids):
        by_room = {}
        for rid in ids:
            by_room.setdefault(self.moving()[rid], []).append(rid)
        for room, lst in by_room.items():
            ok, why = check_addresses(self.lib, self.lib.catalog, lst, room)
            if not ok:
                return ok, why
        return True, ""

    def old_addresses_forward(self):
        lib = self.lib
        old = self.left_from()
        cards = lib.cards()
        for rid, room in self.moving().items():
            src = old.get(rid)
            if not src:
                continue
            for path in common.page_paths(cards[rid]):
                old_url = room_base(lib, lib.catalog, src).rstrip("/") + path
                final, code, _b = lib.sites.follow(old_url)
                if code == 200:
                    break
            if code != 200 or not final.startswith(room_base(lib, lib.catalog, room)):
                return False, f"{old_url} does not forward to {room} (reaches {final}, {code})"
        return True, ""

    def holds(self, state):
        lib = self.lib
        if state == "copied":
            d = os.path.join(lib.op_dir(self.n), "copy")
            missing = [r for r in self.targets() if not os.path.isdir(os.path.join(d, r))]
            return (False, f"the staged build of {', '.join(missing)} is gone") if missing else (True, "")
        if state == "published":
            cat = os.path.join(lib.op_dir(self.n), "catalog")
            return self.moved_pages_answer(cat if os.path.isdir(cat) else lib.catalog)
        if state == "flipped":
            cards = lib.cards()
            wrong = [rid for rid, room in self.moving().items() if (cards.get(rid) or {}).get("room") != room]
            return (False, f"the catalog no longer gives {wrong[0]} to its new room") if wrong else (True, "")
        if state == "forwarded":
            return self.old_addresses_forward()
        return True, ""

    # -------------------------------------------------- undo
    def undo_steps(self, reached):
        lib = self.lib
        order = core.STEP_ORDER
        at = order.index(reached) if reached in order else 0
        steps = []
        if at >= order.index("flipped"):     # (a forwarded step may have been published before it was confirmed)
            steps.append(("sources-restored", self.undo_sources))
        if at >= order.index("flipped"):
            steps.append(("catalog-restored", self.undo_catalog))
        if at >= order.index("published"):
            steps.append(("targets-restored", self.undo_targets))
        steps.append(("work-removed", self.undo_work))
        return steps

    def undo_sources(self):
        """The rooms the records left get their full pages back (built from the catalog before the operation)."""
        cat = self.catalog_before()
        staged = {r: stage_room(self, r, cat, "undo-sources") for r in self.sources()
                  if r not in self.new_shelves()}
        return wait_for(self.lib, staged) or Done()

    def catalog_before(self):
        """The catalog as it was before the operation, staged in the work folder."""
        out = os.path.join(self.lib.op_dir(self.n), "catalog-before")
        if not os.path.isdir(out):
            os.makedirs(out)
            for f in ("shelves.yaml", "pins.yaml", "log.jsonl"):
                src = os.path.join(self.lib.catalog, f)
                if os.path.isfile(src):
                    shutil.copyfile(src, os.path.join(out, f))
            self.unedit(out)
            self.lib.build_catalog(out)
        return out

    def undo_catalog(self):
        lib = self.lib
        if not self.e.get("catalog_restored"):
            self.unedit(lib.catalog)
            _f, probs = lib.build_catalog()
            if probs:
                raise common.LibraryError("catalog check after restoring: " + "; ".join(
                    f"{c} {w}: {m}" for _l, c, w, m in probs[:5]))
            lib.commit_catalog(f"library: undo of operation {self.n} restores the catalog")
        rooms_override = {}
        staged = stage_world(self, lib.catalog, "undo-flip", rooms_override)
        return wait_for(lib, staged) or Done()

    def undo_targets(self):
        lib = self.lib
        cat = self.catalog_before() if not self.e.get("catalog_restored") else lib.catalog
        staged, removed = {}, []
        for r in self.targets():
            if r in self.new_shelves():
                removed.append(r)
            else:
                staged[r] = stage_room(self, r, cat, "undo-targets")
        return wait_for(lib, staged, removed) or Done()

    def undo_work(self):
        reached = self.e.get("reached") or self.e.get("state")
        if reached in ("started", "copied"):
            pass                      # nothing was published; the proposed catalog and builds are dropped
        shutil.rmtree(self.lib.op_dir(self.n), ignore_errors=True)
        return Done()

    def new_shelves(self):
        return ()


# ---------------------------------------------------------------- move
class MoveRooms(RoomOperation):
    op = "move"

    def plan(self, a):
        lib = self.lib
        cards = lib.cards()
        ids = a.ids
        to = a.to
        target = lib.shelf(to)
        if target.get("kind") != "room":
            raise common.LibraryError("internal: MoveRooms with a target that is not a room")
        if not a.pin:
            raise common.LibraryError("a move between rooms needs --pin (the rule would put the records back)")
        srcs = set()
        pins_before = {}
        pins = {p.get("id"): p for p in lib.pins()}
        for rid in ids:
            c = cards.get(rid)
            if not c or c.get("status") != "live":
                raise common.LibraryError(f"{rid}: no live card")
            if c.get("room") == to:
                raise common.LibraryError(f"{rid} is already in {to}")
            if target.get("topic") not in (c.get("topics") or []):
                raise common.LibraryError(f"{rid}: {to} is not a room of its topics")
            srcs.add(c.get("room"))
            pins_before[rid] = pins.get(rid)
        if target.get("status") == "retired":
            raise common.LibraryError(f"{to} is retired")
        if len(srcs) != 1:
            raise common.LibraryError(f"the records are in {len(srcs)} rooms ({', '.join(map(str, sorted(srcs)))}): "
                                      "move the records of one room at a time")
        reason = a.reason or f"moved by the librarian (move to {to})"
        return {"ids": ids, "from": sorted(srcs)[0] if len(srcs) == 1 else sorted(srcs), "to": to, "kind": "room",
                "reason": reason, "pins_before": pins_before,
                "old_rooms": {rid: cards[rid]["room"] for rid in ids}}

    def declared_targets(self):
        return [self.e["to"]]

    def declared_sources(self):
        f = self.e.get("from")
        return sorted(set(f)) if isinstance(f, list) else [f]

    def edit(self, catalog):
        shelfedit.set_pins(catalog, {rid: {"id": rid, "room": self.e["to"], "reason": self.e["reason"]}
                                     for rid in self.e["ids"]})

    def unedit(self, catalog):
        shelfedit.set_pins(catalog, {rid: p for rid, p in (self.e.get("pins_before") or {}).items()})


# ---------------------------------------------------------------- split and merge
def _rule_from(s):
    return s.get("rule") if isinstance(s.get("rule"), dict) else {}


class SplitRoom(RoomOperation):
    op = "split"

    def plan(self, a):
        lib = self.lib
        old = lib.shelf(a.shelf)
        if old.get("kind") != "room":
            raise common.LibraryError("split by date is for rooms; stacks are split with a rule over the records")
        if old.get("status") == "retired":
            raise common.LibraryError(f"{a.shelf} is retired")
        into = a.into
        if len(into) != 2 or not a.at:
            raise common.LibraryError("a room is split in two at a date: --into NEW1,NEW2 --at YYYY[-MM]")
        if old.get("rule") == "shared":
            raise common.LibraryError("the shared room has no dates to split at")
        used = set(lib.shelves().by_name) | {x for _k, e in lib.operations() for x in
                                             ([e.get("shelf")] if e.get("op") == "add-shelf" else [])}
        for nm in into:
            if nm in used:
                raise common.LibraryError(f"the name {nm} was used before (shelves.yaml or the log)")
        r = _rule_from(old)
        at = str(a.at)
        before = _before(at)
        if (r.get("from") and str(r["from"]) > before) or (r.get("to") and str(r["to"]) < at):
            raise common.LibraryError(f"{at} is not inside the room's years ({r.get('from')}-{r.get('to')})")
        r1 = {k: v for k, v in (("from", r.get("from")), ("to", before)) if v is not None}
        r2 = {k: v for k, v in (("from", at), ("to", r.get("to"))) if v is not None}
        cards = lib.cards()
        return {"from": a.shelf, "into": into, "kind": "room", "rules": {into[0]: r1, into[1]: r2},
                "status_before": old.get("status"),
                "old_rooms": {k: a.shelf for k, c in cards.items() if c.get("room") == a.shelf
                              and c.get("status") == "live"}}

    def declared_targets(self):
        return list(self.e["into"])

    def declared_sources(self):
        return [self.e["from"]]

    def new_shelves(self):
        return tuple(self.e["into"])

    def removed_sites(self):
        return ()

    def edit(self, catalog):
        old = shelfedit.get_shelf(catalog, self.e["from"])
        for nm in self.e["into"]:
            if shelfedit.get_shelf(catalog, nm):
                continue
            r = self.e["rules"][nm]
            span = f"{r.get('from', '..')}-{r.get('to', '..')}"
            shelfedit.append_shelf(catalog, {
                "name": nm, "kind": "room", "topic": old["topic"],
                "holds": f"Pages of {old['topic'].upper() if len(old['topic']) <= 3 else old['topic']} events that "
                         f"began {span}, and of the records that follow them (split from {self.e['from']}).",
                "rule": r, "limit": old.get("limit") or {"mb": 1000, "alarm_mb": 700}, "status": "open"})
        shelfedit.set_field(catalog, self.e["from"], "status", "retired")

    def unedit(self, catalog):
        for nm in reversed(self.e["into"]):
            if shelfedit.get_shelf(catalog, nm):
                shelfedit.remove_last_shelf(catalog, nm)
        shelfedit.set_field(catalog, self.e["from"], "status", self.e.get("status_before") or "planned")


class MergeRooms(RoomOperation):
    op = "merge"

    def plan(self, a):
        lib = self.lib
        shelves = [lib.shelf(x) for x in a.shelves]
        if len(shelves) < 2:
            raise common.LibraryError("merge at least two shelves: --shelves A,B")
        kinds = {s.get("kind") for s in shelves}
        topics = {s.get("topic") for s in shelves}
        if kinds != {"room"} or len(topics) != 1:
            raise common.LibraryError("merge rooms of one topic (stacks shelves: move their records with move)")
        if any(s.get("rule") == "shared" for s in shelves):
            raise common.LibraryError("the shared room is not merged with dated rooms")
        rules = [_rule_from(s) for s in shelves]
        frm = [str(r["from"]) for r in rules if r.get("from")]
        to = [str(r["to"]) for r in rules if r.get("to")]
        rule = {}
        if len(frm) == len(rules):
            rule["from"] = min(frm)
        if len(to) == len(rules):
            rule["to"] = max(to)
        into = a.into
        existing = lib.shelves().by_name.get(into)
        if existing and (existing.get("kind") != "room" or existing.get("topic") not in topics):
            raise common.LibraryError(f"{into} is not a room of topic {topics.pop()}")
        if existing and into not in a.shelves and existing.get("status") != "retired":
            raise common.LibraryError(f"{into} exists and is not one of the merged shelves (or a retired room)")
        cards = lib.cards()
        return {"from": list(a.shelves), "into": [into], "kind": "room", "rule": rule,
                "into_before": ({"status": existing.get("status"), "rule": existing.get("rule")} if existing else None),
                "status_before": {s["name"]: s.get("status") for s in shelves},
                "old_rooms": {k: c["room"] for k, c in cards.items() if c.get("room") in a.shelves
                              and c.get("status") == "live" and c.get("room") != into}}

    def declared_targets(self):
        return list(self.e["into"])

    def declared_sources(self):
        return [x for x in self.e["from"] if x not in self.e["into"]]

    def new_shelves(self):
        return tuple(self.e["into"]) if self.e.get("into_before") is None else ()

    def edit(self, catalog):
        into = self.e["into"][0]
        if shelfedit.get_shelf(catalog, into) is None:
            first = shelfedit.get_shelf(catalog, self.e["from"][0])
            shelfedit.append_shelf(catalog, {
                "name": into, "kind": "room", "topic": first["topic"],
                "holds": f"Pages of the records of {', '.join(self.e['from'])} (merged).", "rule": self.e["rule"],
                "limit": first.get("limit") or {"mb": 1000, "alarm_mb": 700}, "status": "open"})
        else:
            shelfedit.set_field(catalog, into, "rule", self.e["rule"])
            shelfedit.set_field(catalog, into, "status", "open")
        for nm in self.e["from"]:
            if nm != into:
                shelfedit.set_field(catalog, nm, "status", "retired")

    def unedit(self, catalog):
        into = self.e["into"][0]
        for nm, st in (self.e.get("status_before") or {}).items():
            if nm != into:
                shelfedit.set_field(catalog, nm, "status", st)
        before = self.e.get("into_before")
        if before is None:
            if shelfedit.get_shelf(catalog, into):
                shelfedit.remove_last_shelf(catalog, into)
        else:
            shelfedit.set_field(catalog, into, "rule", before["rule"])
            shelfedit.set_field(catalog, into, "status", before["status"])


def _before(at):
    """The last year (or month) before a cut: 1947 -> 1946, 1947-06 -> 1947-05."""
    if len(at) == 4:
        return str(int(at) - 1)
    y, m = int(at[:4]), int(at[5:7])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"
