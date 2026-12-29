"""The front desk and the generated repositories, assembled from the rooms.

A project site of the organization answers at /<repository name>/, so three generated repositories keep today's
addresses unchanged without any redirect service:

  api      /api/      the API: the lists and the index from the front desk build, every record's JSON from its room,
                      the address index (/api/v1/where/, /api/v1/parts.json) from the catalog
  data     /data/     the per-event JSON and ids.json from the front desk build and the rooms
  records  /records/  a forwarding page at every record's permanent address (or the notice of a withdrawn record),
                      the /records/ index and a 404 page that looks the address up in the catalog's index

The front desk is built from what the rooms publish (library build site --part front --from-room ...) and hands
those three folders to the repositories of the same name; it keeps the forwarding pages of events, proceedings,
collections, claims and topics.
"""
import html
import json
import os
import shutil

from xenograph_library.catalog import core
from xenograph_library.librarian import common

NOTICE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="robots" content="noindex"><link rel="canonical" href="{canonical}">
<link rel="stylesheet" href="/assets/site.css"></head><body><main class="wrap">
<h1>{title}</h1>
<p>{text}</p>
<p>The ID <code>{rid}</code> stays reserved: it is never given to another record. <a href="/">Home</a> ·
<a href="/search/">Search</a></p>
</main></body></html>
"""


def generated_shelves(shelves):
    return {s["name"]: s for s in shelves.of_kind("generated") if s.get("status") in ("open", "full")}


def forward_page(target, canonical, title):
    t = html.escape(title or "", quote=True)
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{t}</title><link rel=\"canonical\" href=\"{canonical}\">"
            f"<meta http-equiv=\"refresh\" content=\"0; url={target}\"><meta name=\"robots\" content=\"noindex\">"
            f"<script>location.replace({json.dumps(target)}+location.search+location.hash)</script></head>"
            f"<body><p>This record is at <a href=\"{target}\">{t or target}</a>.</p></body></html>\n")


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _copy_tree(src, dst):
    if os.path.isdir(src):
        shutil.copytree(src, dst, dirs_exist_ok=True)


def where_parts(catalog):
    with open(os.path.join(catalog, "where", "parts.json"), encoding="utf-8") as fh:
        return json.load(fh)


def keep_picture_addresses(rooms, front):
    """Hosted pictures keep their address on the domain, /assets/pictures/<file>: pages elsewhere and picture searches
    link the file itself, and GitHub Pages cannot forward a file. The rooms' own copies are what their pages show."""
    n = 0
    dst = os.path.join(front, "assets", "pictures")
    for _room, d in sorted(rooms.items()):
        src = os.path.join(d, "assets", "pictures")
        if os.path.isdir(src):
            os.makedirs(dst, exist_ok=True)
            for fn in sorted(os.listdir(src)):
                shutil.copyfile(os.path.join(src, fn), os.path.join(dst, fn))
                n += 1
    return n


def ended_page(cards, c, canonical):
    """The page at the permanent address of a card that ended (withdrawn, merged, moved out), or None."""
    rid = c["id"]
    if c["status"] == "withdrawn":
        return NOTICE.format(title="This record was withdrawn", canonical=canonical, rid=html.escape(rid),
                             text=html.escape(c.get("title") or "A record that is no longer in the archive")
                             + ". It was taken out of the archive and its page is no longer shown.")
    if c["status"] == "merged" and c.get("merged_into") in cards:
        kept = cards[c["merged_into"]]
        return forward_page(common.page_path(kept), canonical, f"{rid} was merged into {kept['id']}")
    if c["status"] == "moved" and c.get("moved_to"):
        return forward_page(c["moved_to"], canonical, c.get("title"))
    return None


def front_desk(front_build, out, shelves, catalog=None, base_url=common.BASE_URL):
    """The front desk's published folder: the build without the folders generated repositories serve, and the pages
    of ended events and hubs (their permanent addresses are not under /records/)."""
    gen = generated_shelves(shelves)
    if os.path.isdir(out):
        shutil.rmtree(out)
    shutil.copytree(front_build, out, ignore=lambda d, names: [n for n in names if os.path.samefile(d, front_build)
                                                                and n in gen])
    if catalog:
        read, _p = core.read_cards(catalog)
        cards = {c["id"]: c for c, _f, _n in read}
        for _rid, c in sorted(cards.items()):
            path = common.page_path(c)
            if c["status"] == "live" or path.startswith("/records/"):
                continue
            page = ended_page(cards, c, base_url + path)
            if page:
                _write(os.path.join(out, *path.strip("/").split("/"), "index.html"), page)
    return out


def build_api(catalog, front_build, rooms, out):
    """rooms: {room name: built room folder}."""
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    _copy_tree(os.path.join(front_build, "api"), out)
    cfg = where_parts(catalog)
    names = [p["name"] for p in cfg["parts"]]
    idx = {}
    for fn in os.listdir(os.path.join(catalog, "where")):
        if fn != "parts.json":
            idx.update(common.load_json(os.path.join(catalog, "where", fn), {}))
    rec_out = os.path.join(out, "v1", "records")
    os.makedirs(rec_out, exist_ok=True)
    for room, d in sorted(rooms.items()):
        src = os.path.join(d, "api", "v1", "records")
        if not os.path.isdir(src) or room not in names:
            continue
        code = names.index(room)
        for fn in sorted(os.listdir(src)):
            if idx.get(fn[:-5]) == code:
                shutil.copyfile(os.path.join(src, fn), os.path.join(rec_out, fn))
    wd = os.path.join(out, "v1", "where")
    if os.path.isdir(wd):
        shutil.rmtree(wd)
    os.makedirs(wd)
    for fn in os.listdir(os.path.join(catalog, "where")):
        dst = os.path.join(out, "v1", "parts.json") if fn == "parts.json" else os.path.join(wd, fn)
        shutil.copyfile(os.path.join(catalog, "where", fn), dst)
    return out


def build_data(catalog, front_build, rooms, out):
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    _copy_tree(os.path.join(front_build, "data"), out)
    for _room, d in sorted(rooms.items()):
        _copy_tree(os.path.join(d, "data"), out)
    return out


def build_records(catalog, front_build, out, base_url=common.BASE_URL):
    """Forwarding pages at /records/<file id>/ for every live card that is not an event or hub, the notice of a
    withdrawn record, a forwarding page from a merged ID to the kept record; the /records/ index and a 404 page."""
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    cfg = where_parts(catalog)
    base = {p["name"]: p["base"] for p in cfg["parts"]}
    read, _p = core.read_cards(catalog)
    cards = {c["id"]: c for c, _f, _n in read}
    n = 0
    for rid, c in sorted(cards.items()):
        path = common.page_path(c)
        if not path.startswith("/records/"):
            continue
        fid = core.safe_id(rid)
        dst = os.path.join(out, fid, "index.html")
        canonical = base_url + path
        if c["status"] == "live" and c.get("room") in base:
            _write(dst, forward_page(base[c["room"]].rstrip("/") + path, canonical, c.get("title")))
        else:
            page = ended_page(cards, c, canonical)
            if not page:
                continue
            _write(dst, page)
        n += 1
    idx = os.path.join(front_build, "records", "index.html")
    if os.path.isfile(idx):
        shutil.copyfile(idx, os.path.join(out, "index.html"))
    nf = os.path.join(front_build, "404.html")
    if os.path.isfile(nf):
        shutil.copyfile(nf, os.path.join(out, "404.html"))
    return n


def assemble(lib, catalog, rooms, out_root, front_build=None):
    """Build the front desk from the rooms and assemble every generated repository into out_root/<name>.
    rooms: {room name: built folder} (published or staged). Returns {site name: folder}."""
    shelves = lib.shelves(catalog)
    fb = front_build or os.path.join(out_root, "_front-build")
    lib.build_front(catalog, [rooms[k] for k in sorted(rooms)], fb)
    out = {common.FRONT: front_desk(fb, os.path.join(out_root, common.FRONT), shelves, catalog,
                                       lib.base_url)}
    keep_picture_addresses(rooms, out[common.FRONT])
    for name, s in sorted(generated_shelves(shelves).items()):
        d = os.path.join(out_root, name)
        if name == "api":
            build_api(catalog, fb, rooms, d)
        elif name == "data":
            build_data(catalog, fb, rooms, d)
        elif name == "records":
            build_records(catalog, fb, d, lib.base_url)
        else:
            raise common.LibraryError(f"generated repository {name}: no builder for it (api, data, records)")
        out[name] = d
    shutil.rmtree(fb, ignore_errors=True)
    return out
