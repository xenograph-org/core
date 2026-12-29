"""Reservations and the wants list, both files in the catalog.

Reservations (reservations/<key>.json): before a case is written up, whoever writes it reserves it (a date and a
place, or an ID), so two people or jobs do not write the same case. One file per case: two reservations of one case
are two commits adding the same file with different contents, so the second push is refused as not fast-forward, and
after a pull its rebase stops on an add/add conflict: the reservation was taken first by someone else. A reservation
expires by itself (`expires`); `library catalog check` reports expired and double ones.

The holder is a neutral label (a branch or a work item), never a person's name.

Wants (wants/<id>.json): what the archive still needs (missing pages, sources to find, cases not written up).
"""
import datetime
import json
import os
import re

from xenograph_library.catalog import core
from xenograph_library.librarian import common

WANT_KINDS = ("pages", "source", "case", "check", "other")
RES_DAYS = 14


def slug(s, n=80):
    s = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
    if len(s) > n:
        s = s[:n].rstrip("-") + "-" + f"{core.fnv1a(s):08x}"
    return s


def case_key(rid=None, date=None, place=None):
    if rid:
        return f"id:{rid}"
    if not (date and place):
        raise common.LibraryError("reserve a case by --id, or by --date and --place")
    if not re.match(r"^\d{4}(-\d{2}(-\d{2})?)?$", date):
        raise common.LibraryError("--date: YYYY, YYYY-MM or YYYY-MM-DD")
    return f"case:{date}:{slug(place, 60)}"


def res_file(catalog, key):
    return os.path.join(catalog, "reservations", slug(key.replace(":", "-"), 100) + ".json")


def read_reservations(catalog):
    d = os.path.join(catalog, "reservations")
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".json"):
            try:
                out.append((fn, common.load_json(os.path.join(d, fn))))
            except ValueError:
                out.append((fn, None))
    return out


def reserve(lib, key, holder, days, note, apply):
    if not holder or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,80}$", holder):
        raise common.LibraryError("--holder: a neutral label (a branch or work item: letters, digits, . _ / : -)")
    if key.startswith("id:"):
        c = lib.cards().get(key[3:])
        if c:
            raise common.LibraryError(f"{key[3:]} has a card already ({c.get('status')}): an ID is used once")
    fp = res_file(lib.catalog, key)
    today = common.today()
    cur = common.load_json(fp)
    if cur and cur.get("expires", "") >= today and cur.get("holder") != holder:
        raise common.LibraryError(f"{key} is reserved by {cur.get('holder')} until {cur.get('expires')}")
    exp = (datetime.date.fromisoformat(today) + datetime.timedelta(days=days or RES_DAYS)).isoformat()
    doc = {"key": key, "holder": holder, "since": (cur or {}).get("since") if cur and cur.get("holder") == holder
           else today, "expires": exp}
    if note:
        doc["note"] = note
    if not apply:
        print(f"dry run: would write {os.path.relpath(fp, lib.catalog)}: {json.dumps(doc)}")
        return 0
    common.dump_json(fp, doc)
    lib.commit_catalog(f"library: reserve {key} for {holder}")
    print(f"reserved {key} for {holder} until {exp}. Push the catalog now. If the push is refused, pull with "
          "--rebase: a conflict on this file means the case was reserved first by someone else (abort the "
          f"rebase and drop your commit); no conflict means it is yours.")
    return 0


def release(lib, key, holder, apply, force=False):
    fp = res_file(lib.catalog, key)
    cur = common.load_json(fp)
    if not cur:
        raise common.LibraryError(f"{key} is not reserved")
    if cur.get("holder") != holder and not force:
        raise common.LibraryError(f"{key} is reserved by {cur.get('holder')}, not {holder} (--force releases it)")
    if not apply:
        print(f"dry run: would delete {os.path.relpath(fp, lib.catalog)}")
        return 0
    os.remove(fp)
    lib.commit_catalog(f"library: release {key}")
    print(f"released {key}")
    return 0


def check_reservations(catalog, cards, today=None):
    """[(level, code, where, message)] for `library catalog check`."""
    today = today or common.today()
    res = []
    keys = {}
    for fn, doc in read_reservations(catalog):
        where = f"reservations/{fn}"
        if not isinstance(doc, dict) or not doc.get("key") or not doc.get("holder") or not doc.get("expires"):
            res.append(("problem", "bad-reservation", where, "needs key, holder, expires"))
            continue
        if os.path.basename(res_file(catalog, doc["key"])) != fn:
            res.append(("problem", "bad-reservation", where, f"file name does not match its key {doc['key']}"))
        norm = doc["key"].lower()
        if norm.startswith("case:"):
            parts = norm.split(":", 2)
            norm = f"case:{parts[1]}:{slug(parts[2] if len(parts) > 2 else '', 60)}"
        keys.setdefault(norm, []).append(where)
        if doc["expires"] < today:
            res.append(("warning", "stale-reservation", where,
                        f"{doc['key']} ({doc['holder']}) expired on {doc['expires']}: release it or renew it"))
        if doc["key"].startswith("id:") and doc["key"][3:] in cards:
            res.append(("warning", "stale-reservation", where,
                        f"{doc['key'][3:]} has a card now: the reservation can be released"))
    for norm, wheres in sorted(keys.items()):
        if len(wheres) > 1:
            res.append(("problem", "double-reservation", norm, "reserved twice: " + ", ".join(wheres)))
    return res


# ---------------------------------------------------------------- wants
def wants_dir(catalog):
    return os.path.join(catalog, "wants")


def read_wants(catalog):
    d = wants_dir(catalog)
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".json"):
            out.append(common.load_json(os.path.join(d, fn)))
    return out


def want_add(lib, kind, title, about, note, apply):
    if kind not in WANT_KINDS:
        raise common.LibraryError(f"--kind: one of {', '.join(WANT_KINDS)}")
    if not (title or "").strip():
        raise common.LibraryError("--title: what is wanted")
    cards = lib.cards()
    for rid in about:
        if rid not in cards:
            raise common.LibraryError(f"--about {rid}: no card")
    base = "want-" + slug(title, 50)
    wid, i = base, 2
    while os.path.exists(os.path.join(wants_dir(lib.catalog), wid + ".json")):
        wid, i = f"{base}-{i}", i + 1
    doc = {"id": wid, "kind": kind, "title": " ".join(title.split()), "about": list(about), "status": "open",
           "opened": common.today()}
    if note:
        doc["note"] = note
    if not apply:
        print(f"dry run: would write wants/{wid}.json: {json.dumps(doc, ensure_ascii=False)}")
        return 0
    common.dump_json(os.path.join(wants_dir(lib.catalog), wid + ".json"), doc)
    lib.commit_catalog(f"library: want {wid}")
    print(f"added {wid}")
    return 0


def want_close(lib, wid, note, apply):
    fp = os.path.join(wants_dir(lib.catalog), wid + ".json")
    doc = common.load_json(fp)
    if not doc:
        raise common.LibraryError(f"no want {wid}")
    if doc.get("status") == "closed":
        raise common.LibraryError(f"{wid} is closed already")
    doc.update({"status": "closed", "closed": common.today()})
    if note:
        doc["closed_note"] = note
    if not apply:
        print(f"dry run: would close {wid}")
        return 0
    common.dump_json(fp, doc)
    lib.commit_catalog(f"library: want {wid} closed")
    print(f"closed {wid}")
    return 0


def want_list(lib, kind=None, status="open", as_json=False):
    rows = [w for w in read_wants(lib.catalog) if (status == "all" or w.get("status") == status)
            and (not kind or w.get("kind") == kind)]
    if as_json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        return 0
    for w in rows:
        about = f" [{', '.join(w.get('about') or [])}]" if w.get("about") else ""
        print(f"{w['id']}  {w['kind']:<6} {w['status']:<6} {w['title']}{about}")
    print(f"{len(rows)} wants ({status})")
    return 0


def check_wants(catalog, cards):
    res = []
    for w in read_wants(catalog):
        where = f"wants/{(w or {}).get('id')}.json"
        if not isinstance(w, dict) or w.get("kind") not in WANT_KINDS or w.get("status") not in ("open", "closed"):
            res.append(("problem", "bad-want", where, f"kind one of {', '.join(WANT_KINDS)}, status open or closed"))
            continue
        for rid in w.get("about") or []:
            if rid not in cards:
                res.append(("warning", "want-unknown-id", where, f"{rid} has no card"))
    return res
