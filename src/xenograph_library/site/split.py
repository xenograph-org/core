"""Building one part of a split site (trial; docs/PLAN_split_repositories.md). Not used by the single-site build.

A split build is the normal build with three differences, all driven by the index that tools/split/partition.py
writes (record file id -> part):
  - only the pages of the records in this part are written (the front door writes every page that is not a record
    page, and a small forwarding page at each record's permanent address);
  - every link to a record page, its JSON or its hosted picture is pointed at the part that holds the record, so
    pages keep today's paths inside their part (/records/<id>/ becomes /<part>/records/<id>/);
  - every other link (home, browse pages, search, assets) stays root-relative: those pages live on the front door.
"""
import json
import os
import re

SECTIONS = ("records", "events", "proceedings", "collections", "claims", "topics")
PREFIX = {"events": ("evt-", ""), "proceedings": ("evt-", ""), "collections": ("col-", ""),
          "claims": ("clm-", ""), "topics": ("top-", ""), "records": ("",)}
FRONT = "front"


def safe_id(rid):
    return re.sub(r"[^A-Za-z0-9._-]", "-", str(rid))


def fnv1a(s):
    """32-bit FNV-1a of the UTF-8 bytes (search.js computes the same to pick an index shard)."""
    h = 0x811C9DC5
    for b in s.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def load_index(index_dir):
    """{parts, records}: index.json from `split partition assign`, or the catalog's address index (a where/ folder
    with parts.json and one JSON file per shard), which holds the same placement."""
    fp = os.path.join(index_dir, "index.json")
    if os.path.isfile(fp):
        with open(fp, encoding="utf-8") as fh:
            return json.load(fh)
    with open(os.path.join(index_dir, "parts.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    records = {}
    for fn in sorted(os.listdir(index_dir)):
        if fn.endswith(".json") and fn != "parts.json":
            with open(os.path.join(index_dir, fn), encoding="utf-8") as fh:
                records.update(json.load(fh))
    out = {"index_version": cfg.get("index_version", 1), "parts": cfg["parts"], "records": dict(sorted(records.items()))}
    if cfg.get("generated"):
        out["generated"] = cfg["generated"]
    return out


class Split:
    def __init__(self, index_dir, part, base_url):
        idx = load_index(index_dir)
        self.parts = idx["parts"]
        self.part = part
        self.is_front = part == FRONT
        self.records = idx["records"]                # file id -> part code
        names = [p["name"] for p in self.parts]
        if not self.is_front and part not in names:
            raise SystemExit(f"part '{part}' is not in the index ({', '.join(names)})")
        self.code = None if self.is_front else names.index(part)
        self.base_path = "/" if self.is_front else self.parts[self.code]["base"]
        self.bases = [p["base"] for p in self.parts]
        self.pictures = {}                           # hosted picture file name -> picture file id
        self.left = {}                               # record file id -> room it moved to (forwarding pages here)
        # a library (the catalog's where/parts.json names generated repositories, e.g. {"api": "/api/", "data":
        # "/data/", "records": "/records/"}): those paths are served at the root by repositories of their own, so
        # their files are never relinked; a room points only its own records at itself and every other record at its
        # permanent address, and the front desk links only permanent addresses. A move then changes two rooms, the
        # address index and the forwarding pages, and nothing else.
        self.generated = dict(idx.get("generated") or {})
        self.library = bool(self.generated)
        b = re.escape(base_url.rstrip("/"))
        sec = "|".join(SECTIONS)
        self.rx = re.compile(
            r"(?<![\w/.-])(" + b + r")?/(?:(" + sec + r")/([A-Za-z0-9._-]+)/"
            r"|api/v1/records/([A-Za-z0-9._-]+)\.json"
            r"|data/(events|collections|claims|topics)/([A-Za-z0-9._-]+)\.json"
            r"|assets/pictures/([A-Za-z0-9._-]+))")

    # ---------------------------------------------------------------- which part
    def part_of(self, rid):
        c = self.records.get(safe_id(rid))
        return None if c is None else self.parts[c]["name"]

    def owns(self, rid):
        """True when this part writes the record's pages (never on the front door)."""
        return not self.is_front and self.records.get(safe_id(rid)) == self.code

    def code_for(self, section, slug):
        for pre in PREFIX[section]:
            c = self.records.get(pre + slug if not slug.startswith(pre) else slug)
            if c is not None:
                return c
        return None

    # ---------------------------------------------------------------- links
    def relink(self, text, pictures_only=False):
        """Point links to record pages, record JSON and hosted pictures at the part that holds them (only hosted
        pictures with pictures_only: a library's generated files keep permanent addresses, but a picture cannot
        forward, so it is linked in its record's room)."""
        def sub(m):
            base, sec, slug, api, dsec, dslug, pic = m.groups()
            if sec:
                c = self.code_for(sec, slug)
            elif api:
                c = self.records.get(api)
            elif dsec:
                c = self.code_for(dsec, dslug)
            else:
                c = self.records.get(self.pictures.get(pic, ""))
            if c is None or (pictures_only and not pic):
                return m.group(0)
            if self.library and not pic and (c != self.code or api or dsec):
                return m.group(0)            # pictures stay in their record's room: an image cannot forward
            path = m.group(0)[len(base or ""):]
            return (base or "") + self.bases[c].rstrip("/") + path
        return self.rx.sub(sub, text)

    def relinks(self, path):
        """Whether a written file is relinked in full: not in a library's generated paths (/api/, /data/ ...), whose
        files carry permanent addresses and get only their pictures relinked. The `records`
        repository holds only forwarding pages; a room's own /records/<id>/ pages are room pages and are relinked."""
        if not self.library:
            return True
        return not any(path.startswith(b) for n, b in self.generated.items() if n != "records")

    def room_url(self, rid, path):
        """The address of a record's page in its room (path: its permanent address, root-relative)."""
        c = self.records.get(safe_id(rid))
        return path if c is None else self.bases[c].rstrip("/") + path

    def forwards(self, path):
        """Whether the front desk writes the forwarding page at this permanent address (a library's generated
        records repository writes those under its own path)."""
        return not any(path.startswith(b) for b in self.generated.values())

    def index_files(self, shards=256):
        """The front door's copy of the index: /api/v1/parts.json (parts, topics, base paths, how to find a record)
        and /api/v1/where/<shard>.json (record file id -> part code), one small file per FNV-1a shard."""
        out = {}
        for k, v in self.records.items():
            out.setdefault(f"{fnv1a(k) % shards:02x}", {})[k] = v
        yield "/api/v1/parts.json", json.dumps({
            "index_version": 1, "parts": self.parts, "shards": shards, "hash": "fnv1a32 of the record file id, mod shards",
            "where": "/api/v1/where/{shard}.json", "record": "{base}api/v1/records/{file_id}.json",
            "page": "{base}{section}/{slug}/"}, indent=1) + "\n"
        for s in range(shards):
            name = f"{s:02x}"
            yield f"/api/v1/where/{name}.json", json.dumps(out.get(name, {}), separators=(",", ":"), sort_keys=True)

    def forward_page(self, target, canonical, title):
        """A small static page at a permanent address that forwards to the record's real page (works without
        JavaScript; search engines treat an immediate meta refresh like a permanent redirect). `target` is
        root-relative so the same build works on any host; `canonical` is the absolute address."""
        t = (title or "").replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
        return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
                f"<title>{t}</title><link rel=\"canonical\" href=\"{canonical}\">"
                f"<meta http-equiv=\"refresh\" content=\"0; url={target}\"><meta name=\"robots\" content=\"noindex\">"
                f"<script>location.replace({json.dumps(target)}+location.search+location.hash)</script></head>"
                f"<body><p>This record is at <a href=\"{target}\">{t or target}</a>.</p></body></html>\n")
