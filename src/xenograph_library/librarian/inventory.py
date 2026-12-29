"""inventory: stocktaking. Compares the cards with every shelf: the stacks (catalog check with the stacks), the rooms
(every live card's page is in its room; no room holds a full page of a record it does not own; sizes against the
limits) and the generated repositories (a forwarding page for every record). Writes a report; with --apply also an
`inventory` log line with the counts. Changes nothing else."""
import json
import os
import random

from xenograph_library.catalog import core
from xenograph_library.librarian import checks, common, engine


def dir_mb(d):
    n = 0
    for root, _dirs, files in os.walk(d):
        for f in files:
            n += os.path.getsize(os.path.join(root, f))
    return round(n / 1e6, 1)


def take(lib, rooms=None, sample=200, seed=7):
    """The report: {problems: [...], counts: {...}, sizes: {...}}."""
    shelves = lib.shelves()
    cards = lib.cards()
    problems = []
    counts = {"cards": len(cards), "live": sum(1 for c in cards.values() if c.get("status") == "live")}
    # the catalog itself, and the stacks
    for level, code, where, msg in core.check(lib.catalog, lib.stacks or None):
        if level == "problem":
            problems.append({"shelf": "catalog", "code": code, "where": where, "message": msg})
    # rooms
    sizes = {}
    room_shelves = {s["name"]: s for s in shelves.of_kind("room")}
    rooms = dict(rooms or {})
    if not rooms and lib.sites.where:
        for name in room_shelves:
            d = lib.sites.site_dir(name)
            if d and os.path.isdir(d):
                rooms[name] = d
            elif lib.sites.is_url and room_shelves[name].get("status") == "open":
                rooms[name] = lib.sites.where.rstrip("/") + f"/{name}"
    for name, where in sorted(rooms.items()):
        mine = {rid: c for rid, c in cards.items() if c.get("status") == "live" and c.get("room") == name}
        if where.startswith(("http://", "https://")):
            hubs = [r for r, c in mine.items() if c.get("type") in ("event", "collection", "claim", "topic")]
            rest = sorted(set(mine) - set(hubs))
            pick = hubs + random.Random(seed).sample(rest, min(sample, len(rest)))
            for rid in pick:
                path = f"/{name}" + common.page_path(mine[rid])
                code, _b, _l = common.Sites(lib.sites.where).get(path)
                if code != 200:
                    problems.append({"shelf": name, "code": "missing-page", "where": path,
                                     "message": f"{rid}: answers {code}"})
            counts[f"{name}_checked"] = len(pick)
            continue
        pages = checks.room_pages(where)
        owned = set()
        for rid, c in sorted(mine.items()):
            keys = checks.card_keys(c)
            owned.update(keys)
            if not any(pages.get(k) == "full" for k in keys):
                problems.append({"shelf": name, "code": "missing-page", "where": "/".join(keys[0]) + "/",
                                 "message": f"{rid}: the card puts it here; no page"})
        for k, kind in sorted(pages.items()):
            if kind == "full" and k not in owned:
                problems.append({"shelf": name, "code": "page-without-card", "where": "/".join(k) + "/",
                                 "message": "a full record page this room does not hold by the cards"})
        mb = dir_mb(where)
        sizes[name] = mb
        lim = (room_shelves[name].get("limit") or {})
        if lim.get("mb") and mb > lim["mb"]:
            problems.append({"shelf": name, "code": "shelf-over-limit", "where": name,
                             "message": f"{mb} MB, limit {lim['mb']}"})
        elif lim.get("alarm_mb") and mb > lim["alarm_mb"]:
            problems.append({"shelf": name, "code": "shelf-alarm", "where": name,
                             "message": f"{mb} MB, alarm at {lim['alarm_mb']}"})
        counts[f"{name}_pages"] = sum(1 for v in pages.values() if v == "full")
    # generated repositories
    for s in shelves.of_kind("generated"):
        d = lib.sites.site_dir(s["name"]) if lib.sites.where else None
        if not d or not os.path.isdir(d):
            continue
        mb = dir_mb(d)
        sizes[s["name"]] = mb
        lim = s.get("limit") or {}
        if lim.get("mb") and mb > lim["mb"]:
            problems.append({"shelf": s["name"], "code": "shelf-over-limit", "where": s["name"],
                             "message": f"{mb} MB, limit {lim['mb']}"})
        elif lim.get("alarm_mb") and mb > lim["alarm_mb"]:
            problems.append({"shelf": s["name"], "code": "shelf-alarm", "where": s["name"],
                             "message": f"{mb} MB, alarm at {lim['alarm_mb']}"})
        if s["name"] == "records":
            for rid, c in cards.items():
                path = common.page_path(c)
                if path.startswith("/records/") and (c.get("status") != "live" or c.get("room")):
                    if not os.path.isfile(os.path.join(d, core.safe_id(rid), "index.html")):
                        problems.append({"shelf": "records", "code": "missing-forwarder", "where": path,
                                         "message": f"{rid}: no page at its permanent address"})
    return {"problems": problems, "counts": counts, "sizes_mb": sizes}


def run(lib, rooms, out_json, apply):
    rep = take(lib, rooms)
    real = [p for p in rep["problems"] if p["code"] != "shelf-alarm"]
    for p in rep["problems"]:
        print(f"{'WARNING ' if p['code'] == 'shelf-alarm' else 'PROBLEM '}{p['shelf']}: {p['code']} {p['where']}: "
              f"{p['message']}")
    print(f"inventory: {rep['counts']['cards']} cards, {len(real)} problems; sizes (MB): "
          + ", ".join(f"{k} {v}" for k, v in sorted(rep["sizes_mb"].items())))
    if out_json:
        common.dump_json(out_json, rep)
    by_code = {}
    for p in real:
        by_code[p["code"]] = by_code.get(p["code"], 0) + 1
    engine.one_line(lib, {"op": "inventory", "state": "done", "problems": by_code, "counts": rep["counts"],
                          "sizes_mb": rep["sizes_mb"]}, apply, "log the inventory")
    return 1 if real else 0


assert json
