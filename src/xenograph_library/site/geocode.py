#!/usr/bin/env python3
"""The map's table of places: one coordinate per record, from the record's own words (docs/map.md).

  python -m xenograph_library.site.geocode --data <repo>/data --gazetteer <folder> [--records events|reports]
         [--by-hand FILE] [--refresh] [--dry-run]

Reads the records, writes site/map/places.tsv (records with a pin) and site/map/unplaced.tsv (records without one, each
with the reason). It never changes a record. <folder> holds files of the GeoNames dump, unpacked or as .zip
(https://download.geonames.org/export/dump/, CC BY 4.0): admin1CodesASCII.txt, admin2Codes.txt, countryInfo.txt,
cities500 and any country files (US, CA, GB ...).

Rules
  1. Nothing is guessed. A name counts only inside the state, province or country the text names. If it fits several
     places there, and neither a county nor size decides (one town of 500 people or more, ten times as large as every
     other place of that name in that state), the record goes on the list as ambiguous.
  2. The record's reports: a coordinate in them checks the matched town (more than 40 miles apart: on the list). It is
     used itself only when no town matched, and then as an area (one decimal), because a report's coordinate can lie
     on somebody's home.
  3. Several places in one record: one pin at the first one named, precision `region`, flag `several places`.
  4. Towns are the finest level for private places. Airports and military bases are the only sites.
  5. Numbers are rounded to what the precision supports: two decimals for site, city and locality, one for the rest.

A rerun keeps every row whose source is `by hand` and every other row whose place text is unchanged (--refresh matches
those again); it adds what is new and drops records that are gone. --by-hand reads rows set after reading the record:
tab-separated id, place (GeoNames id, "lat,lon", or a word from NO_PIN), precision, uncertainty in miles, flags, country
(only needed for "lat,lon"), reason.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import glob
import importlib.util
import io
import math
import os
import re
import sys
import unicodedata
import zipfile
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
MAP_DIR = os.path.join(HERE, "map")
FIELDS = ["id", "lat", "lon", "precision", "uncertainty_mi", "source", "place_text", "matched_name", "geonames_id",
          "country", "flags", "note"]
LIST_FIELDS = ["id", "reason", "source", "place_text", "note"]
PRECISIONS = ("site", "city", "locality", "county", "region", "country")
SEVERAL = "several places"
SEA_NAME = "Oceans and seas"
# why a record has no pin (unplaced.tsv `reason`; the page prints these words)
NO_PIN = {"not on Earth": "in space", "not a place": "a hearing, a document or a programme, not a place",
          "no place named": "the record names no place", "ambiguous": "the name fits several places",
          "not found": "the place was not found in the gazetteer", "too wide": "the area is too wide for one pin",
          "sources disagree": "the text and the reports' coordinates are far apart"}

_spec = importlib.util.spec_from_file_location("xenograph_places_geo", os.path.join(HERE, "places.py"))
PL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(PL)

SITE_CODES = {"AIRP", "AIRB", "AIRF", "AIRQ", "MILB", "INSM", "NVB"}
NATURE_CODES = {"ISL", "ISLS", "MT", "MTS", "PK", "CAPE", "PEN", "VAL", "LK", "LKS", "RSV", "BAY", "SD", "STRT", "CHN",
                "FRST", "PRK", "DSRT", "HLL", "HLLS", "PLAT", "GULF", "SEA", "OCN", "PASS", "BCH", "PT", "RGN", "MESA"}
KEEP_A = {"ADM1", "ADM2", "ADM3", "ADM4", "PCLI", "PCLD", "TERR"}
UNCERTAINTY = {"site": 3, "city": 5, "locality": 15, "county": 25, "region": 100, "country": 400}
CHECK_MI = 40

# GeoNames country names as the site files them (its country pages): territories under their country
SHOWN = {"The Netherlands": "Netherlands", "Guam": "United States", "Wake Island": "United States", "Reunion": "France",
         "Svalbard and Jan Mayen": "Norway"}
COUNTRY_ALIASES = {"usa": "US", "u s a": "US", "u s": "US", "us": "US", "united states of america": "US", "uk": "GB",
                   "england": "GB.ENG", "scotland": "GB.SCT", "wales": "GB.WLS", "northern ireland": "GB.NIR",
                   "great britain": "GB", "soviet union": "", "ussr": "", "turkey": "TR", "czech republic": "CZ",
                   "holland": "NL", "burma": "MM", "west germany": "DE", "east germany": "DE", "bavaria": "DE.02",
                   "russian sfsr": "RU", "kazakh ssr": "KZ", "ukrainian ssr": "UA", "latvian ssr": "LV",
                   "french morocco": "MA", "rhodesia": "ZW", "southern rhodesia": "ZW", "canal zone": "PA",
                   "panama canal zone": "PA", "czechoslovakia": "", "yugoslavia": ""}
# names that are a country or a state only where nothing after them says otherwise; admin1 names read without a country
OPEN_ADMIN = ("US", "CA", "AU", "GB")
ADMIN_ALIASES = {"newfoundland": "CA.05", "labrador": "CA.05", "newfoundland and labrador": "CA.05", "quebec": "CA.10",
                 "yukon": "CA.12", "yukon territory": "CA.12", "northwest territories": "CA.13", "nunavut": "CA.14",
                 "d c": "US.DC", "dc": "US.DC", "district of columbia": "US.DC", "washington state": "US.WA",
                 "new york state": "US.NY"}

_ABBR = {"st": "saint", "ste": "sainte", "mt": "mount", "ft": "fort", "afs": "air force station"}
_DIR = r"(?:(?:far|extreme|central|upstate|rural|coastal|mainland|(?:north|south|east|west)(?:ern)?(?:[- ]?(?:central|" \
       r"north|south|east|west)(?:ern)?)?|(?:north|south)(?:east|west)(?:ern)?)\s+)"


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").replace("\u2019", "'").replace("\u0142", "l").replace("\u00f8", "o")
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def norm(s):
    """A name as a key: no accents, case, dots or apostrophes; St. = Saint, Air Force Base = AFB."""
    s = re.sub(r"['`.]", "", fold(s).lower())
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = " ".join(_ABBR.get(w, w) for w in s.split())
    return s.replace("air force base", "afb").replace("naval air station", "nas").replace("international airport",
                                                                                          "airport")


def miles(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(min(1, math.sqrt(h)))


def round_for(precision, lat, lon):
    n = 2 if precision in ("site", "city", "locality") else 1
    return round(float(lat), n) + 0.0, round(float(lon), n) + 0.0


# ------------------------------------------------------------------ the gazetteer
class Gazetteer:
    """GeoNames rows by name. Only names that are asked for are kept (`want`), so a country file of two million rows
    costs seconds and little memory."""

    def __init__(self):
        self.countries = {}          # normalised country name -> ISO code
        self.country_name = {}       # ISO code -> name
        self.admin1 = {}             # (cc, normalised name) -> "CC.A1"
        self.admin_name = {}         # "CC.A1" -> name
        self.county = {}             # ("CC.A1", normalised name) -> a2
        self.rows = defaultdict(list)    # normalised name -> [row]
        self.by_id = {}

    def add_country(self, cc, name):
        self.countries[norm(name)] = cc
        self.country_name[cc] = name

    def add_admin1(self, code, name):
        self.admin1[(code[:2], norm(name))] = code
        self.admin_name[code] = name

    def add_county(self, code, name):
        cc, a1, a2 = code.split(".", 2)
        self.county[(f"{cc}.{a1}", re.sub(r" (county|parish|borough)$", "", norm(name)))] = a2

    def add(self, row, names):
        if row["id"] in self.by_id:
            row = self.by_id[row["id"]]
        self.by_id[row["id"]] = row
        for n in names:
            if row not in self.rows[n]:
                self.rows[n].append(row)

    def load(self, folder, want, want_ids=()):
        want_ids = set(want_ids)
        for cc, name in ((r[0], r[4]) for r in _lines(folder, "countryInfo.txt") if len(r) > 5):
            self.add_country(cc, name)
        for r in _lines(folder, "admin1CodesASCII.txt"):
            self.add_admin1(r[0], r[2])
        for r in _lines(folder, "admin2Codes.txt"):
            self.add_county(r[0], r[2])
        names = want(self) if callable(want) else want
        stems = {os.path.splitext(os.path.basename(p))[0]: os.path.getsize(p) for p in glob.glob(os.path.join(folder, "*"))
                 if os.path.isfile(p)}
        args = [(folder, stem + ".txt", names, want_ids) for stem in sorted(stems, key=lambda k: -stems[k])
                if stem not in ("countryInfo", "admin1CodesASCII", "admin2Codes", "readme")]
        if sum(stems.values()) > 30_000_000:               # big files side by side, at most four at a time
            with concurrent.futures.ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
                found = list(pool.map(scan, args))
        else:
            found = map(scan, args)
        for rows in found:
            for row, keys in rows:
                self.add(row, keys)
        return self


def scan(args):
    """[(row, name keys)] of one GeoNames file: the rows whose name or id is wanted."""
    folder, fn, names, want_ids = args
    wide, out = fn.startswith("cities"), []
    for r in _lines(folder, fn):
        if len(r) < 15:
            continue
        fc, code = r[6], r[7]
        hit = r[0] in want_ids or code in ("PCLI", "PCLD", "TERR", "ADM1")
        if not hit and not (fc == "P" or (fc == "A" and code in KEEP_A) or code in SITE_CODES
                            or code in NATURE_CODES):
            continue
        keys = {n for n in (norm(r[1]), norm(r[2])) if n in names}
        pop = int(r[14] or 0)
        alt = set()
        if ((wide and pop >= 5000) or code in SITE_CODES) and r[3]:
            alt = {n for n in map(norm, r[3].split(",")) if n in names} - keys
        if not (keys or alt or hit):
            continue
        row = {"id": r[0], "name": r[1], "lat": float(r[4]), "lon": float(r[5]), "fc": fc, "code": code,
               "cc": r[8], "a1": f"{r[8]}.{r[10]}", "a2": r[11], "pop": pop, "historic": code in ("PPLH", "PPLQ")}
        # "~name": an alternate name, used only when no place has it as its own name
        out.append((row, sorted(keys) + ["~" + n for n in sorted(alt)]))
    return out


def _lines(folder, fn):
    p, z = os.path.join(folder, fn), os.path.join(folder, fn[:-4] + ".zip")
    if os.path.isfile(p):
        fh = open(p, encoding="utf-8", newline="\n")
    elif os.path.isfile(z):
        zf = zipfile.ZipFile(z)
        if fn not in zf.namelist():
            return
        fh = io.TextIOWrapper(zf.open(fn), encoding="utf-8", newline="\n")
    else:
        return
    with fh:
        for line in fh:
            if line[:1] != "#":
                yield line.rstrip("\n").split("\t")


# ------------------------------------------------------------------ reading a place text
_NEAR = re.compile(r"^(?:.*?\b(?:miles?|mi|km|kilomet(?:er|re)s?|nm)\b.*?\b(?:of|from)\s+|(?:just\s+)?(?:north|south|east|"
                   r"west)[a-z-]*\s+of\s+|(?:the\s+)?(?:area\s+(?:of|near|around)|vicinity\s+of|outskirts\s+of)\s+|"
                   r"(?:near|outside|around|above|beside|close\s+to|in\s+and\s+(?:around|near))\s+)(?:the\s+)?", re.I)
_AWAY = re.compile(r"\b(?:north|south|east|west)[a-z-]*\s+of\b", re.I)
_LEAD = re.compile(r"^(?:in|at|over|the|and|city\s+of|town\s+of|village\s+of|rural\s+municipality\s+of|rural|downtown|"
                   r"central|greater|(?:north|south|east|west)[- ]?(?:east|west)?(?:ern)?(?:\s+side\s+of)?)\s+", re.I)
_TAIL = re.compile(r"\s+(?:area|region|vicinity|district|suburbs?|metropolitan area|countryside|coast|airspace)$", re.I)
_SPLIT = re.compile(r"\s+(?:and|to|&)\s+|\s*/\s*|\s+[-\u2013\u2014]\s+|\u2013", re.I)
_OFF = re.compile(r"\boff(?:shore)?\b|\bat sea\b|\b(?:air ?)?route\b(?! \d)|\bairway\b|\bnautical\b", re.I)
_SEA = re.compile(r"\b(?:ocean|atlantic|pacific|(?:arabian|persian|aegean|mediterranean|caribbean|north|baltic|china|yellow|"
                  r"black)\s+(?:gulf|sea)|gulf of|coastal waters|over (?:the )?water)\b(?!\s+(?:beach|city|springs|coast|"
                  r"northwest|palisades|grove|breeze))", re.I)
_MILES = re.compile(r"\b(\d{2,4})(?:\s+(?:to|or|-)\s+(\d{2,4}))?\s+(?:nautical\s+)?(?:miles?|mi|nm)\b", re.I)
_WATER = re.compile(r"\b(?:ocean|sea|gulf|strait|atlantic|pacific|mediterranean|lake)\b", re.I)


def admin_of(part, gaz, cc=None):
    """'CC', 'CC.A1' or None for a piece of text that is a country, state or province name and nothing else."""
    raw = re.sub(r"\s+", " ", part).strip(" .")
    raw = re.sub(r"^(?:and|the|state of)\s+", "", raw, flags=re.I)
    for text in dict.fromkeys((raw, _TAIL.sub("", raw), re.sub("^(?:" + _DIR + ")+", "", _TAIL.sub("", raw), flags=re.I))):
        a = _admin_exact(text, gaz, cc)                    # "North Dakota" before "northern Texas"
        if a:
            return a
    return None


def _admin_exact(raw, gaz, cc):
    k = norm(raw)
    if not k:
        return None
    if cc:
        return ADMIN_ALIASES.get(k) if (ADMIN_ALIASES.get(k) or "")[:2] == cc else gaz.admin1.get((cc, k))
    if k in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[k] or None
    if k in ADMIN_ALIASES:
        return ADMIN_ALIASES[k]
    for c in OPEN_ADMIN:                                   # "Georgia" alone is the state; so it is in these records
        if (c, k) in gaz.admin1 and c != "GB":
            return gaz.admin1[(c, k)]
    if k in gaz.countries:
        return gaz.countries[k]
    ab = re.sub(r"[\s.]", "", raw).lower()
    if ab in PL.US_ABBR and (raw.isupper() or raw.endswith(".") or "." in part):
        return gaz.admin1.get(("US", norm(PL.US_ABBR[ab])))
    return None


def cut_title(title):
    """The part of a title that names the place: up to the date, a colon or a bracket."""
    t = re.split(r"\(|:\s|\s\d{1,2}(?:[-/]\d{1,2})?\s+(?:January|February|March|April|May|June|July|August|September|"
                 r"October|November|December)\b|,\s*(?:about |around |early |late |summer |autumn |spring |winter )*"
                 r"(?:\d{4}|January|February|March|April|May|June|July|August|September|October|November|December)\b",
                 title or "")[0]
    return t.strip(" ,;-")


def parse(text, gaz):
    """[{admin, county, parts: [[(name, near)]], off}] for each piece of a place text (pieces end at a semicolon).
    `parts` are the comma-separated names before the state or country, each split where it names several places."""
    out = []
    text = re.sub(r"\s+", " ", re.sub(r"\([^()]*\)", " ", text or "")).strip()
    text = re.sub(r"Washington,?\s+D\.?\s?C\.?", "Washington, District of Columbia", text)
    for seg in re.split(r";", text):
        seg = seg.strip(" ,")
        m = re.match(r"^([^:,]+):\s+(.+)$", seg)
        if m and admin_of(m.group(1), gaz):
            seg = f"{m.group(2)}, {m.group(1)}"
        for admin, parts in _runs([p.strip() for p in seg.split(",") if p.strip()], gaz):
            out += _segment(seg, admin, parts)
    return out


def _runs(parts, gaz):
    """[(state or country, the names before it)]: "A, Wyoming, and B, Montana, USA" is two runs."""
    split = []
    for p in parts:
        q = [x for x in _SPLIT.split(re.sub(r"^and\s+", "", p, flags=re.I)) if x]
        split += q if len(q) > 1 and all(admin_of(x, gaz) for x in q) else [p]
    listed, parts = len(split) > len(parts), split
    adm = [admin_of(p, gaz) for p in parts]
    runs, cur, i = [], [], 0
    while i < len(parts):
        a = adm[i]
        nxt = adm[i + 1] if i + 1 < len(parts) else None
        if not a and nxt and "." not in nxt and nxt not in OPEN_ADMIN:   # "Para, Brazil"; "Tehran, Iran"
            b = admin_of(parts[i], gaz, cc=nxt)
            if b:
                # a bare name is read as the town first; "southern Campeche", "Coquimbo region" is the province
                bare = not re.match(_DIR, parts[i], re.I) and not _TAIL.search(parts[i])
                runs.append((b, cur or ([parts[i]] if bare else [])))
                cur, i = [], i + 2
                continue
        town = a and nxt and "." in a and "." in nxt and not cur and not runs and not listed and len(parts) - i <= 3 \
            and (i + 2 >= len(parts) or adm[i + 2] == nxt[:2])
        if town or (a == "US.WA" and nxt == "US.DC" and not cur):   # "Victoria, British Columbia, Canada"
            cur.append(parts[i])                                    # "Indiana, Pennsylvania": a town with a state's name
            i += 1
            continue
        if a:
            if nxt and "." in a and nxt == a[:2]:                   # "Ohio, United States"
                i += 1
            runs.append((a, cur))
            cur = []
        else:
            cur.append(parts[i])
        i += 1
    if cur and not runs:
        runs.append((None, cur))
    elif cur and all(not q for _a, q in runs) and len(runs) == 1:   # "Alaska, Little Diomede"
        runs = [(runs[0][0], cur)]
    return runs


def _segment(seg, admin, parts):
    out = []
    county, keep, counties = None, [], 0
    for p in parts:
        m = re.match(r"^(?:.*\b(?:in|of)\s+)?(.+?)\s+(County|Counties|Parish|Parishes)\b", p, re.I)
        if m and admin:
            names = [n for n in _SPLIT.split(m.group(1)) if n]
            counties += len(names) if m.group(2).lower() in ("counties", "parishes") else 1
            county = county or names[0]
            continue
        pieces = []
        for q in _SPLIT.split(re.sub(r"^and\s+", "", p, flags=re.I)):
            near = bool(_NEAR.match(q)) or bool(re.search(r"\barea$|\bvicinity$", q, re.I))
            q = _TAIL.sub("", re.sub(r"'s$", "", _NEAR.sub("", q))).strip(" .'\"")
            if q:
                pieces.append((q, near))
        if pieces:
            keep.append(pieces)
    if admin or keep or county:
        out.append({"admin": admin, "county": county, "counties": counties, "parts": keep,
                    "off": bool(_OFF.search(seg) or _SEA.search(seg)), "water": bool(_WATER.search(seg)),
                    "miles": max([int(x) for m in _MILES.findall(seg) for x in m if x] or [0])})
    return out


def variants(q):
    """The readings of a name, the full one first: "Rural Hall", "Northwest Baltimore" -> "Baltimore", "A near B" -> "A",
    then "B" (near)."""
    out = [(q, False)]
    s = q
    while _LEAD.match(s) and len(s.split()) > 1:
        s = _LEAD.sub("", s)
        out.append((s, False))
    m = re.match(r"^(.+?)\s+(?:near|just outside|outside|east of|west of|north of|south of)\s+(.+)$", s, re.I)
    if m:
        out += [(m.group(1), False), (m.group(2), True)]
    return out


def wanted(segs):
    s = set()
    for g in segs:
        for pieces in g["parts"]:
            for q, _near in pieces:
                s.update(norm(v) for v, _n in variants(q))
        if g["county"]:
            s.add(norm(g["county"]) + " county")
            s.add(norm(g["county"]) + " parish")
    return s


# ------------------------------------------------------------------ matching
def decide(cands):
    """(row, None) when one place is meant, (None, 'ambiguous') when several fit."""
    top = sorted(cands, key=lambda r: (-r["pop"], int(r["id"])))
    if len(top) == 1 or all(miles((top[0]["lat"], top[0]["lon"]), (r["lat"], r["lon"])) <= 8 for r in top[1:]):
        return top[0], None
    far = [r for r in top[1:] if miles((top[0]["lat"], top[0]["lon"]), (r["lat"], r["lon"])) > 8]
    if top[0]["pop"] >= 500 and all(r["pop"] * 10 <= top[0]["pop"] for r in far):
        return top[0], None
    return None, "ambiguous"


def lookup(name, admin, gaz, county=None):
    """The place of this name inside a country or state: (row, kind, problem)."""
    k = norm(name)
    if not k or not admin or len(k) < 3 or ("." not in admin and admin_of(name, gaz)):
        return None, None, None                            # "New Mexico, United States" is never a town
    state = any((admin[:2], k) == a for a in gaz.admin1)     # "Para, Brazil": not a town once called so
    for key in (k,) if state else (k, "~" + k):
        rows = [r for r in gaz.rows.get(key, ()) if (r["a1"] == admin if "." in admin else r["cc"] == admin)]
        a2 = gaz.county.get((admin, norm(county))) if county and "." in admin else None
        for kind, test in (("city", lambda r: r["fc"] == "P" and not r["historic"]),
                           ("site", lambda r: r["code"] in SITE_CODES),
                           ("city", lambda r: r["fc"] == "P"),
                           ("locality", lambda r: r["code"] in ("ADM3", "ADM4")),
                           ("county", lambda r: r["code"] == "ADM2"),
                           ("nature", lambda r: r["code"] in NATURE_CODES)):
            c = [r for r in rows if test(r)]
            if a2 and any(r["a2"] == a2 for r in c):
                c = [r for r in c if r["a2"] == a2]
            if c:
                row, why = decide(c)
                return row, kind, why
    return None, None, None


def area_of(admin, gaz):
    """The state's or country's own row, for a text that names nothing finer."""
    rows = [r for r in gaz.by_id.values() if (r["code"] == "ADM1" and r["a1"] == admin)
            or ("." not in admin and r["cc"] == admin and r["code"] in ("PCLI", "PCLD", "TERR"))]
    return rows[0] if rows else None


def match(text, gaz, hint=None):
    """A place text to one pin. Returns a dict (row, precision, uncertainty, flags) or {'problem': reason}. hint: the
    state the record's region names, for a title that names a town only."""
    segs = parse(text, gaz)
    if hint and segs and not any(g["admin"] for g in segs):
        row, kind, why = lookup(segs[0]["parts"][0][0][0], hint, gaz) if segs[0]["parts"] else (None, None, None)
        if row and kind == "city" and row["pop"] >= 1000 and len(segs[0]["parts"][0]) == 1 and not segs[0]["off"]:
            return {"row": row, "precision": "city", "unc": 5, "flags": [], "hinted": True}
    found, county, area, problem, missing = [], None, None, None, False
    admins = [g["admin"] for g in segs if g["admin"]]
    fine = {a for a in admins if "." in a}
    several = len(fine | {a for a in admins if "." not in a and not any(f.startswith(a + ".") for f in fine)}) > 1
    for g in segs:
        admin = g["admin"] or (admins[0] if admins else None)
        if not admin:
            continue
        hit, later = None, False
        if len(g["parts"]) > 1 and any(len(p) > 1 for p in g["parts"][1:]):      # "A, B and C"
            several = True
        for pieces in g["parts"]:
            got = []
            for name, near in pieces:
                for v, away in variants(name):
                    row, kind, why = lookup(v, admin, gaz, g["county"])
                    if row or why:
                        near = near or away
                        break
                if why:
                    problem = problem or f"{name}: {why}"
                if row:
                    got.append((row, kind, near))
            if got and not hit:
                hit = got
                later = pieces is not g["parts"][0]
                # a list with commas ("Fox Lake, Carmacks and Pelly Crossing") names several places; a town followed by
                # an area that holds it does not
                several = several or len({r["id"] for r, _k, _n in got}) > 1
                if len(pieces) > 1 and len(got) < len(pieces):
                    several = missing = True
            elif got and len(got) > 1 and hit:
                several = True
                hit += got
        if hit:
            found += [h + (g["off"], g["miles"], later) for h in hit]
        if g["counties"] > 1:
            several = True
        if g["county"] and not county:
            a2 = gaz.county.get((admin, norm(g["county"])))
            rows = [r for key in (norm(g["county"]) + " county", norm(g["county"]) + " parish")
                    for r in gaz.rows.get(key, ()) if r["code"] == "ADM2" and r["a1"] == admin and r["a2"] == a2]
            county = rows[0] if rows else None
        area = area or admin
    flags = [SEVERAL] if several or len({f[0]["id"] for f in found}) > 1 else []
    if problem and not found:
        return {"problem": "ambiguous", "note": problem, "admin": area}
    if found:
        row, kind, near, off, away, later = found[0]
        if off:
            return {"problem": "not found", "note": "at sea or on an air route", "admin": area}
        if away > 25:                                      # "about 40 miles south-west of ...": an area
            return {"row": row, "precision": "region", "unc": away, "flags": flags}
        spread = max(miles((row["lat"], row["lon"]), (f[0]["lat"], f[0]["lon"])) for f in found)
        if flags:
            return {"row": row, "precision": "region", "unc": int(max(50 if missing else 15, math.ceil(spread / 5) * 5)),
                    "flags": flags}
        if kind == "county":
            return {"row": row, "precision": "county", "unc": 25, "flags": flags}
        if kind == "nature":
            return {"row": row, "precision": "region", "unc": 25, "flags": flags}
        if later and kind == "city" and row["cc"] not in OPEN_ADMIN:   # "Varzi, Pavia, Italy": Pavia is the province
            return {"row": row, "precision": "region", "unc": 30, "flags": flags}
        p = "locality" if near or later or kind == "locality" else kind
        if near and _AWAY.search(text):                    # "west of Duluth": how far is not said
            return {"row": row, "precision": p, "unc": 25, "flags": flags}
        unc = UNCERTAINTY[p] if p != "city" else 15 if row["pop"] > 500000 else 8 if row["pop"] > 100000 else 5
        return {"row": row, "precision": p, "unc": unc, "flags": flags}
    if any(g["off"] or g["water"] for g in segs):
        return {"problem": "not found", "note": "at sea or on an air route", "admin": area}
    if county:
        return {"row": county, "precision": "region" if flags else "county", "unc": 40 if flags else 25,
                "flags": flags}
    left = [q for g in segs for ps in g["parts"] for q, _n in ps]
    if len(set(admins)) > 1 and len({a for a in admins if "." in a}) > 3:
        return {"problem": "too wide", "note": f"{len(set(admins))} states or countries", "admin": area}
    if area:
        return {"area": area, "left": left, "flags": flags}
    return {"problem": "not found" if left else "no place named", "note": ", ".join(left)[:80]}


# ------------------------------------------------------------------ one record
def texts_of(rec, kind):
    if kind == "reports":
        t = (rec.get("location") or {}).get("as_written")
        if t and rec.get("source") == "brazil":            # "Lins, SP": the state code is Brazil's, not a U.S. state's
            m = re.match(r"^(.+?),\s*([A-Z]{2})\.?$", str(t).strip())
            t = f"{m.group(1)}, Brazil" if m and m.group(2) in PL.BR_STATES else t
        return [str(t)] if t else []
    return [t for t in (rec.get("region"), cut_title(rec.get("title"))) if t]


def place(rec, gaz, kind="events", coords=()):
    """(row for places.tsv, None) or (None, row for unplaced.tsv). coords: [(lat, lon, precision)] of its reports."""
    rid, texts = rec["id"], texts_of(rec, kind)
    shown = re.sub(r"\s+", " ", (texts[0] if texts else "")).strip()

    def no(reason, note=""):
        return None, {"id": rid, "reason": reason, "source": "matched", "place_text": shown, "note": note}

    if rec.get("event_kind") == "proceeding":
        return no("not a place")
    if kind == "events" and (PL.SPACE in PL.countries(PL.event_places(rec)) or re.search(r"\borbit\b", shown, re.I)):
        return no("not on Earth")
    if not texts and not coords:
        return no("no place named")
    tries = [(t, match(t, gaz)) for t in texts[:1]]
    if len(texts) > 1:
        a = tries[0][1].get("area") or tries[0][1].get("admin") or (tries[0][1].get("row") or {}).get("a1")
        tries.append((texts[1], match(texts[1], gaz, a if a and "." in a else None)))
    best = next(((t, m) for t, m in tries if m.get("row") and m["precision"] in ("site", "city", "locality")), None)
    first = tries[0][1] if tries else {}
    if first.get("row") and not (first["precision"] == "county" and best and not first["flags"]
                                 and best[1]["row"]["a1"] == first["row"]["a1"]
                                 and best[1]["row"]["a2"] == first["row"]["a2"]):
        best = (tries[0][0], first)                        # (a town in the title, inside the region's county: the town)
    elif best and first.get("flags"):
        best[1].update(precision="region", unc=max(50, best[1]["unc"]), flags=[SEVERAL])
    if not best:
        best = next(((t, m) for t, m in tries if m.get("row")), None)
    if best:                                          # the title must not contradict the region's state or country
        a = first.get("area") or first.get("admin")
        r = best[1]["row"]
        if a and not (r["a1"] == a or r["cc"] == a or ("." in a and r["cc"] == a[:2] and "." not in a)):
            return no("ambiguous", f"region names {a}, title names {r['a1']}")
    far = lambda p: min(miles(p, (c[0], c[1])) for c in coords)
    if best:
        t, m = best
        r = m["row"]
        away = max([int(x) for q in _MILES.findall(shown) for x in q if x] or [0])
        if t != shown and 25 < away and m["unc"] < away:       # the region gives a distance, the title only the name
            m.update(precision="region", unc=away)
        if coords and far((r["lat"], r["lon"])) > max(CHECK_MI, m["unc"]):
            return no("sources disagree", f"{r['name']} is {far((r['lat'], r['lon'])):.0f} miles from the nearest "
                                          "report coordinate")
        return out_row(rid, r["lat"], r["lon"], m["precision"], m["unc"], "GeoNames" + (", agrees with a report"
                       if coords else ""), t, r, gaz, m["flags"]), None
    if coords:
        la, lo, _p = coords[0]
        spread = max(miles((la, lo), (c[0], c[1])) for c in coords)
        fl = [SEVERAL] if spread > 25 else []
        cc = (first.get("area") or first.get("admin") or "")[:2]
        named = (PL.countries(PL.event_places(rec)) if kind == "events" else PL.countries(PL.report_places(shown))) + [""]
        return out_row(rid, la, lo, "region", int(max(15, math.ceil(spread / 5) * 5)), "report", shown, None, gaz, fl,
                       country=gaz.country_name.get(cc) or named[0]), None
    amb = next((m for _t, m in tries if m.get("problem") == "ambiguous"), None)
    if amb:
        return no("ambiguous", amb["note"])
    wide = next((m for _t, m in tries if m.get("problem") == "too wide"), None)
    if wide:
        return no("too wide", wide["note"])
    ar = next(((t, m) for t, m in tries if m.get("area")), None)
    if ar and not any(m.get("left") for _t, m in tries[:1]) and not first.get("problem"):
        r = area_of(ar[1]["area"], gaz)
        if r:
            p = "region" if "." in ar[1]["area"] else "country"
            return out_row(rid, r["lat"], r["lon"], p, 150 if p == "region" else 400, "GeoNames", ar[0], r, gaz,
                           ar[1]["flags"]), None
    return no("not found" if tries else "no place named", first.get("note") or ", ".join(first.get("left") or [])[:80])


def out_row(rid, lat, lon, precision, unc, source, text, row, gaz, flags, country="", note=""):
    lat, lon = round_for(precision, lat, lon)
    country = country or (gaz.country_name.get(row["cc"], SEA_NAME) if row else "")
    return {"id": rid, "lat": lat, "lon": lon, "precision": precision, "uncertainty_mi": unc, "source": source,
            "place_text": re.sub(r"\s+", " ", text or "").strip(), "matched_name": full_name(row, gaz) if row else "",
            "geonames_id": row["id"] if row else "",
            "country": SHOWN.get(country, country),
            "flags": ", ".join(flags), "note": note}


def full_name(row, gaz):
    if row["code"] in ("PCLI", "PCLD", "TERR"):
        return gaz.country_name.get(row["cc"], row["name"])
    bits = [row["name"], gaz.admin_name.get(row["a1"], ""), gaz.country_name.get(row["cc"], "")]
    return ", ".join(dict.fromkeys(b for b in bits if b))


# ------------------------------------------------------------------ files
def read_tsv(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE))


def write_tsv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("\t".join(fields) + "\n")
        for r in sorted(rows, key=lambda r: r["id"]):
            fh.write("\t".join(re.sub(r"[\t\r\n]+", " ", str(r.get(f, ""))) for f in fields) + "\n")


def hand_rows(path):
    out = {}
    for r in csv.reader(open(path, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
        if r and r[0] and not r[0].startswith("#"):
            r = [x.strip() for x in r] + [""] * 7
            out[r[0]] = dict(zip(("id", "place", "precision", "unc", "flags", "country", "note"), r))
    return out


def by_hand(h, text, gaz):
    """A row set after reading the record: the same rounding and privacy rules hold."""
    if h["place"] in NO_PIN:
        return None, {"id": h["id"], "reason": h["place"], "source": "by hand", "place_text": text, "note": h["note"]}
    if h["precision"] not in PRECISIONS:
        raise SystemExit(f"{h['id']}: precision must be one of {', '.join(PRECISIONS)}")
    row = None
    if "," in h["place"]:
        lat, lon = map(float, h["place"].split(","))
        if not h["country"]:
            raise SystemExit(f"{h['id']}: a coordinate set by hand needs a country or '{SEA_NAME}'")
    else:
        row = gaz.by_id.get(h["place"])
        if not row:
            raise SystemExit(f"{h['id']}: GeoNames id {h['place']} is not in the gazetteer files")
        lat, lon = row["lat"], row["lon"]
    return out_row(h["id"], lat, lon, h["precision"], h["unc"] or UNCERTAINTY[h["precision"]], "by hand", text, row, gaz,
                   [f for f in [h["flags"]] if f], country=h["country"], note=h["note"]), None


def run(records, gaz_folder, places, unplaced, kind="events", coords=None, hand=None, refresh=False, prefix=None):
    """Returns (rows, listed, stats). `records`: loaded records of one kind; rows of other kinds are kept as they are."""
    coords, hand = coords or {}, hand or {}
    ids = {r["id"] for r in records}
    prefix = prefix or ("evt-",)
    other = [r for r in places if kind == "reports" and r["id"].startswith("evt-")
             or kind == "events" and not r["id"].startswith(prefix)]
    other_un = [r for r in unplaced if kind == "reports" and r["id"].startswith("evt-")
                or kind == "events" and not r["id"].startswith(prefix)]
    old = {r["id"]: ("p", r) for r in places if r["id"] in ids}
    old.update({r["id"]: ("u", r) for r in unplaced if r["id"] in ids})
    todo, rows, listed, changed = [], list(other), list(other_un), []
    for rec in records:
        t = texts_of(rec, kind)
        text = re.sub(r"\s+", " ", t[0]).strip() if t else ""
        o = old.get(rec["id"])
        if rec["id"] in hand or not o:
            todo.append(rec)
        elif o[1]["source"] == "by hand":
            (rows if o[0] == "p" else listed).append(o[1])
            if o[1]["place_text"] != text:
                changed.append(rec["id"])
        elif refresh or o[1]["place_text"] not in [re.sub(r"\s+", " ", x).strip() for x in t] + ([""] if not t else []):
            todo.append(rec)
        else:
            (rows if o[0] == "p" else listed).append(o[1])
    if todo:
        def want(g):
            return set().union({norm(n) for n in g.admin_name.values()}, set(g.countries),
                               *[wanted(parse(t, g)) for rec in todo for t in texts_of(rec, kind)])
        gaz = Gazetteer().load(gaz_folder, want, [h["place"] for h in hand.values() if h["place"].isdigit()])
        for rec in todo:
            if rec["id"] in hand:
                t = texts_of(rec, kind)
                p, u = by_hand(hand[rec["id"]], re.sub(r"\s+", " ", t[0]).strip() if t else "", gaz)
            else:
                p, u = place(rec, gaz, kind, coords.get(rec["id"]) or ())
            rows.append(p) if p else listed.append(u)
    return rows, listed, {"new": len(todo), "kept": len(records) - len(todo), "changed": changed}


def load(data, kind):
    import yaml
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

    def one(p):
        with open(p, encoding="utf-8") as fh:
            return yaml.load(fh, loader)
    if kind == "reports":
        recs = [one(p) for p in glob.glob(os.path.join(data, "reports", "**", "*.yaml"), recursive=True)]
        return recs, {r["id"]: report_coords([r]) for r in recs}
    recs = [one(p) for p in glob.glob(os.path.join(data, "events", "**", "*.yaml"), recursive=True)]
    need = {m for r in recs for m in (r.get("members") or {}).get("reports") or []}
    safe = {re.sub(r"[^A-Za-z0-9._-]", "-", m): m for m in need}
    reps = {}
    for p in glob.glob(os.path.join(data, "reports", "**", "*.yaml"), recursive=True):
        if re.sub(r"[^A-Za-z0-9._-]", "-", os.path.basename(p)[:-5]) in safe:
            r = one(p)
            reps[r["id"]] = r
    return recs, {r["id"]: report_coords([reps[m] for m in (r.get("members") or {}).get("reports") or [] if m in reps])
                  for r in recs}


def report_coords(reports):
    return [(loc["lat"], loc["lon"], loc.get("precision")) for loc in ((r.get("location") or {}) for r in reports)
            if loc.get("lat") is not None and loc.get("lon") is not None]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, help="the records' data folder")
    ap.add_argument("--gazetteer", required=True, help="folder with the GeoNames files")
    ap.add_argument("--records", choices=("events", "reports"), default="events")
    ap.add_argument("--out", default=MAP_DIR)
    ap.add_argument("--by-hand", help="tab-separated rows set after reading the record")
    ap.add_argument("--refresh", action="store_true", help="match every row again that was not set by hand")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    recs, coords = load(a.data, a.records)
    fp, fu = os.path.join(a.out, "places.tsv"), os.path.join(a.out, "unplaced.tsv")
    rows, listed, st = run(recs, a.gazetteer, read_tsv(fp), read_tsv(fu), a.records, coords,
                           hand_rows(a.by_hand) if a.by_hand else None, a.refresh)
    print(f"{len(rows)} with a pin, {len(listed)} without; {st['new']} matched now, {st['kept']} kept")
    for rid in st["changed"]:
        print(f"set by hand, but its place text has changed: {rid}")
    if not a.dry_run:
        write_tsv(fp, FIELDS, rows)
        write_tsv(fu, LIST_FIELDS, listed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
