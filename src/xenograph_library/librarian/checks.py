"""Checks for a library of several sites.

check_room     one built room: the site's one-page checks (heading, canonical address, banned words), every link
               resolved as GitHub Pages serves the whole library (the room in its place), every page the catalog
               gives the room present, no full page of a record the room does not hold.
check_library  every site together (front desk, rooms, generated repositories): every link in every HTML, JSON and
               XML file; every live card's permanent address reaches a full page in its room without JavaScript; no
               front desk folder hidden by a project site of the same name.
"""
import collections
import json
import os
import posixpath
import re
import urllib.parse

from xenograph_library import scripts
from xenograph_library.catalog import core
from xenograph_library.librarian import common

LINK_RX = re.compile(r'(?:href|src)="([^"#]*)(?:#[^"]*)?"|url=([^"\s>]+)')
JSON_RX = re.compile(r'"(/[A-Za-z0-9._~%/-]*)"')
SECTIONS = ("records", "events", "proceedings", "collections", "claims", "topics")


class View:
    """The library as GitHub Pages serves it: the front desk at /, each other site at /<name>/."""

    def __init__(self, sites_dir=None, overrides=None):
        self.mounts = {}
        self.front = None
        if sites_dir and os.path.isdir(sites_dir):
            for name in sorted(os.listdir(sites_dir)):
                d = os.path.join(sites_dir, name)
                if os.path.isdir(d):
                    if name == common.FRONT:
                        self.front = d
                    else:
                        self.mounts[name] = d
        for name, d in (overrides or {}).items():
            if name == common.FRONT:
                self.front = d
            else:
                self.mounts[name] = d

    def site_of(self, path):
        s = path.lstrip("/").split("/", 1)[0]
        return s if s in self.mounts else common.FRONT

    def resolve(self, raw):
        """(status, file or location) like tools/split/serve_pages.py."""
        url = urllib.parse.urlsplit(raw)
        path = posixpath.normpath(urllib.parse.unquote(url.path or "/"))
        if (url.path or "/").endswith("/") and path != "/":
            path += "/"
        seg = path.lstrip("/").split("/", 1)
        if seg[0] in self.mounts:
            root, rest = self.mounts[seg[0]], ("/" + seg[1]) if len(seg) > 1 else ""
            if rest == "":
                return 301, f"/{seg[0]}/"
        else:
            root, rest = self.front, path
        if root is None:
            return 0, None                      # the front desk is not in this view
        fs = os.path.join(root, *[p for p in rest.split("/") if p])
        if os.path.isdir(fs):
            if not rest.endswith("/"):
                return 301, url.path + "/"
            fs = os.path.join(fs, "index.html")
        elif not os.path.isfile(fs) and os.path.isfile(fs + ".html"):
            fs += ".html"
        if os.path.isfile(fs):
            return 200, fs
        return 404, None

    def status(self, path, hops=3):
        for _ in range(hops):
            code, what = self.resolve(path)
            if code != 301:
                return code, what
            path = what
        return 0, None


def _check_site():
    return scripts.load("site/check_site.py")


def _links(text, html_file):
    out = set()
    if html_file:
        for a, b in LINK_RX.findall(text):
            out.add(a or b)
    else:
        out.update(JSON_RX.findall(text))
    return out


def record_of_page(rel):
    """(section, slug) of a record page's path inside a site (records/<id>/index.html), else None."""
    parts = rel.replace(os.sep, "/").split("/")
    if len(parts) == 3 and parts[0] in SECTIONS and parts[2] == "index.html":
        return parts[0], parts[1]
    return None


def room_pages(room_dir):
    """{(section, slug): 'full' | 'forward'} of the record pages a built room holds."""
    out = {}
    for sec in SECTIONS:
        d = os.path.join(room_dir, sec)
        if not os.path.isdir(d):
            continue
        for slug in os.listdir(d):
            f = os.path.join(d, slug, "index.html")
            if os.path.isfile(f):
                with open(f, encoding="utf-8", errors="replace") as fh:
                    head = fh.read(600)
                out[(sec, slug)] = "forward" if 'http-equiv="refresh"' in head else "full"
    return out


def card_key(card):
    p = common.page_path(card).strip("/").split("/")
    return p[0], p[1]


def card_keys(card):
    """Possible (section, slug) of a card's page (an event may be a proceeding)."""
    sec, slug = card_key(card)
    return [(sec, slug), ("proceedings", slug)] if sec == "events" else [(sec, slug)]


def check_room(lib, room_dir, room, catalog, required=(), base_url=None, view_sites=None):
    """[problem] for one built room (empty when it passes)."""
    CS = _check_site()
    base = (base_url or lib.base_url).rstrip("/")
    probs = []
    if view_sites is None:
        view_sites = None if lib.sites.is_url else lib.sites.where
    view = View(view_sites, {room: room_dir})
    cards = lib.cards(catalog)
    parts = common.load_json(os.path.join(catalog, "where", "parts.json"))
    built = set(view.mounts)
    all_rooms = {p["base"].strip("/") for p in parts["parts"]}
    pages = room_pages(room_dir)
    # pages the catalog gives the room, and pages it must not hold
    want = {}
    for c in cards.values():
        if c.get("status") == "live" and c.get("room") == room:
            want[c["id"]] = card_keys(c)
    for rid, keys in sorted(want.items()):
        if not any(pages.get(k) == "full" for k in keys):
            probs.append(f"missing page: {rid} ({'/'.join(keys[0])}/)")
    for rid in required:
        if rid not in want:
            probs.append(f"{rid} is not given to {room} by the catalog")
    owned = {k for keys in want.values() for k in keys}
    for k, kind in sorted(pages.items()):
        if kind == "full" and k not in owned:
            probs.append(f"page of a record the room does not hold: {'/'.join(k)}/")
    # one-page checks and links
    cache = {}
    n_pages = n_links = 0
    for d, _dirs, files in os.walk(room_dir):
        if "pagefind" in d.split(os.sep):
            continue
        for fn in files:
            if not fn.endswith((".html", ".json", ".xml")) or fn == "openapi.json":
                continue
            fp = os.path.join(d, fn)
            rel = os.path.relpath(fp, room_dir).replace(os.sep, "/")
            with open(fp, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            is_html = fn.endswith(".html")
            if is_html:
                n_pages += 1
                if 'http-equiv="refresh"' not in text[:600] and rel not in ("index.html",):
                    p = CS.Page()
                    p.feed(text)
                    if not p.h1:
                        probs.append(f"{rel}: no <h1>")
                    if not (p.canonical or "").startswith(base + "/"):
                        probs.append(f"{rel}: canonical link {p.canonical!r} is not on {base}")
                    probs += CS.banned_findings(rel, p.text)
            for ln in _links(text, is_html):
                if not ln.startswith("/") or ln.startswith("//") or "{" in ln:
                    continue
                path = urllib.parse.urlsplit(ln).path
                if not path.startswith("/"):
                    continue
                n_links += 1
                if path not in cache:
                    cache[path] = view.status(path)[0]
                code = cache[path]
                if code in (200, 0):
                    continue
                first = path.lstrip("/").split("/", 1)[0]
                if first in all_rooms and first not in built:
                    continue                    # a room not built in this library (yet)
                probs.append(f"{rel}: broken link {path}")
    return probs


def check_library(lib, catalog, sites_dir, sample=None):
    """Every link in every site, and every permanent address. Returns a report dict."""
    view = View(sites_dir)
    sites = [common.FRONT] + sorted(view.mounts)
    parts = common.load_json(os.path.join(catalog, "where", "parts.json"))
    all_rooms = {p["base"].strip("/") for p in parts["parts"]}
    res = collections.Counter()
    cross = collections.Counter()
    broken = collections.Counter()
    unbuilt = collections.Counter()
    cache = {}
    files = 0
    for site in sites:
        root = view.front if site == common.FRONT else view.mounts[site]
        if not root:
            continue
        for d, _dirs, fns in os.walk(root):
            if "pagefind" in d.split(os.sep):
                continue
            for fn in fns:
                if not fn.endswith((".html", ".json", ".xml")) or fn == "openapi.json":
                    continue
                files += 1
                with open(os.path.join(d, fn), encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                links = _links(text, fn.endswith(".html"))
                links.update(re.findall(re.escape(lib.base_url) + r'(/[A-Za-z0-9._~%/-]*)', text))
                for ln in links:
                    if not ln.startswith("/") or ln.startswith("//") or "{" in ln or "<" in ln:
                        continue
                    p = urllib.parse.urlsplit(ln).path
                    if p not in cache:
                        cache[p] = view.status(p)[0]
                    if cache[p] == 200:
                        res["ok"] += 1
                        t = view.site_of(p)
                        if t != site:
                            cross[f"{site} -> {t}"] += 1
                        continue
                    first = p.lstrip("/").split("/", 1)[0]
                    if first in all_rooms and first not in view.mounts:
                        res["into_unbuilt_room"] += 1
                        unbuilt[first] += 1
                    else:
                        res["broken"] += 1
                        broken[f"{site}: {p}"] += 1
    # permanent addresses: every live card, without JavaScript (forwarding pages only)
    addr = collections.Counter()
    addr_fail = []
    cards = lib.cards(catalog)
    published = Sitesview(view)
    for rid, c in sorted(cards.items()):
        if c.get("status") != "live" or c.get("room") not in view.mounts:
            if c.get("status") != "live":
                path = common.page_path(c)
                code, _w = view.status(path)
                addr["ended_" + ("ok" if code == 200 else "missing")] += 1
                if code != 200:
                    addr_fail.append(f"{rid} ({c['status']}): {path} answers {code}")
            continue
        for path in common.page_paths(c):
            final, code = published.follow(path)
            if code == 200:
                break
        base = f"/{c['room']}/"
        full = code == 200 and final.rstrip("/").endswith(path.rstrip("/")) and final.strip("/").split("/")[0] \
            in view.mounts
        if full and final.startswith(base):
            addr["ok"] += 1
        elif full:
            addr["ok_other_room"] += 1      # a full page, in the room the published address index still names
        else:
            addr["fail"] += 1
            if len(addr_fail) < 20:
                addr_fail.append(f"{rid}: {path} -> {final} ({code})")
    hidden = []
    if view.front:
        for name in sorted(view.mounts):
            if os.path.exists(os.path.join(view.front, name)):
                hidden.append(f"/{name}/: the front desk has a folder of that name, hidden by the {name} site")
    return {"sites": sites, "files": files, "links": dict(res), "cross_site_ok": dict(cross.most_common()),
            "into_unbuilt_by_room": dict(unbuilt), "broken_distinct": len(broken),
            "broken_sample": broken.most_common(15), "addresses": dict(addr), "address_failures": addr_fail,
            "hidden_front_folders": hidden}


class Sitesview:
    """follow() over a View: 301s and forwarding pages (meta refresh), as a reader without JavaScript."""

    def __init__(self, view):
        self.view = view

    def follow(self, path, hops=4):
        for _ in range(hops):
            code, what = self.view.resolve(path)
            if code == 301:
                path = what
                continue
            if code == 200:
                with open(what, "rb") as fh:
                    body = fh.read(800)
                m = re.search(rb'http-equiv="refresh" content="0; url=([^"]+)"', body)
                if m:
                    path = m.group(1).decode()
                    continue
            return path, code
        return path, 0


def report_ok(rep):
    return (rep["links"].get("broken", 0) == 0 and rep["addresses"].get("fail", 0) == 0
            and not rep["hidden_front_folders"] and rep["addresses"].get("ended_missing", 0) == 0)
