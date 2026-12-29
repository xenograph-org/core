"""Catalog model: the shelf list, cards, the address index, the summary, and the check.

Formats (format 1) are described in the catalog repository's README; this module is the reference.
Building is deterministic: the same shelf list, pins, log and records give the same bytes.
"""
import collections
import json
import os
import re
import subprocess

import yaml

from xenograph_library import __version__, scripts

FORMAT = 1
KINDS = ("stacks", "room", "front", "core", "catalog", "generated")
SHELF_STATUS = ("planned", "open", "full", "retired")
CARD_STATUS = ("live", "moved", "merged", "withdrawn")
CARD_KEYS = ("id", "type", "title", "date", "place", "topics", "stacks", "path", "room", "status", "earlier")
# operations the move log can record (written by the stage 2 commands of docs/librarian.md, or by hand)
LOG_OPS = ("add-shelf", "move", "split", "merge", "checkout", "inventory", "withdraw", "merge-ids", "edition",
           "retire-shelf")
# `undoing`: an undo that waits for something to be published (its line names the undo step); `undone` ends it
LOG_STATES = ("started", "copied", "published", "flipped", "forwarded", "done", "undoing", "undone")
STEP_ORDER = ("started", "copied", "published", "flipped", "forwarded", "done")
# a card that is not live keeps its ID reserved: the log entry that ended it
END_OPS = {"withdraw": "withdrawn", "merge-ids": "merged", "move": "moved"}
TITLE_MAX = 120
# Generated repositories serve one path at the root of the domain (a project site of the organization answers at
# /<repository name>/): `api` serves /api/ (today's /api/v1/), `data` serves /data/, `records` serves the forwarding
# pages at /records/<id>/. Their size is estimated per live card until measured (bytes per card, measured on the
# single site at v0.247.0: API 298 MB and /data 202 MB for 66,211 records; a forwarding page is about 740 bytes).
GENERATED_BYTES = {"api": 4500, "data": 3050, "records": 760}
# Top-level paths the front desk writes. A room or generated repository with one of these names would hide the
# front desk's folder (GitHub Pages serves a project site at /<name>/ before the organization site's folder).
FRONT_PATHS = ("about", "assets", "blue-book", "categories", "claims", "collections", "countries", "events",
               "government", "kinds", "media", "pagefind", "proceedings", "search", "stubs", "topics", "years",
               "404.html", "index.html", "favicon.svg", "robots.txt", "llms.txt", "llms-full.txt")
# the paths the front desk build also writes but hands to a generated repository of that name when there is one
FRONT_HANDOVER = ("api", "data", "records")


class CatalogError(Exception):
    """A catalog cannot be built (missing stacks, a broken shelf list)."""


def _split():
    return scripts.load("site/split.py")


def safe_id(rid):
    return _split().safe_id(rid)


def fnv1a(s):
    return _split().fnv1a(s)


def shard_name(key, shards):
    width = max(2, len(f"{shards - 1:x}"))
    return f"{fnv1a(key) % shards:0{width}x}"


def dump_line(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


# ---------------------------------------------------------------- shelves
class Shelves:
    """shelves.yaml. Problems found while reading are kept in .problems as (code, where, message)."""

    def __init__(self, path):
        self.path = path
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        self.raw = raw
        self.card_shards = int(raw.get("card_shards") or 256)
        self.address_shards = int(raw.get("address_shards") or 256)
        self.list = list(raw.get("shelves") or [])
        self.by_name = {}
        self.problems = []
        for i, s in enumerate(self.list):
            where = f"shelves.yaml shelves/{i}"
            name = s.get("name")
            if not name or not re.match(r"^[a-z0-9][a-z0-9.-]*$", str(name)):
                self.problems.append(("bad-shelf", where, f"name {name!r}: lower-case letters, digits, '.', '-'"))
                continue
            if name in self.by_name:
                self.problems.append(("bad-shelf", where, f"shelf {name} is listed twice"))
                continue
            self.by_name[name] = s
            if s.get("kind") not in KINDS:
                self.problems.append(("bad-shelf", where, f"{name}: kind must be one of {', '.join(KINDS)}"))
            if s.get("status") not in SHELF_STATUS:
                self.problems.append(("bad-shelf", where, f"{name}: status must be one of {', '.join(SHELF_STATUS)}"))
            if s.get("kind") in ("stacks", "room") and not s.get("topic"):
                self.problems.append(("bad-shelf", where, f"{name}: a {s.get('kind')} shelf needs a topic"))
            if s.get("kind") == "room":
                rule = s.get("rule")
                if rule != "shared" and not isinstance(rule, dict):
                    self.problems.append(("bad-shelf", where, f"{name}: rule must be 'shared' or {{from, to}}"))
            if s.get("kind") in ("room", "generated") and name in FRONT_PATHS:
                self.problems.append(("bad-shelf", where, f"{name}: the front desk writes /{name}; a repository of "
                                                          "that name would hide it"))
            if s.get("kind") == "generated":
                if s.get("serves") != f"/{name}/":
                    self.problems.append(("bad-shelf", where, f"{name}: a generated repository serves /{name}/ "
                                                              f"(serves: /{name}/), the path its name gives it"))
                if s.get("from") not in ("rooms", "catalog"):
                    self.problems.append(("bad-shelf", where, f"{name}: from must be rooms or catalog"))
                lim = s.get("limit") or {}
                if not lim.get("mb") or not lim.get("alarm_mb") or lim["alarm_mb"] >= lim["mb"]:
                    self.problems.append(("bad-shelf", where, f"{name}: a generated repository needs limit "
                                                              "{mb, alarm_mb} with the alarm below the limit"))
            if not str(s.get("holds") or "").strip():
                self.problems.append(("bad-shelf", where, f"{name}: say what belongs there (holds)"))
        for topic in sorted({s.get("topic") for s in self.list if s.get("kind") == "room"} - {None}):
            shared = [s["name"] for s in self.rooms(topic) if s.get("rule") == "shared"]
            if len(shared) != 1:
                self.problems.append(("bad-shelf", "shelves.yaml",
                                      f"topic {topic}: needs exactly one room with rule: shared (has {len(shared)})"))

    def of_kind(self, kind):
        return [s for s in self.list if s.get("kind") == kind and s.get("name") in self.by_name]

    def rooms(self, topic=None, active=False):
        return [s for s in self.of_kind("room") if (topic is None or s.get("topic") == topic)
                and not (active and s.get("status") == "retired")]

    def scheme(self, topic, pins):
        """The partition rule's scheme (split/partition.py) for one topic's rooms; pins are its hand-placed moves."""
        rooms = self.rooms(topic, active=True)
        if not rooms:
            return None
        shared = [s["name"] for s in rooms if s.get("rule") == "shared"]
        if len(shared) != 1:
            raise CatalogError(f"topic {topic}: needs exactly one active room with rule: shared")
        parts = []
        for s in rooms:
            if s.get("rule") == "shared":
                continue
            p = {"name": s["name"]}
            for k in ("from", "to"):
                if (s.get("rule") or {}).get(k) is not None:
                    p[k] = str(s["rule"][k])
            parts.append(p)
        limit = max([(s.get("limit") or {}).get("mb") or 0 for s in rooms] or [0]) or 1000
        moves = {p["id"]: p["room"] for p in pins if p.get("room") in {r["name"] for r in rooms}}
        return {"limit_mb": limit, "multi": "own_date",
                "topics": {topic: {"shared": shared[0], "parts": parts}}, "moves": moves}


def load_pins(path):
    if not path or not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return list((yaml.safe_load(fh) or {}).get("pins") or [])


def load_log(path):
    """[(line number, entry or None, error)]"""
    out = []
    if not path or not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
                out.append((n, e if isinstance(e, dict) else None, None if isinstance(e, dict) else "not an object"))
            except ValueError as ex:
                out.append((n, None, f"not JSON ({ex.msg})"))
    return out


# ---------------------------------------------------------------- cards
def _clean(s):
    return " ".join(str(s or "").split()) or None


def _clip(s, n=TITLE_MAX):
    s = _clean(s)
    if not s or len(s) <= n:
        return s
    return s[: n - 1].rsplit(" ", 1)[0].rstrip(",;: ") + "…"


def _first_sentence(s, n=90):
    s = _clean(s)
    if not s:
        return None
    m = re.match(r"^(.+?[.!?])(\s|$)", s)
    first = m.group(1) if m and len(m.group(1)) >= 20 else s
    return _clip(first, n)


def _value(v):
    """The machine value of a date or value object (first candidate when conflicting), as a string."""
    if isinstance(v, dict):
        if v.get("status") == "conflicting":
            for c in v.get("candidates") or []:
                s = _value(c)
                if s:
                    return s
        v = v.get("value") if v.get("value") is not None else v.get("start")
    if v is None or isinstance(v, (dict, list)):
        return None
    return str(v)


def card_date(rtype, r):
    if rtype == "event":
        v = (r.get("period") or {}).get("start")
    elif rtype == "report":
        v = (r.get("observed") or {}).get("start") or r.get("reported_at")
    elif rtype == "context":
        v = (r.get("time_window") or {}).get("start")
    elif rtype == "link":
        v = r.get("created")
    elif rtype == "collection":
        v = (r.get("period") or {}).get("start")
    else:
        v = r.get("date")
    s = _value(v)
    m = re.match(r"^\d{4}(?:-\d{2}(?:-\d{2})?)?", s or "")
    return m.group(0) if m else None


def card_place(rtype, r):
    if rtype == "event":
        return _clean(r.get("region"))
    if rtype == "report":
        return _clip((r.get("location") or {}).get("as_written"), 80)
    if rtype == "context":
        return _clean((r.get("site") or {}).get("name"))
    return None


def card_title(rtype, r):
    """The record's name as the website lists it (site/build_site.py Site.title_of, shortened): private people
    keep their label, never a name."""
    rid = r.get("id")
    if rtype in ("document", "analysis", "event", "collection", "claim", "topic", "picture"):
        return _clip(r.get("title")) or rid
    if rtype == "person":
        if r.get("public") is True and r.get("display") and not r.get("minor"):
            return _clip(r["display"])
        return _clip(r.get("label")) or rid
    if rtype == "source":
        return _clip(r.get("name")) or rid
    if rtype == "report":
        loc = _clean((r.get("location") or {}).get("as_written"))
        when = card_date(rtype, r)
        if loc:
            return _clip(f"{loc}, {when}" if when and when not in loc else loc)
        return _first_sentence(r.get("summary")) or rid
    if rtype == "context":
        site = _clean((r.get("site") or {}).get("name"))
        layer = str(r.get("layer") or "context").replace("_", " ")
        return _clip(f"{layer[:1].upper() + layer[1:]}: {site}") if site else (_first_sentence(r.get("fact")) or rid)
    if rtype == "link":
        return f"{str(r.get('type') or 'link').replace('_', ' ')} ({len(r.get('members') or [])} records)"
    return rid


def make_card(rtype, r, stacks, data_dir, topics, room):
    path = r.get("_path") or ""
    if path.startswith("data/") and data_dir != "data":
        d = data_dir.strip("/")
        path = path[5:] if d in ("", ".") else d + "/" + path[5:]
    return {"id": r.get("id"), "type": rtype, "title": card_title(rtype, r), "date": card_date(rtype, r),
            "place": card_place(rtype, r), "topics": topics, "stacks": stacks, "path": path, "room": room,
            "status": "live", "earlier": []}


# ---------------------------------------------------------------- building
def parse_stacks(values):
    out = {}
    for v in values or []:
        if "=" not in v:
            raise CatalogError(f"--stacks {v}: use name=path")
        name, path = v.split("=", 1)
        out[name.strip()] = path
    return out


def _git(path, *args):
    try:
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def stacks_size(path):
    """(commit, files, bytes) of a stacks repository: the committed tree at HEAD when the path is the top of a git
    checkout (the same on every platform), else the files on disk."""
    top = _git(path, "rev-parse", "--show-toplevel")
    is_top = top is not None and os.path.normcase(os.path.realpath(top.decode().strip())) == \
        os.path.normcase(os.path.realpath(path))
    commit = _git(path, "rev-parse", "HEAD") if is_top else None
    tree = _git(path, "ls-tree", "-r", "-l", "-z", "HEAD") if commit else None
    if tree is not None:
        n = b = 0
        for e in tree.split(b"\0"):
            if not e:
                continue
            meta = e.split(b"\t", 1)[0].split()
            if len(meta) >= 4 and meta[1] == b"blob":
                n += 1
                b += int(meta[3])
        return commit.decode().strip(), n, b
    n = b = 0
    for d, dirs, files in os.walk(path):
        dirs[:] = [x for x in dirs if x != ".git"]
        for f in files:
            n += 1
            b += os.path.getsize(os.path.join(d, f))
    return None, n, b


def load_stacks(shelves, stacks_paths):
    """{stacks name: (path, data dir, recs by type)} for every stacks shelf that holds records."""
    XB = scripts.load("build/build.py")
    unknown = sorted(set(stacks_paths) - {s["name"] for s in shelves.of_kind("stacks")})
    if unknown:
        raise CatalogError(f"--stacks {', '.join(unknown)}: not a stacks shelf in shelves.yaml")
    out = {}
    for s in shelves.of_kind("stacks"):
        name = s["name"]
        if name not in stacks_paths:
            if s.get("status") in ("open", "full"):
                raise CatalogError(f"stacks {name} is {s['status']}: give its checkout with --stacks {name}=<path>")
            continue
        data_dir = s.get("data") or "data"
        root = os.path.join(stacks_paths[name], *data_dir.split("/"))
        if not os.path.isdir(root):
            raise CatalogError(f"stacks {name}: no folder {data_dir}/ in the given checkout")
        out[name] = (stacks_paths[name], data_dir, XB.load_records(root))
    return out


def operations(log):
    """The log is append-only: an operation's first line has its arguments; each later step is a new line with
    `ref` = the first line's n and the new state (and any fields it adds). Returns [(n of the first line, merged
    entry)] in log order; the merged entry has the latest state and the date of its latest line."""
    ops, order = {}, []
    for n, e, err in log:
        if err:
            continue
        key = e.get("ref") if e.get("ref") is not None else e.get("n", n)
        if key not in ops:
            ops[key] = dict(e)
            order.append(key)
        else:
            ops[key].update({k: v for k, v in e.items() if k not in ("n", "ref")})
    return [(k, ops[k]) for k in order]


def log_effects(log):
    """From the log's finished operations: {id: [earlier location ...]}, {shelf: [earlier ...]} for shelf-level
    operations, and {id: (status, entry)} for cards that ended (withdrawn, merged, moved out of the library)."""
    by_id = collections.defaultdict(list)
    by_shelf = collections.defaultdict(list)
    ended = {}
    for n, e in operations(log):
        op, date = e.get("op"), e.get("date")
        if op in ("withdraw", "merge-ids") and e.get("state") in ("flipped", "forwarded"):
            # the record has left its stacks and the address shows the notice (or forwards): the card says so from
            # the flip on, so the catalog never loses the ID in between
            for rid in e.get("ids") or []:
                ended[rid] = ("withdrawn" if op == "withdraw" else "merged", e)
            continue
        if e.get("state") != "done":
            continue
        src = e.get("from")
        if op in ("move", "checkout") and e.get("ids"):
            if e.get("to") is None and op == "move":
                for rid in e["ids"]:
                    ended[rid] = ("moved", e)
            elif src:
                for rid in e["ids"]:
                    by_id[rid].append({"shelf": src, "until": date, "log": e.get("n", n)})
        elif op == "withdraw":
            for rid in e.get("ids") or []:
                ended[rid] = ("withdrawn", e)
        elif op == "merge-ids":
            for rid in e.get("ids") or []:
                ended[rid] = ("merged", e)
        elif op in ("split", "merge") and src:
            for into in e.get("into") or ([e["to"]] if e.get("to") else []):
                for one in (src if isinstance(src, list) else [src]):
                    if one != into:
                        by_shelf[into].append({"shelf": one, "until": date, "log": e.get("n", n)})
    return by_id, by_shelf, ended


def in_transit(log, shelves):
    """{id: stacks shelf that holds the record's one home} for records of an open move between stacks shelves: both
    copies exist from `copied` to `done`; the source counts until the flip, the target from it."""
    stacks_names = {s["name"] for s in shelves.of_kind("stacks")}
    out = {}
    for _n, e in operations(log):
        if e.get("op") not in ("move", "split", "merge") or e.get("state") in ("done", "undone", None):
            continue
        src, dst = e.get("from"), e.get("to")
        if not isinstance(src, str) or not isinstance(dst, str) or src not in stacks_names or dst not in stacks_names:
            continue
        flipped = e.get("state") in ("flipped", "forwarded")      # (while undoing, the source counts again)
        for rid in e.get("ids") or []:
            out[rid] = dst if flipped else src
    return out


def build_cards(shelves, stacks_paths, pins, log):
    """All cards, sorted by ID (live cards from the records, ended cards from the log)."""
    if shelves.problems:
        raise CatalogError("; ".join(f"{w}: {m}" for _c, w, m in shelves.problems))
    PT = scripts.load("split/partition.py")
    stacks = load_stacks(shelves, stacks_paths)
    home = in_transit(log, shelves)
    for name, (p, d, recs) in list(stacks.items()):
        if home:
            recs = {t: [r for r in lst if home.get(r.get("id"), name) == name] for t, lst in recs.items()}
            stacks[name] = (p, d, recs)
    pin_by_id = {p.get("id"): p for p in pins}
    by_id, by_shelf, ended = log_effects(log)
    topic_recs = collections.defaultdict(lambda: collections.defaultdict(list))
    for name, (_p, _d, recs) in stacks.items():
        topic = shelves.by_name[name]["topic"]
        for t, lst in recs.items():
            topic_recs[topic][t].extend(lst)
    place = {}
    for topic, recs in sorted(topic_recs.items()):
        cfg = shelves.scheme(topic, pins)
        if cfg:
            for t in recs:
                recs[t].sort(key=lambda r: r.get("id", ""))
            got = PT.assign(PT.Scheme(cfg), {topic: dict(recs)})
            place.update({rid: v[1] for rid, v in got.items()})
    cards = []
    for name, (_p, data_dir, recs) in stacks.items():
        topic = shelves.by_name[name]["topic"]
        for t, lst in recs.items():
            for r in lst:
                rid = r.get("id")
                extra = [x for x in (pin_by_id.get(rid) or {}).get("topics") or [] if x != topic]
                c = make_card(t, r, name, data_dir, [topic] + sorted(set(extra)), place.get(rid))
                earlier = list(by_id.get(rid) or [])
                for loc in (c["stacks"], c["room"]):
                    earlier += by_shelf.get(loc) or []
                c["earlier"] = sorted(earlier, key=lambda x: (x.get("log") or 0, str(x.get("shelf"))))
                cards.append(c)
    live = {c["id"] for c in cards}
    for rid, (status, e) in sorted(ended.items()):
        if rid in live:
            continue                     # reported by the check: an ended ID is in the stacks again
        info = (e.get("cards") or {}).get(rid) or {}
        cards.append({"id": rid, "type": info.get("type"), "title": info.get("title"), "date": None, "place": None,
                      "topics": info.get("topics") or [], "stacks": None, "path": None, "room": None,
                      "status": status, "earlier": sorted(by_id.get(rid) or [], key=lambda x: x.get("log") or 0),
                      **({"merged_into": e.get("into")} if status == "merged" else {}),
                      **({"moved_to": e.get("url")} if status == "moved" else {})})
    cards.sort(key=lambda c: (str(c["id"]), str(c.get("stacks")), str(c.get("path"))))
    return cards, stacks


def summary(shelves, cards, stacks, room_bytes=None):
    PT = scripts.load("split/partition.py")
    by_status = collections.Counter(c["status"] for c in cards)
    by_type = collections.Counter(c["type"] for c in cards if c["status"] == "live")
    sizes = {}
    for s in shelves.list:
        name, kind = s.get("name"), s.get("kind")
        if kind == "stacks":
            ent = {"kind": kind, "records": sum(1 for c in cards if c["stacks"] == name and c["status"] == "live")}
            if name in stacks:
                commit, files, b = stacks_size(stacks[name][0])
                ent.update({"commit": commit, "files": files, "mb": round(b / 1e6, 1)})
            sizes[name] = ent
        elif kind == "room":
            mine = [c for c in cards if c["room"] == name and c["status"] == "live"]
            b = sum((room_bytes or {}).get(c["id"]) or PT.TYPE_AVG.get(c["type"], 20000) for c in mine)
            sizes[name] = {"kind": kind, "records": len(mine), "mb": round(b / 1e6, 1),
                           "estimated": not room_bytes}
        elif kind == "generated":
            live = sum(1 for c in cards if c["status"] == "live")
            per = s.get("bytes_per_record") or GENERATED_BYTES.get(name, 1000)
            sizes[name] = {"kind": kind, "records": live, "mb": round(live * per / 1e6, 1), "estimated": True}
    return {"format": FORMAT, "toolkit": __version__, "cards": len(cards), "by_status": dict(sorted(by_status.items())),
            "by_type": dict(sorted(by_type.items())), "card_shards": shelves.card_shards,
            "address_shards": shelves.address_shards, "shelves": sizes}


def address_files(shelves, cards):
    """where/parts.json and where/<shard>.json, in the format the trial's front door published at /api/v1/ and
    site/search.js and both MCP servers read (site/split.py Split.index_files). Part codes are positions in the
    shelf list's rooms, retired ones included, so a code never changes meaning."""
    rooms = shelves.of_kind("room")
    code = {s["name"]: i for i, s in enumerate(rooms)}
    parts = [{"name": s["name"], "topic": s.get("topic"), "base": s.get("base") or f"/{s['name']}/",
              "status": s.get("status")} for s in rooms]
    n = shelves.address_shards
    out = {}
    for c in cards:
        if c["status"] == "live" and c["room"] in code:
            out.setdefault(shard_name(safe_id(c["id"]), n), {})[safe_id(c["id"])] = code[c["room"]]
    head = {"index_version": 1, "parts": parts, "shards": n, "hash": "fnv1a32 of the record file id, mod shards",
            "where": "/api/v1/where/{shard}.json", "record": "{base}api/v1/records/{file_id}.json",
            "page": "{base}{section}/{slug}/"}
    gen = {s["name"]: s.get("serves") for s in shelves.of_kind("generated") if s.get("status") in ("open", "full")}
    if gen:
        # a library: these paths are served at the root by generated repositories (site/split.py reads this)
        head.update({"generated": dict(sorted(gen.items())), "record": "/api/v1/records/{file_id}.json"})
    files = {"where/parts.json": json.dumps(head, indent=1) + "\n"}
    for s in range(n):
        name = shard_name_n(s, n)
        files[f"where/{name}.json"] = json.dumps(out.get(name, {}), separators=(",", ":"), sort_keys=True)
    return files


def shard_name_n(i, shards):
    width = max(2, len(f"{shards - 1:x}"))
    return f"{i:0{width}x}"


def card_files(shelves, cards):
    n = shelves.card_shards
    groups = collections.defaultdict(list)
    for c in cards:
        groups[shard_name(safe_id(c["id"]), n)].append(c)
    files = {}
    for s in range(n):
        name = shard_name_n(s, n)
        lst = sorted(groups.get(name, []), key=lambda c: (str(c["id"]), str(c.get("stacks")), str(c.get("path"))))
        files[f"cards/{name}.jsonl"] = "".join(dump_line(c) + "\n" for c in lst)
    return files


def generated_files(shelves, cards, summ):
    files = card_files(shelves, cards)
    files.update(address_files(shelves, cards))
    files["catalog.json"] = json.dumps(summ, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    return files


def write_generated(out, files):
    """Write the generated files and remove generated files that are no longer produced."""
    for sub in ("cards", "where"):
        d = os.path.join(out, sub)
        if os.path.isdir(d):
            keep = {os.path.basename(k) for k in files if k.startswith(sub + "/")}
            for f in os.listdir(d):
                if f not in keep:
                    os.remove(os.path.join(d, f))
    for rel, text in files.items():
        write_text(os.path.join(out, *rel.split("/")), text)


# ---------------------------------------------------------------- reading and checking
def read_cards(catalog):
    """[(card, file, line)], problems"""
    out, problems = [], []
    d = os.path.join(catalog, "cards")
    if not os.path.isdir(d):
        return out, [("bad-card", "cards/", "no cards folder")]
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".jsonl"):
            problems.append(("bad-card", f"cards/{fn}", "not a card shard (cards/<shard>.jsonl)"))
            continue
        with open(os.path.join(d, fn), encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                try:
                    c = json.loads(line)
                    assert isinstance(c, dict)
                except (ValueError, AssertionError):
                    problems.append(("bad-card", f"cards/{fn}:{n}", "not a JSON object"))
                    continue
                out.append((c, f"cards/{fn}", n))
    return out, problems


def check(catalog, stacks_paths=None, room_bytes=None):
    """[(level, code, where, message)]: level 'problem' or 'warning'."""
    res = []

    def problem(code, where, msg):
        res.append(("problem", code, where, msg))

    def warn(code, where, msg):
        res.append(("warning", code, where, msg))

    sp = os.path.join(catalog, "shelves.yaml")
    if not os.path.isfile(sp):
        problem("bad-shelf", "shelves.yaml", "missing")
        return res
    shelves = Shelves(sp)
    for code, where, msg in shelves.problems:
        problem(code, where, msg)
    pins = load_pins(os.path.join(catalog, "pins.yaml"))
    log = load_log(os.path.join(catalog, "log.jsonl"))
    read, probs = read_cards(catalog)
    for code, where, msg in probs:
        problem(code, where, msg)
    cards = [c for c, _f, _n in read]

    # each card: fields, shard, order
    rooms = {s["name"] for s in shelves.of_kind("room")}
    stacks_names = {s["name"] for s in shelves.of_kind("stacks")}
    last = {}
    for c, f, n in read:
        where = f"{f}:{n}"
        if tuple(c.keys())[:len(CARD_KEYS)] != CARD_KEYS:
            problem("bad-card", where, f"keys must be {', '.join(CARD_KEYS)} in that order")
        if c.get("status") not in CARD_STATUS:
            problem("bad-card", where, f"{c.get('id')}: status must be one of {', '.join(CARD_STATUS)}")
        if c.get("status") == "live" and c.get("stacks") not in stacks_names:
            problem("unknown-shelf", where, f"{c.get('id')}: stacks {c.get('stacks')!r} is not a stacks shelf")
        if c.get("room") is not None and c.get("room") not in rooms:
            problem("unknown-shelf", where, f"{c.get('id')}: room {c.get('room')!r} is not a room shelf")
        if not isinstance(c.get("id"), str):
            continue
        want = f"cards/{shard_name(safe_id(c['id']), shelves.card_shards)}.jsonl"
        if want != f:
            problem("bad-shard", where, f"{c['id']}: belongs in {want}")
        if f in last and last[f] > c["id"]:
            problem("bad-shard", where, f"{c['id']}: cards are not sorted by ID")
        last[f] = c["id"]

    # one ID, one card; and one address (file IDs must not collide)
    ids = collections.defaultdict(list)
    sids = collections.defaultdict(set)
    for c, f, n in read:
        if isinstance(c.get("id"), str):
            ids[c["id"]].append(f"{c.get('stacks')}:{c.get('path')}" if c.get("path") else c.get("status"))
            sids[safe_id(c["id"])].add(c["id"])
    for rid, where in sorted(ids.items()):
        if len(where) > 1:
            problem("duplicate-id", rid, f"in {len(where)} places: {', '.join(map(str, where))}")
    for sid, group in sorted(sids.items()):
        if len(group) > 1:
            problem("duplicate-id", sid, f"IDs {', '.join(sorted(group))} share one permanent address")
    known = set(ids)
    live = {c["id"]: c for c in cards if c.get("status") == "live" and isinstance(c.get("id"), str)}

    # pins
    for i, p in enumerate(pins):
        where = f"pins.yaml pins/{i}"
        if p.get("id") not in known:
            problem("unknown-in-pin", where, f"no card for {p.get('id')!r}")
        if "room" in p and p.get("room") not in rooms:
            problem("unknown-in-pin", where, f"room {p.get('room')!r} is not a room shelf")
        elif p.get("id") in live and "room" in p:
            c = live[p["id"]]
            topic_ok = shelves.by_name.get(p["room"], {}).get("topic") in (c.get("topics") or [])
            if not topic_ok:
                problem("unknown-in-pin", where, f"room {p['room']} is not a room of {p['id']}'s topics")
            elif c.get("room") != p["room"]:
                problem("pin-not-applied", where, f"{p['id']} is in {c.get('room')}, pinned to {p['room']}")
        if not str(p.get("reason") or "").strip():
            problem("bad-pin", where, "say why the record is pinned (reason)")

    # log
    shelf_names = set(shelves.by_name)
    prev = 0
    starts = {}
    for n, e, err in log:
        where = f"log.jsonl:{n}"
        if err:
            problem("bad-log", where, err)
            continue
        if not isinstance(e.get("n"), int) or e["n"] <= prev:
            problem("bad-log", where, "n must be a whole number, increasing")
        else:
            prev = e["n"]
        if e.get("ref") is None:
            starts[e.get("n")] = e.get("op")
        elif e["ref"] not in starts:
            problem("unknown-in-log", where, f"ref {e['ref']!r} is not the first line of an earlier operation")
        elif e.get("op") not in (None, starts[e["ref"]]):
            problem("bad-log", where, f"op {e.get('op')!r} differs from its operation's ({starts[e['ref']]})")
            continue
        if e.get("ref") is not None and e.get("op") is None:
            e = dict(e, op=starts.get(e["ref"]))
        if e.get("op") not in LOG_OPS:
            problem("bad-log", where, f"op {e.get('op')!r} is not one of {', '.join(LOG_OPS)}")
        if e.get("state") not in LOG_STATES:
            problem("bad-log", where, f"state {e.get('state')!r} is not one of {', '.join(LOG_STATES)}")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(e.get("date") or "")):
            problem("bad-log", where, "date must be YYYY-MM-DD")
        for rid in e.get("ids") or []:
            if rid not in known:
                problem("unknown-in-log", where, f"no card for {rid!r}")
        if e.get("op") == "merge-ids" and e.get("ref") is None and e.get("into") not in known:
            problem("unknown-in-log", where, f"merged into {e.get('into')!r}, which has no card")
        named = [e.get(k) for k in ("shelf", "from", "to") if isinstance(e.get(k), str)]
        if e.get("op") != "merge-ids":
            named += [x for x in (e.get("into") or []) if isinstance(x, str)] if isinstance(e.get("into"), list) else []
        if e.get("op") != "add-shelf":
            for s in named:
                if s not in shelf_names:
                    problem("unknown-in-log", where, f"shelf {s!r} is not in shelves.yaml")

    # an ended ID back in use
    _b, _s, ended = log_effects(log)
    for rid in sorted(set(ended) & set(live)):
        problem("duplicate-id", rid, f"was {ended[rid][0]} (log) and is a live record again: an ID is used once")

    # generated files agree with the cards
    gen_where = address_files(shelves, cards)
    for rel, text in gen_where.items():
        fp = os.path.join(catalog, *rel.split("/"))
        if not os.path.isfile(fp) or _read(fp) != text:
            problem("stale-address-index", rel, "does not match the cards (rebuild with library catalog build)")
    wd = os.path.join(catalog, "where")
    if os.path.isdir(wd):
        for fn in sorted(os.listdir(wd)):
            if f"where/{fn}" not in gen_where:
                problem("stale-address-index", f"where/{fn}", "not produced by the cards")
    summ_path = os.path.join(catalog, "catalog.json")
    summ = json.loads(_read(summ_path)) if os.path.isfile(summ_path) else None
    if not summ:
        problem("stale-summary", "catalog.json", "missing")
        summ = {"shelves": {}}
    elif summ.get("cards") != len(cards):
        problem("stale-summary", "catalog.json", f"says {summ.get('cards')} cards, the shards hold {len(cards)}")

    # with the stacks: the cards are exactly what the records give
    if stacks_paths:
        try:
            want, stacks = build_cards(shelves, stacks_paths, pins, log)
        except CatalogError as ex:
            problem("bad-stacks", "--stacks", str(ex))
            want, stacks = None, {}
        if want is not None:
            have = {}
            for c in cards:
                have.setdefault(c.get("id"), c)
            want_by = collections.defaultdict(list)
            for c in want:
                want_by[c["id"]].append(c)
            for rid, lst in sorted(want_by.items()):
                if len(lst) > 1 and len(ids.get(rid) or []) <= 1:
                    problem("duplicate-id", rid, "in " + ", ".join(f"{c['stacks']}:{c['path']}" for c in lst))
            for rid, c in sorted(have.items(), key=lambda x: str(x[0])):
                if c.get("status") == "live" and rid not in want_by:
                    problem("card-without-record", str(rid), f"card says {c.get('stacks')}:{c.get('path')}, "
                                                             "no such record in the stacks")
            for rid, lst in sorted(want_by.items()):
                if rid not in have:
                    problem("record-without-card", rid, f"{lst[0]['stacks']}:{lst[0]['path']} has no card")
                elif have[rid] != lst[0] and len(lst) == 1:
                    diff = [k for k in set(have[rid]) | set(lst[0]) if have[rid].get(k) != lst[0].get(k)]
                    problem("stale-card", rid, f"differs from its record in {', '.join(sorted(diff))}")
            summ = summary(shelves, want, stacks, room_bytes)

    # reservations and the wants list (files in the catalog, written by library reserve / library wants)
    from xenograph_library.librarian import desk
    for r in desk.check_reservations(catalog, set(ids)) + desk.check_wants(catalog, set(ids)):
        res.append(r)

    # limits (from the summary: the stacks' files and bytes, the rooms' estimated size)
    for name, ent in sorted((summ.get("shelves") or {}).items()):
        s = shelves.by_name.get(name)
        if not s:
            problem("stale-summary", "catalog.json", f"shelf {name} is not in shelves.yaml")
            continue
        lim = s.get("limit") or {}
        for key, unit, have_v in (("files", "files", ent.get("files")), ("mb", "MB", ent.get("mb")),
                                  ("records", "records", ent.get("records"))):
            if lim.get(key) is not None and have_v is not None and have_v > lim[key]:
                problem("shelf-over-limit", name, f"{have_v:,} {unit}, limit {lim[key]:,}")
            elif lim.get("alarm_" + key) is not None and have_v is not None and have_v > lim["alarm_" + key]:
                warn("shelf-alarm", name, f"{have_v:,} {unit}, alarm at {lim['alarm_' + key]:,}"
                     + (" (estimated)" if ent.get("estimated") else ""))
    return res
