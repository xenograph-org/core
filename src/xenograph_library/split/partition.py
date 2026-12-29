#!/usr/bin/env python3
"""Give every record a topic and a website part, write the index (record -> part) and report part sizes.

Trial code for docs/PLAN_split_repositories.md: nothing here changes today's single-site build.

The rule (one rule, applied in this order; the first that places a record wins):
  1. Hubs (collections, claims, topics, sources) live in the topic's shared part.
  2. An event lives in the part whose date range holds its start date (no date: shared part).
  3. Any other record follows the records it belongs to: an event's members go with the event, an analysis with
     what it is about, a picture with its events, anything else with the records that cite it.
  4. A record pulled into two parts, or not placed by 3, goes by its own date (its date field, else the year folder it
     is filed under); with no date at all it goes to the topic's shared part.
Parts are contiguous date ranges named in a scheme file (tools/split/parts.yaml); a part is split by cutting its
range in two, which moves no permanent address (/records/<id>/, /events/<slug>/ ... resolve through the index).

  python tools/split/partition.py assign  --scheme tools/split/parts.yaml --out build/split/index.json
  python tools/split/partition.py measure --site build/site --out build/split/sizes.json   # per-record bytes
  python tools/split/partition.py report  --scheme tools/split/parts.yaml --sizes build/split/sizes.json
"""
import argparse
import collections
import importlib.util
import json
import os
import re
import sys

import yaml

# CORE: the toolkit (schema/, validate/, build/, site/). REPO: the data repository this run works on
# (XENO_DATA_REPO, which `library --repo` sets; else the current folder).
CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.abspath(os.environ.get("XENO_DATA_REPO") or os.getcwd())
HUB_TYPES = ("collection", "claim", "topic", "source")
PAGE_TYPES = {"collection": "collections", "claim": "claims", "topic": "topics"}
SHARDS = 256


def _load_build():
    spec = importlib.util.spec_from_file_location("xenograph_build", os.path.join(CORE, "build", "build.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def safe_id(rid):
    """Same rule as site/build_site.py and the API file names."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", str(rid))


def fnv1a(s):
    """32-bit FNV-1a of the UTF-8 bytes; the 404 page computes the same in JavaScript to pick an index shard."""
    h = 0x811C9DC5
    for b in s.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def shard_of(key):
    return f"{fnv1a(key) % SHARDS:02x}"


def page_key(rtype, rid, record=None):
    """The part-relative page path of a record, without slashes: records/<sid>, events/<slug>, collections/<slug> ..."""
    if rtype == "event":
        sec = "proceedings" if (record or {}).get("event_kind") == "proceeding" else "events"
        return f"{sec}/{rid[4:] if rid.startswith('evt-') else rid}"
    if rtype in PAGE_TYPES:
        return f"{PAGE_TYPES[rtype]}/{rid[4:] if rid[:4] in ('col-', 'clm-', 'top-') else rid}"
    return f"records/{safe_id(rid)}"


# ---------------------------------------------------------------- dates
def _date_str(v):
    if isinstance(v, dict):
        if v.get("status") == "conflicting":
            for c in v.get("candidates") or []:
                s = _date_str(c)
                if s:
                    return s
        v = v.get("value") or v.get("start")
    if v is None:
        return None
    s = str(v)
    m = re.match(r"^(\d{4})(?:-(\d{2}))?", s)
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2) or '00'}"


def own_date(rtype, r):
    """YYYY-MM (month 00 when unknown) from the record's own date, else from its year folder; None when undated."""
    if rtype == "event":
        s = _date_str((r.get("period") or {}).get("start"))
    elif rtype == "report":
        s = _date_str((r.get("observed") or {}).get("start")) or _date_str(r.get("reported_at"))
    elif rtype == "context":
        s = _date_str((r.get("time_window") or {}).get("start"))
    elif rtype == "link":
        s = _date_str(r.get("created"))
    else:
        s = _date_str(r.get("date"))
    if s:
        return s
    m = re.search(r"/(\d{4})/[^/]+$", r.get("_path") or "")
    return f"{m.group(1)}-00" if m else None


# ---------------------------------------------------------------- scheme
class Scheme:
    """parts.yaml: topics, each with a shared part and date-range parts (inclusive, by YYYY or YYYY-MM prefix)."""

    def __init__(self, path_or_dict):
        cfg = path_or_dict if isinstance(path_or_dict, dict) else yaml.safe_load(open(path_or_dict, encoding="utf-8"))
        self.cfg = cfg
        self.limit_mb = cfg.get("limit_mb", 700)
        self.multi = cfg.get("multi", "own_date")     # own_date | shared: where a record pulled two ways goes
        self.topics = {}
        for name, t in cfg["topics"].items():
            parts = []
            for p in t.get("parts") or []:
                lo = str(p.get("from") or "0000")
                hi = str(p.get("to") or "9999")
                parts.append((p["name"], lo if len(lo) > 4 else lo + "-00", hi if len(hi) > 4 else hi + "-99"))
            self.topics[name] = {"shared": t["shared"], "parts": parts, "data": t.get("data"),
                                 "base": t.get("base")}

    def part_names(self):
        out = []
        for name, t in self.topics.items():
            out += [p[0] for p in t["parts"]]
            out.append(t["shared"])
        return list(dict.fromkeys(out))

    def topic_of_part(self, part):
        for name, t in self.topics.items():
            if part == t["shared"] or part in [p[0] for p in t["parts"]]:
                return name
        return None

    def part_for_date(self, topic, d):
        t = self.topics[topic]
        if d:
            for name, lo, hi in t["parts"]:
                if lo <= d <= hi:
                    return name
        return t["shared"]


# ---------------------------------------------------------------- assignment
def load_topic_records(scheme, data_overrides=None):
    """{topic: recs-by-type} for every topic in the scheme with a data folder."""
    XB = _load_build()
    out = {}
    for topic, t in scheme.topics.items():
        root = (data_overrides or {}).get(topic) or t.get("data")
        if not root:
            continue
        root = root if os.path.isabs(root) else os.path.join(REPO, root)
        if os.path.isdir(root):
            out[topic] = XB.load_records(root)
    return out


def citations_of(recs):
    XB = _load_build()
    return XB.build_tables(recs)["citations"]


def assign(scheme, topic_recs, citations=None):
    """{record id: (topic, part, rtype, why)}; `why` names the step of the rule that placed it."""
    place = {}
    for topic, recs in topic_recs.items():
        shared = scheme.topics[topic]["shared"]
        by_id = {r["id"]: (t, r) for t, lst in recs.items() for r in lst}
        cites = citations if citations is not None and len(topic_recs) == 1 else citations_of(recs)
        cited_by = collections.defaultdict(set)
        for c in cites:
            if c.get("via") == "cites":
                cited_by[c["to_id"]].add(c["from_id"])
        held_by = collections.defaultdict(set)
        for ev in recs.get("event") or []:
            for lst in (ev.get("members") or {}).values():
                for m in lst or []:
                    held_by[m].add(ev["id"])

        def put(rid, part, why, d=None):
            place[rid] = (topic, part, by_id[rid][0], why)
            place_dates[rid] = d

        def by_own(rid, why):
            t, r = by_id[rid]
            d = own_date(t, r)
            put(rid, scheme.part_for_date(topic, d), why if d else "undated", d)

        def follow(rid, sources, why):
            placed = [s for s in sources if s in place and place[s][1] != shared]
            parts = {place[s][1] for s in placed}
            if len(parts) == 1:
                put(rid, parts.pop(), why, min((place_dates.get(s) or "9999") for s in placed))
                return True
            if len(parts) > 1:
                if scheme.multi == "shared":
                    put(rid, shared, "pulled_two_ways")
                else:
                    by_own(rid, "pulled_two_ways")
                return True
            return False

        for rid, (t, r) in by_id.items():                      # 1 and 2
            if t in HUB_TYPES:
                put(rid, shared, "hub")
            elif t == "event":
                by_own(rid, "event_date")
        rest = [rid for rid in by_id if rid not in place]
        for rid in rest:                                       # 3: event members and pictures
            t, r = by_id[rid]
            src = held_by.get(rid) or (set(r.get("events") or []) if t == "picture" else set())
            if src:
                follow(rid, src, "follows_event")
        # analyses follow what they are about (reports first need a home: not held -> own date)
        for rid in [x for x in by_id if x not in place and by_id[x][0] == "report"]:
            by_own(rid, "own_date")
        for _ in range(3):                                     # analyses about analyses: a few passes
            for rid in [x for x in by_id if x not in place and by_id[x][0] == "analysis"]:
                about = [a for a in by_id[rid][1].get("about") or [] if a in place]
                if about and len(about) == len(by_id[rid][1].get("about") or []):
                    follow(rid, about, "follows_about")
        for rid in [x for x in by_id if x not in place and by_id[x][0] == "analysis"]:
            about = by_id[rid][1].get("about") or []
            if not follow(rid, about, "follows_about"):
                by_own(rid, "own_date")
        for rid in [x for x in by_id if x not in place]:     # documents, people ... follow who cites them
            if not follow(rid, cited_by.get(rid) or (), "follows_citers"):
                by_own(rid, "own_date")
    for rid, part in (scheme.cfg.get("moves") or {}).items():   # hand-placed exceptions, kept in the scheme file
        if rid in place:
            place[rid] = (place[rid][0], part, place[rid][2], "moved")
    return place


def build_index(scheme, place, topic_recs, part_base=None):
    """The index readers and tools use: parts (topic, base path) and every record's part, keyed by file id."""
    names = scheme.part_names()
    code = {p: i for i, p in enumerate(names)}
    parts = [{"name": p, "topic": scheme.topic_of_part(p),
              "base": (part_base or {}).get(p, f"/{p}/")} for p in names]
    records = {}
    pages = {}
    for topic, recs in topic_recs.items():
        for t, lst in recs.items():
            for r in lst:
                if r["id"] not in place:
                    continue
                pc = code[place[r["id"]][1]]
                records[safe_id(r["id"])] = pc
                pages[page_key(t, r["id"], r)] = pc
    return {"index_version": 1, "parts": parts, "records": dict(sorted(records.items())),
            "pages": dict(sorted(pages.items()))}


def write_index(index, out_dir):
    """index.json (everything) plus pages/<shard>.json: page key -> part code, for the 404 page's lookup."""
    os.makedirs(os.path.join(out_dir, "pages"), exist_ok=True)
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, separators=(",", ":"))
    shards = collections.defaultdict(dict)
    for k, v in index["pages"].items():
        shards[shard_of(k)][k] = v
    for s in range(SHARDS):
        name = f"{s:02x}"
        with open(os.path.join(out_dir, "pages", name + ".json"), "w", encoding="utf-8") as fh:
            json.dump(shards.get(name, {}), fh, separators=(",", ":"))
    with open(os.path.join(out_dir, "parts.json"), "w", encoding="utf-8") as fh:
        json.dump({"index_version": 1, "shards": SHARDS, "hash": "fnv1a32", "parts": index["parts"]}, fh, indent=1)


# ---------------------------------------------------------------- measuring a real build
def measure(site_dir, recs):
    """Bytes each record owns in a built single site, by kind, plus what nothing owns (the front door)."""
    by_id = {r["id"]: (t, r) for t, lst in recs.items() for r in lst}
    key_to_id = {page_key(t, rid, r): rid for rid, (t, r) in by_id.items()}
    sid_to_id = {safe_id(rid): rid for rid in by_id}
    pic_file = {}
    for p in recs.get("picture") or []:
        f = ((p.get("file") or {}).get("path") or "").rsplit("/", 1)[-1]
        if f:
            pic_file[f.rsplit(".", 1)[0]] = p["id"]
    sizes = collections.defaultdict(lambda: collections.Counter())
    front = collections.Counter()
    pagefind = 0
    unowned_dirs = collections.Counter()
    for dirpath, _d, files in os.walk(site_dir):
        rel_dir = os.path.relpath(dirpath, site_dir).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        for fn in files:
            n = os.path.getsize(os.path.join(dirpath, fn))
            rel = f"{rel_dir}/{fn}" if rel_dir else fn
            parts = rel.split("/")
            owner, kind = None, None
            if parts[0] == "pagefind":
                pagefind += n
                continue
            if parts[0] in ("records", "events", "proceedings", "collections", "claims", "topics") and len(parts) >= 3:
                owner, kind = key_to_id.get(f"{parts[0]}/{parts[1]}"), "html"
            elif parts[:3] == ["api", "v1", "records"] and len(parts) == 4:
                owner, kind = sid_to_id.get(parts[3][:-5]), "api"
            elif parts[0] == "data" and len(parts) == 3 and parts[1] in ("events", "collections", "claims", "topics"):
                pre = {"events": "events", "collections": "collections", "claims": "claims", "topics": "topics"}[parts[1]]
                owner, kind = key_to_id.get(f"{pre}/{parts[2].rsplit('.', 1)[0]}") or \
                    key_to_id.get(f"proceedings/{parts[2].rsplit('.', 1)[0]}"), "data"
            elif parts[:2] == ["assets", "pictures"]:
                stem = parts[-1].rsplit(".", 1)[0]
                owner = pic_file.get(stem) or next((v for k, v in pic_file.items() if stem.startswith(k)), None)
                kind = "pictures"
            if owner:
                sizes[owner][kind] += n
            else:
                front[parts[0] if len(parts) > 1 else "(root files)"] += n
                if parts[0] in ("records", "events", "api", "data", "assets"):
                    unowned_dirs["/".join(parts[:2])] += n
    html_total = sum(c["html"] for c in sizes.values()) or 1
    for rid, c in sizes.items():
        c["pagefind"] = round(pagefind * c["html"] / html_total)
    return {"records": {k: dict(v) for k, v in sizes.items()}, "front": dict(front), "pagefind_total": pagefind,
            "unowned_top": unowned_dirs.most_common(15)}


# ---------------------------------------------------------------- report
TYPE_AVG = {"report": 25000, "document": 22000, "analysis": 16000, "person": 18000, "event": 300000, "picture": 230000,
            "context": 20000, "link": 15000, "collection": 400000, "claim": 120000, "topic": 300000, "source": 20000}


def report(scheme, place, sizes, citations, growth=5):
    recs_sz = (sizes or {}).get("records") or {}
    part_n = collections.Counter()
    part_b = collections.Counter()
    by_type = collections.defaultdict(collections.Counter)
    why = collections.Counter()
    for rid, (topic, part, t, w) in place.items():
        part_n[part] += 1
        by_type[part][t] += 1
        b = sum(recs_sz[rid].values()) if rid in recs_sz else TYPE_AVG.get(t, 20000)
        part_b[part] += b
        why[w] += 1
    cross = collections.Counter()
    total_links = 0
    for c in citations:
        a, b = place.get(c["from_id"]), place.get(c["to_id"])
        if not a or not b:
            continue
        total_links += 1
        if a[1] != b[1]:
            cross[(a[1], b[1])] += 1
    front_b = sum(((sizes or {}).get("front") or {}).values())
    rows = []
    for p in scheme.part_names():
        mb = part_b[p] / 1e6
        rows.append({"part": p, "topic": scheme.topic_of_part(p), "records": part_n[p], "mb_now": round(mb, 1),
                     f"mb_x{growth}": round(mb * growth, 1), "over_limit_now": mb > scheme.limit_mb,
                     f"over_limit_x{growth}": mb * growth > scheme.limit_mb,
                     "types": dict(by_type[p].most_common())})
    return {"parts": rows, "front_mb_now": round(front_b / 1e6, 1),
            "cross_part_links": sum(cross.values()), "links_total": total_links,
            "cross_pairs_top": [(f"{a} -> {b}", n) for (a, b), n in cross.most_common(12)],
            "placed_by": dict(why.most_common()), "multi": scheme.multi}


def suggest(base_scheme, place, sizes, target_mb, topic="ufo", min_mb=None):
    """Contiguous date ranges, each at most target_mb now (by month when one year alone is too big), packed greedily
    from the earliest date. Returns a scheme dict like parts.yaml. Uses the date each record was placed by."""
    recs_sz = (sizes or {}).get("records") or {}
    shared = base_scheme.topics[topic]["shared"]
    per = collections.Counter()
    for rid, (tp, part, t, w) in place.items():
        if tp != topic or part == shared:
            continue
        d = place_dates.get(rid)
        if d:
            per[d] += sum(recs_sz[rid].values()) if rid in recs_sz else TYPE_AVG.get(t, 20000)
    years = collections.defaultdict(collections.Counter)
    for d, b in per.items():
        years[d[:4]][d] += b
    target = target_mb * 1e6
    units = []                                   # (from, to, bytes): whole years, or months of a too-big year
    for y in sorted(years):
        tot = sum(years[y].values())
        if tot <= target:
            units.append((y, y, tot))
        else:
            for d in sorted(years[y]):
                units.append((d, d, years[y][d]))
    parts, cur = [], None
    for lo, hi, b in units:
        if cur and cur[2] + b <= target:
            cur = (cur[0], hi, cur[2] + b)
        else:
            if cur:
                parts.append(cur)
            cur = (lo, hi, b)
    if cur:
        parts.append(cur)
    out = []
    for i, (lo, hi, b) in enumerate(parts):
        lo_s, hi_s = (None if i == 0 else lo), (None if i == len(parts) - 1 else hi)
        name = f"{topic}-" + (lo[:4] if lo[:4] == hi[:4] else f"{lo[:4]}-{hi[:4]}")
        if lo[:4] == hi[:4] and (len(lo) > 4 or len(hi) > 4):
            name = f"{topic}-{lo.replace('-00', '')}" + ("" if lo == hi else f"-{hi[5:]}")
        p = {"name": name}
        if lo_s:
            p["from"] = lo_s
        if hi_s:
            p["to"] = hi_s
        out.append(p)
    names = collections.Counter(p["name"] for p in out)
    for p in out:                                    # make names unique (a year split by month twice ...)
        if names[p["name"]] > 1:
            p["name"] += "-" + str(p.get("from", "start")).replace("-", "")
    cfg = json.loads(json.dumps(base_scheme.cfg))
    cfg["topics"][topic]["parts"] = out
    return cfg


place_dates = {}   # record id -> the date that decided its part (its event's date when it follows an event)


def print_report(rep, growth=5):
    print(f"{'part':<16}{'records':>9}{'MB now':>9}{'MB x' + str(growth):>9}  over {rep.get('limit', 700)}?")
    for r in rep["parts"]:
        flag = "NOW" if r["over_limit_now"] else ("at x%d" % growth if r[f"over_limit_x{growth}"] else "")
        print(f"{r['part']:<16}{r['records']:>9}{r['mb_now']:>9}{r[f'mb_x{growth}']:>9}  {flag}")
    print(f"front door now: {rep['front_mb_now']} MB")
    print(f"links crossing parts: {rep['cross_part_links']} of {rep['links_total']} "
          f"({100 * rep['cross_part_links'] / max(1, rep['links_total']):.1f}%)")
    print("placed by:", rep["placed_by"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("assign")
    a1.add_argument("--scheme", default=os.path.join(CORE, "split", "parts.yaml"))
    a1.add_argument("--data", action="append", default=[], help="topic=folder (overrides the scheme)")
    a1.add_argument("--out", required=True, help="folder for index.json, parts.json and pages/<shard>.json")
    a2 = sub.add_parser("measure")
    a2.add_argument("--site", required=True)
    a2.add_argument("--data", default=os.path.join(REPO, "data"))
    a2.add_argument("--out", required=True)
    a3 = sub.add_parser("report")
    a3.add_argument("--scheme", action="append", required=True)
    a3.add_argument("--sizes")
    a3.add_argument("--growth", type=int, default=5)
    a3.add_argument("--json")
    a4 = sub.add_parser("suggest", help="pack date ranges up to a size; writes a scheme file")
    a4.add_argument("--scheme", default=os.path.join(CORE, "split", "schemes", "decades.yaml"))
    a4.add_argument("--sizes", required=True)
    a4.add_argument("--target-mb", type=float, required=True)
    a4.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "suggest":
        sc = Scheme(a.scheme)
        tr = load_topic_records(sc)
        place = assign(sc, tr)
        cfg = suggest(sc, place, json.load(open(a.sizes, encoding="utf-8")), a.target_mb)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(f"# Suggested by partition.py suggest: date ranges of at most {a.target_mb:g} MB now each.\n")
            yaml.safe_dump(cfg, fh, sort_keys=False, default_flow_style=None, width=120)
        print("parts:", [p["name"] for p in cfg["topics"]["ufo"]["parts"]])
        return 0
    if a.cmd == "measure":
        XB = _load_build()
        res = measure(a.site, XB.load_records(a.data))
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh)
        print("records measured:", len(res["records"]), "front MB:", round(sum(res["front"].values()) / 1e6, 1),
              "pagefind MB:", round(res["pagefind_total"] / 1e6, 1))
        print("front by folder (MB):", {k: round(v / 1e6, 1) for k, v in sorted(res["front"].items(), key=lambda x: -x[1])[:12]})
        print("unowned under record folders:", res["unowned_top"][:8])
        return 0
    if a.cmd == "assign":
        sc = Scheme(a.scheme)
        over = dict(x.split("=", 1) for x in a.data)
        tr = load_topic_records(sc, over)
        place = assign(sc, tr)
        idx = build_index(sc, place, tr)
        write_index(idx, a.out)
        print(f"placed {len(place)} records in {len(idx['parts'])} parts; index in {a.out}")
        return 0
    sizes = json.load(open(a.sizes, encoding="utf-8")) if a.sizes else None
    out = {}
    tr = cites = None
    for path in a.scheme:
        sc = Scheme(path)
        if tr is None:
            tr = load_topic_records(sc)
            cites = [c for recs in tr.values() for c in citations_of(recs)]
        place = assign(sc, tr, cites if len(tr) == 1 else None)
        rep = report(sc, place, sizes, cites, a.growth)
        rep["limit"] = sc.limit_mb
        print(f"\n=== {path} (pulled two ways -> {sc.multi})")
        print_report(rep, a.growth)
        out[os.path.basename(path)] = rep
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
