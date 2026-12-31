#!/usr/bin/env python3
"""The map's table of places: one coordinate per record, from the record's own words (docs/map.md).

  python -m xenograph_library.site.geocode --data <repo>/data --gazetteer <folder> [--records events|reports]
         [--by-hand FILE] [--refresh] [--dry-run]

Reads the records, writes site/map/places.tsv (records with a pin) and site/map/unplaced.tsv (records without one, each
with the reason); with --records reports the tables are report-places.tsv and report-unplaced.tsv, so the rows of the
full cases are never touched. It never changes a record. <folder> holds files of the GeoNames dump, unpacked or as .zip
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
  6. Witness reports (--records reports): the files of a national archive are read inside its country unless the text names
     another; a named county or province must hold the place; a place in a former country must be the only one of its
     name in all of today's countries; a record whose sources disagree about the place, a flight, a sea area, a bare
     coordinate, or names far apart get no pin; a farm or ranch is never a place. A stretch ("between A and B", "the road
     from A to B") has a pin only if both ends are found, as an area as wide as the stretch, or if the text names a place
     before it. A place of under 500 people gives way when a town of 5,000 or more in that state has almost its name. A
     name read in a country must lie in the province or on the island the same text names. The width of a county or
     state is that of the towns in it; one that reaches more than 250 miles from its middle gets no pin.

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


_LETTERS = str.maketrans({"\u0142": "l", "\u0141": "L", "\u00f8": "o", "\u00d8": "O", "\u00e6": "ae", "\u00c6": "AE",
                          "\u00df": "ss", "\u0111": "d", "\u0110": "D"})


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").replace("\u2019", "'").translate(_LETTERS)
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
        self.towns = defaultdict(list)   # "CC.A1" -> [(normalised name, lat, lon, population, a2)], all of cities500
        self.whole = set()               # the countries whose own file is there, with their small places
        self._counties = self._grid = self.areas = None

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

    def add_town(self, name, lat, lon, pop, a1, a2):
        self.towns[a1].append((norm(name), lat, lon, pop, a2))

    def counties(self, cc, k):
        """The counties or provinces of this name in a country: ["CC.A1.A2"]."""
        if self._counties is None:
            self._counties = defaultdict(list)
            for (a1, n), a2 in self.county.items():
                self._counties[(a1[:2], n)].append(f"{a1}.{a2}")
        return self._counties.get((cc, k), [])

    def reach(self, row, a1, a2=None):
        """Miles from a county's or state's middle to the farthest town in it, or None when it has no town."""
        d = [miles((row["lat"], row["lon"]), t[1:3]) for a in ([a1] if "." in a1 else [k for k in self.towns if k[:2] == a1])
             for t in self.towns.get(a, ()) if a2 is None or t[4] == a2]
        return max(d) if d else None

    def _around(self, lat, lon, cells):
        """[(miles, country)] of the towns within so many whole degrees."""
        if self._grid is None:
            self._grid = defaultdict(list)
            for a1, ts in self.towns.items():
                for t in ts:
                    self._grid[(math.floor(t[1]), math.floor(t[2]))].append((t[1], t[2], a1[:2]))
        y, x = math.floor(lat), math.floor(lon)
        wide = math.ceil(cells / max(0.2, math.cos(math.radians(lat))))
        return [(miles((lat, lon), t[:2]), t[2]) for i in range(y - cells, y + cells + 1) for j in range(x - wide, x + wide + 1)
                for t in self._grid.get((i, (j + 180) % 360 - 180), ())]

    def near_country(self, lat, lon, cc):
        """Is there a town of this country within 150 miles?"""
        return any(c == cc and d <= 150 for d, c in self._around(lat, lon, 3))

    def country_at(self, lat, lon):
        """The country of the five nearest towns, when they lie within 60 miles and all in one country, or None."""
        near = sorted(self._around(lat, lon, 1))[:5]
        return near[0][1] if len(near) == 5 and near[-1][0] <= 60 and len({c for _d, c in near}) == 1 else None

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
        for rows, towns in found:
            for row, keys in rows:
                self.add(row, keys)
            for t in towns:
                self.add_town(*t)
        self.whole = {k for k in stems if len(k) == 2}
        return self


def scan(args):
    """([(row, name keys)], towns) of one GeoNames file: the rows whose name or id is wanted; every town of cities500."""
    folder, fn, names, want_ids = args
    wide, out, towns = fn.startswith("cities"), [], []
    for r in _lines(folder, fn):
        if len(r) < 15:
            continue
        fc, code = r[6], r[7]
        if wide:
            towns.append((r[1], float(r[4]), float(r[5]), int(r[14] or 0), f"{r[8]}.{r[10]}", r[11]))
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
    return out, towns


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
        return COUNTRY_ALIASES[k] or gaz.countries.get(k)  # (a former country: only in the reports' own names)
    if k in ADMIN_ALIASES:
        return ADMIN_ALIASES[k]
    for c in OPEN_ADMIN:                                   # "Georgia" alone is the state; so it is in these records
        if (c, k) in gaz.admin1 and c != "GB":
            return gaz.admin1[(c, k)]
    if k in gaz.countries:
        return gaz.countries[k]
    ab = re.sub(r"[\s.]", "", raw).lower()
    if ab in PL.US_ABBR and (raw.isupper() or "." in raw):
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


# ------------------------------------------------------------------ the place of a witness report
# the country of a national archive's own files; it counts only where the text names no other
HOME = {"argentina-ciae": "AR", "australia-naa": "AU", "brazil": "BR", "canada": "CA", "chile-sefaa": "CL",
        "denmark": "DK", "italy": "IT", "nzdf": "NZ", "spain": "ES"}
CODES = {"CA": {"AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick", "NL": "Newfoundland",
                "NF": "Newfoundland", "NS": "Nova Scotia", "NT": "Northwest Territories", "NWT": "Northwest Territories",
                "NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "PEI": "Prince Edward Island",
                "QC": "Quebec", "PQ": "Quebec", "SK": "Saskatchewan", "YT": "Yukon", "YK": "Yukon"},
         "AU": {"ACT": "Australian Capital Territory", "NSW": "New South Wales", "NT": "Northern Territory",
                "QLD": "Queensland", "SA": "South Australia", "TAS": "Tasmania", "VIC": "Victoria",
                "WA": "Western Australia"},
         "BR": {"AC": "Acre", "AL": "Alagoas", "AP": "Amapa", "AM": "Amazonas", "BA": "Bahia", "CE": "Ceara",
                "DF": "Federal District", "ES": "Espirito Santo", "GO": "Goias", "MA": "Maranhao", "MT": "Mato Grosso",
                "MS": "Mato Grosso do Sul", "MG": "Minas Gerais", "PA": "Para", "PB": "Paraiba", "PR": "Parana",
                "PE": "Pernambuco", "PI": "Piaui", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
                "RS": "Rio Grande do Sul", "RO": "Rondonia", "RR": "Roraima", "SC": "Santa Catarina", "SP": "Sao Paulo",
                "SE": "Sergipe", "TO": "Tocantins"}}
IT_OLD = {"PS": "PU", "FO": "FC"}                          # province codes that were renamed, not divided
# former countries: a name counts only if it fits one place in all of today's countries together
FORMER = {"*YU": ("BA", "HR", "ME", "MK", "RS", "SI", "XK"), "*CS": ("CZ", "SK"), "*KO": ("KR", "KP"),
          "*IC": ("KH", "LA", "VN"), "*NG": ("PG", "ID"),
          "*SU": ("AM", "AZ", "BY", "EE", "GE", "KG", "KZ", "LT", "LV", "MD", "RU", "TJ", "TM", "UA", "UZ")}
REPORT_NAMES = {"ussr": "*SU", "u s s r": "*SU", "soviet union": "*SU", "yugoslavia": "*YU", "czechoslovakia": "*CS",
                "korea": "*KO", "indochina": "*IC", "french indochina": "*IC", "indo china": "*IC", "new guinea": "*NG",
                "netherlands": "NL", "viet nam": "VN", "south vietnam": "VN", "north vietnam": "VN", "formosa": "TW",
                "philippine islands": "PH", "phillipines": "PH", "philipines": "PH", "phillippines": "PH",
                "uraguay": "UY", "lybia": "LY", "persia": "IR", "siam": "TH", "ceylon": "LK", "malaya": "MY", "eire": "IE",
                "republic of ireland": "IE", "belgian congo": "CD", "fiji islands": "FJ", "bahama islands": "BS",
                "png": "PG", "papua": "PG", "okinawa": "JP.47", "azores": "PT.23", "azores islands": "PT.23",
                "sicily": "IT.15", "canary islands": "ES.53", "hawaiian islands": "US.HI", "louisana": "US.LA",
                "nfndld": "CA.05", "nfld": "CA.05", "novo scotia": "CA.07",
                # Spanish names in the files of the Spanish-speaking archives
                "brasil": "BR", "espana": "ES", "italia": "IT", "estados unidos": "US", "republica argentina": "AR",
                "alemania": "DE", "francia": "FR", "inglaterra": "GB.ENG"}
# read only after a town: "Bogota, Columbia", "Goose Bay, NF"; alone they mean something else
AFTER_TOWN = {"columbia": "Colombia", "nf": "Newfoundland", "bc": "British Columbia", "ont": "Ontario", "que": "Quebec",
              "alta": "Alberta", "sask": "Saskatchewan", "ns": "Nova Scotia", "kas": "Kansas", "pr": "Puerto Rico",
              "nmexico": "New Mexico", "njersey": "New Jersey", "nyork": "New York", "ncarolina": "North Carolina",
              "scarolina": "South Carolina", "ndakota": "North Dakota", "sdakota": "South Dakota",
              "wvirginia": "West Virginia", "nhampshire": "New Hampshire", "nhamp": "New Hampshire"}
CL_REGIONS = {"metropolitana": "CL.12", "santiago": "CL.12", "o higgins": "CL.08", "ohiggins": "CL.08", "maule": "CL.11",
              "los lagos": "CL.14", "coquimbo": "CL.07", "magallanes": "CL.10", "arica y parinacota": "CL.16",
              "los rios": "CL.17"}
_NOT_STATED = re.compile(r"^(?:n/?a|none|unknown|\?+|universe|general interest|\[name\]|(?:place |location )?not (?:stated|"
                         r"given|known)|no location)?$", re.I)
_SPACE_TEXT = re.compile(r"\b(?:orbit|space shuttle|skylab|space station|STS-\d+|(?:gemini|apollo|soyuz|salyut)\s+[\dIVX]+)\b",
                         re.I)
# what the text says about the view, the way or the paper is not where the report comes from
_DETAIL = re.compile(r"^(?:also |as |and |then |later |the )*(?:seen|observed|viewed|looking|facing|travell?ing|driving|driven|"
                     r"flying|heading|moving|bound|towards?|objects?|lights?|with|wired?|bearing|on the way|card|wire|"
                     r"reported|reporting|sighted|visible|witness(?:es)?|ending)\b", re.I)
_FLIGHT = re.compile(r"\b(?:in flight|en route|airway|air route|radial|rdl|(?-i:FIR|fix [A-Z]{3,}))\b", re.I)
_COORD = re.compile(r"\b\d{1,4}(?:[. ]\d+)?\s*[NS]\b[\s,/-]*\d{1,5}(?:[. ]\d+)?\s*[EW]\b", re.I)
# "a residential area of Redlands", "bus stop at Sant Adria": a description, then the name
_DESCRIBED = re.compile(r"^(?:in |on |at )?(?:(?:the |a |an )?(?:(?:rural |urban |residential )?(?:zone|area|sector|municipality)|"
                        r"vicinity|outskirts|suburbs?|city|town|village) of (?:the )?|[a-z][^,]*?\b(?:at|in|near) (?:the )?"
                        r"(?=[A-Z\u00c0-\u00dd]))")
_COMMON = re.compile(r"^(?:the\s+)?(?:village|town|city|highways?|road|base|airports?|lake|river|island|beach|school|home|route|street|bridge|"
                     r"farm|ranch|field|hospital|church|house|residence|hotel|motel|park|station|tower|radar|plant|mill|mine|camp|"
                     r"valley|mountains?|hills?|coast|border|railway|freeway|interstate|junction|area|sector|zone|flight|centre|"
                     r"center|downtown|suburb|outside|near|over|seen|cottage|cabin|observer|witness|desert|forest|harbou?r|port|"
                     r"bay|sea|ocean|sky|north|south|east|west|central|northern|southern|eastern|western)$", re.I)
_ROAD_OFF = re.compile(r"\boff\s+(?:the\s+)?(?:[\w.'-]+\s+){0,4}(?:road|highway|hwy|street|avenue|route|trail)\b", re.I)
_UNIT = re.compile(r"\b(?:miles?|mi|km|kms|kilomet(?:er|re)s?|nm)\b", re.I)
_KM = re.compile(r"\b(\d{1,4})\s*(?:km|kms|kilomet(?:er|re)s?)\b", re.I)
_COMPASS = {"N": "north", "S": "south", "E": "east", "W": "west", "NE": "northeast", "NW": "northwest", "SE": "southeast",
            "SW": "southwest"}
_SITE_NAME = re.compile(r"\b(?:airport|airfield|aerodrome|airstrip|air|afb|nas|raf|raaf|cfb|field|base|fort|camp|station)\b")
_FARM = re.compile(r"^(?:fazenda|sitio|chacara|chacra|estancia|finca|fundo|hacienda|rancho|cortijo|cascina|masseria)\b|"
                   r"\b(?:farm|ranch|homestead|station)$")


# a stretch: "between A and B", "the road from A to B", "A to B", "the A-B road"
_CAP = r"(?:the\s+)?([A-Z\u00c0-\u00dd][\w.'\u2019]*(?:[ -](?:[A-Z\u00c0-\u00dd][\w.'\u2019]*|d[aeo]s?|del|la|las|los|du|of)){0,4}?" \
       r"(?:,\s*[A-Z][A-Za-z. ]{1,14}(?=,?\s+(?:and|&)))?)"
_CAP_END = r"(?:the\s+)?([A-Z\u00c0-\u00dd][\w.'\u2019]*(?:[ -](?:[A-Z\u00c0-\u00dd][\w.'\u2019]*|d[aeo]s?|del|la|las|los|du|of)){0,4})"
_STRETCH = (re.compile(r"\b(?:[Bb]etween|[Ee]ntre(?!\s+R[i\u00ed]os)|[Mm]ellem)\s+" + _CAP + r",?\s+(?:and|&|y|e|og)\s+" + _CAP_END),
            re.compile(r"\b(?:from\s+)?" + _CAP + r"\s+to\s+" + _CAP_END),
            re.compile(r"\b" + _CAP.replace("[ -]", "[ ]") + r"\s*[-\u2013]\s*" + _CAP_END.replace("[ -]", "[ ]").replace("{0,4}", "{0,3}?") +
                       r"\s+(?:[Rr]oad|[Hh]ighway|[Hh]wy|[Rr]ailway|[Rr]un|[Ll]ine)\b"))
_BETWEEN = re.compile(r"\b(?:between|entre|mellem)\s+(?:the\s+|a\s+|el\s+|la\s+)?[a-z]", re.I)


def _stretch(text, home, gaz):
    """(the words before the stretch, [end, end], the state or country after it) or None."""
    for rx in _STRETCH:
        m = rx.search(text)
        if m and not (rx is not _STRETCH[0] and admin_of(m.group(1), gaz)):
            tail = []
            for p in [p.strip(" .") for p in re.split("[;,]", text[m.end():])][1:]:
                full = _state_names("x, " + p).split(", ")[-1]
                if p and (admin_of(full, gaz) or p.upper() in CODES.get(home, {}) or home and _province(p, home, gaz, True)):
                    tail.append(p)
            before = re.sub(r"\b(?:on|along|at|near|the|road|highway|and|in)\s*$", "", text[:m.start()].strip(" ,;")).strip(" ,;")
            return before, [m.group(1), m.group(2)], tail
    return None


def report_segs(rec, gaz):
    """The pieces of a witness report's place as `parse` gives them, or a reason (from NO_PIN) and a note. For a stretch
    the pieces are those of the words before it, and the first holds the pieces of each end (`ends`)."""
    loc = rec.get("location") or {}
    raw = re.sub(r"\s+", " ", str(loc.get("as_written") or "")).strip()
    if loc.get("status") == "conflicting":
        return "sources disagree", "the sources give different places"
    if loc.get("status") in ("unknown", "not_stated", "redacted") or _NOT_STATED.match(raw):
        return "no place named", ""
    if _SPACE_TEXT.search(raw):
        return "not on Earth", ""
    text = raw
    while re.search(r"\([^()]*\)", text):
        text = re.sub(r"\s*\([^()]*\)", " ", text)
    text = re.sub(r"\b([NS]?[NSEW])\.? of\b", lambda m: _COMPASS.get(m.group(1), m.group(1)) + " of", text)
    text = re.sub(r"\s+", " ", text).replace(" ,", ",").strip(" ,")
    text = re.sub(r",\s*County\b", " County", text)      # "Pecos, County, Texas"
    text = re.sub(r"\s*/\s*(?=[A-Z][A-Za-z. ]+,)", "; ", text)     # "Portland, Oregon/Sacramento, Calif"
    text = re.sub(r"^([^:;]*,[^:;]*):\s", r"\1; ", text)    # "Mendoza, Argentina: between ..."
    home = HOME.get(rec.get("source"))
    way = _stretch(text, home, gaz)
    if way:
        before, ends, tail = way
        raw = text                                         # (without the brackets)
        segs = _read_segs(raw, ", ".join([before] + tail), home, gaz) if re.search(r"[A-Z\u00c0-\u00dd]", before) else []
        ends = [_read_segs(raw, ", ".join([e] + tail), home, gaz) for e in ends]
        if not segs or not segs[0]["admin"]:
            segs = [dict(_empty(), admin=next((g["admin"] for e in ends for g in e if g["admin"]), None))]
        segs[0]["ends"] = ends
        return segs, ""
    segs = _read_segs(raw, text, home, gaz)
    if segs and _BETWEEN.match(text):
        segs[0]["ends"] = [[], []]                         # "between the hamlet and the lake, ...": no names to go by
    return segs, ""


def _read_segs(raw, text, home, gaz):
    segs = _home_segs(raw, text, home, gaz) if home else parse(_state_names(re.sub(r"\bAB\b", "Air Base", text), gaz), gaz)
    grams = _capitals(raw)
    fine = {g["admin"] for g in segs if "." in (g["admin"] or "")}
    for g in segs:
        if home in CODES and g["admin"] == home and len(fine) == 1:
            g["admin"], g["lent"] = min(fine), True        # "Muskrat Lake, near Nipigon; also Drift Lake, ON"
        for i in range(len(g["parts"]) - 1):               # "Fall River,Mills, California"
            a, b = g["parts"][i], g["parts"][i + 1]
            if len(a) == len(b) == 1 and len((a[0][0] + b[0][0]).split()) < 4 and any(
                    r["a1"] == g["admin"] and r["fc"] == "P" for r in gaz.rows.get(norm(a[0][0] + " " + b[0][0]), ())):
                g["parts"][i:i + 2] = [[(a[0][0] + " " + b[0][0], a[0][1])]]
                break
        g["report"], g["raw"], g["grams"] = True, raw, grams
        g["miles"] = max([g["miles"]] + [round(int(x) * 0.62) for x in _KM.findall(text)])
        names = [[(q, n) for q, n in ps if re.match(r"(?:[a-z]+\s+){0,2}[A-Z]", fold(q)) and not _COMMON.match(q)]
                 for ps in g["parts"]]
        dropped = any(ps and len(ps) < len(old) for ps, old in zip(names, g["parts"]))
        g["parts"] = [ps for ps in names if ps] or g["parts"]
        g["mixed"] = next((q for ps in g["parts"] for q, _n in ps if _two_states(q, g["admin"], gaz)), "")
        g["several"] = bool(re.search(r"\b(?:other|several|various) (?:places|towns|locations|sites)\b", text, re.I)) or dropped
        if _UNIT.search(text):
            g["parts"] = [[(q, True) for q, _n in ps] for ps in g["parts"]]
        g["off"] = bool(_OFF.search(_ROAD_OFF.sub("", text)) or _SEA.search(text) or _FLIGHT.search(text) or _COORD.search(text)
                        or _SEA_ONLY.search(text))
    return segs


_SEA_ONLY = re.compile(r"\b(?:balearic|cantabrian|tasman|irish|ligurian|tyrrhenian|adriatic|ionian|bering|beaufort|coral|timor|"
                       r"norwegian|barents|celtic|philippine|java)\s+sea\b|\bmar\s+(?:cantabrico|mediterraneo|argentino|de chile)\b", re.I)


def _capitals(raw):
    """Every run of up to four words in a text that starts with a capital, as keys."""
    w = re.findall(r"[^\s,;:()\"/]+", raw)
    return {norm(" ".join(w[i:j])) for i in range(len(w)) if re.match(r"[A-Z\u00c0-\u00dd]", w[i])
            for j in range(i + 1, min(len(w), i + 4) + 1)}


def _two_states(q, admin, gaz):
    """"New York Haddenfield" beside New Jersey, "Chariton Iowa" beside Minnesota: two places run together."""
    w = q.split()
    if not admin or "." not in admin or len(w) < 2:
        return False
    for i in range(1, len(w)):
        for piece in (" ".join(w[:i]), " ".join(w[i:])):
            a = gaz.admin1.get((admin[:2], norm(piece)))
            if a and a != admin and len(piece) > 3 and not any(r["a1"] == admin for r in gaz.rows.get(norm(q), ())):
                return True
    return False


def _pieces(seg):
    """The comma-separated parts of a piece of text without those that tell of the view or the way."""
    parts = [p.strip(" .") if len(p.strip(" .")) > 3 else p.strip() for p in seg.split(",") if p.strip(" .")]
    if parts:
        parts[0] = re.sub(r"^(?:seen|observed|viewed)\s+(?:from|at|over|near)\s+", "", parts[0], flags=re.I)
    return [p if _UNIT.search(p) else _DESCRIBED.sub("near ", p) for p in parts if not _DETAIL.match(p)]


_NOT_BEFORE = {"new", "north", "south", "east", "west", "northern", "southern", "eastern", "western", "central", "lake", "fort", "port",
               "mount", "gulf", "camp", "of", "the", "in", "over", "near", "from", "to", "and", "n", "s", "e", "w", "northeast",
               "northwest", "southeast", "southwest", "northeastern", "northwestern", "southeastern", "southwestern", "sea",
               "cape", "bay", "for", "at", "around", "mt", "ft", "st", "point", "british", "american", "uss", "hms"}


def _state_names(text, gaz=None):
    """The text with the states, provinces and countries written out: "Lubbock, Tex", "Minot, N Dakota", "Ontario Canada",
    "Belleview Florida"."""
    out = []
    for seg in text.split(";"):
        parts = _pieces(re.sub(r"\b(\w+) (Canada|USA|U\.S\.A\.)$", r"\1, \2", seg.strip(" .") if seg.strip().endswith("..")
                               else seg.strip()))
        for i in range(1, len(parts)):
            key = re.sub(r"[\s.]", "", _TAIL.sub("", parts[i])).lower()
            last = i == len(parts) - 1 or norm(parts[i + 1]) in ("usa", "us", "united states", "canada")
            if last and parts[i][:1].isupper() and len(parts[i]) <= 12:
                parts[i] = AFTER_TOWN.get(key) or PL.US_ABBR.get(key) or parts[i]
            elif parts[i][:1].isupper() and len(parts[i]) <= 6:       # "Newton, Miss, Lake Charles, La."
                parts[i] = PL.US_ABBR.get(key) or parts[i]
        if gaz and parts and not any(admin_of(p, gaz) for p in parts):
            w = parts[-1].split()
            for n in (2, 1):
                name = " ".join(w[-n:])
                if len(w) > n and len(name) > 4 and w[0][:1].isupper() and w[-n - 1].lower().strip(".") not in _NOT_BEFORE \
                        and w[-n - 1][:1].isupper() and name[:1].isupper() and admin_of(name, gaz):
                    parts[-1:] = [" ".join(w[:-n]), name]
                    break
        out.append(", ".join(parts))
    return "; ".join(s for s in out if s)


def _home_segs(raw, text, home, gaz):
    """A place in a national archive's file: its own province codes and names, and its country where no other is named."""
    a2 = None
    inside = [re.sub(r",\s*[A-Z]{2}$", "", x.strip()) for x in re.findall(r"\(([^()]*)\)", raw)]
    inside = [x for x in inside if re.match(r"^[A-Z\u00c0-\u00dd][\w'\u2019-]+(?: (?:d[aeo]s? )?[A-Z\u00c0-\u00dd][\w'-]+){0,3}$", x)]
    if home == "AR":
        for a, b in ((r"\bBs\.?\s*(?:As|Aires)\b\.?", "Buenos Aires"), (r"\bSgo\.?\s+del?\b", "Santiago del"),
                     (r"\bCBA\b\.?", "Cordoba"), (r"\bC\.?A\.?B\.?A\b\.?", "Ciudad de Buenos Aires"),
                     (r"\s+-\s+", ", "), (r";", ","), (r",?\s*\b(?:Pcia|Prov|Provincia)\b\.?\s*(?:de(?:l)?\s+)?", ", province "),
                     (r"\bCiudad (?:Aut[o\u00f3]noma )?de\s+", "")):
            text = re.sub(a, b, text, flags=re.I)
    if home == "IT":
        m = re.search(r"\(([A-Z]{2})\)\s*$", raw)
        a2 = IT_OLD.get(m.group(1), m.group(1)) if m else None
    out = []
    for seg in text.split(";"):
        parts, admin = _pieces(seg), None
        if not parts:
            continue
        m = re.match(r"^(?:(.*\S)\s+)?([A-Z]{2,3}|[A-Z][a-z]{2})\.?$", parts[-1])
        code = CODES.get(home, {}).get(m.group(2).upper()) if m else None
        if code:
            admin = ADMIN_ALIASES.get(norm(code)) or gaz.admin1.get((home, norm(code)))
            parts = parts[:-1] + ([m.group(1)] if m.group(1) else [])
        elif a2:
            admin = next((a1 for (a1, _n), c in gaz.county.items() if c == a2 and a1.startswith("IT.")), None)
            if not admin:
                out.append(dict(_empty(), admin="IT", parts=[[(text, False)]], a2=a2))
                continue
        else:
            last = re.sub(r"^.*\ben\s+(?=[A-Z\u00c0-\u00dd]\w+$)", "", parts[-1])
            abroad = _abroad(last, home, gaz)
            if abroad:                                     # another country is named: read as any other text
                out += parse(", ".join(parts[:-1] + [last]), gaz)
                continue
            admin = _province(parts[-1], home, gaz, len(parts) > 1)
            if admin or norm(parts[-1]) in (norm(gaz.country_name.get(home, "")), "province"):
                parts = parts[:-1]
        parts = [_spanish(p) if home in ("CL", "AR", "ES") else p for p in parts]
        if home == "DK":
            parts = [re.sub(r"\s+(?:[NSV]|N[V\u00d8]|S[V\u00d8]|K|C)$", "", re.sub(r"^\d{4}\s+", "", p)) for p in parts]
        parts += [x for x in inside if home == "BR" and len(x) > 2 or home == "ES" and not _province(x, home, gaz, True)]
        for x in inside:
            if home in ("ES", "NZ") and not admin:
                admin = _province(re.sub(r" province$", "", x, flags=re.I), home, gaz, True)
        g = _segment(seg, admin or home, parts)
        out += [dict(x, a2=a2) for x in g]
    return out


def _empty():
    return {"admin": None, "county": None, "counties": 0, "parts": [], "off": False, "water": False, "miles": 0}


def _spanish(p):
    """"un sector de la ciudad de Los Vilos" -> "near Los Vilos"; "comuna de Macul" -> "Macul"."""
    m = re.match(r"^(.*?)\b(?:comuna|ciudad|localidad|pueblo|balneario|puerto)\s+de\s+(.+)$", p, re.I)
    return p if not m else ("near " if m.group(1).strip() else "") + m.group(2)


def _abroad(part, home, gaz):
    k = norm(part)
    c = COUNTRY_ALIASES.get(k) or REPORT_NAMES.get(k) or gaz.countries.get(k)
    return c if c and c[:2] != home else None


def _province(part, home, gaz, after_town):
    """'CC.A1' for the last part of a place in a national file: "Región de Coquimbo", "province Mendoza", "Canterbury"."""
    k = norm(part)
    m = re.match(r"^(?:.*\bregion(?: (?:de la|del|de))? |province )(.+)$", k)
    if not (m or after_town):
        return None
    k = m.group(1) if m else k
    if home == "CL":
        k = re.sub(r"^(?:la|el|de|del) ", "", k)
        k = "metropolitana" if k.startswith("metropolitana") else "magallanes" if k.startswith("magallanes") else \
            "ohiggins" if k.endswith("higgins") else k
        if k in CL_REGIONS:
            return CL_REGIONS[k]
    return gaz.admin1.get((home, k)) or gaz.admin1.get((home, k + " region")) or gaz.admin1.get((home, k + " district"))


def variants(q, report=False):
    """The readings of a name, the full one first: "Rural Hall", "Northwest Baltimore" -> "Baltimore", "A near B" -> "A",
    then "B" (near). In a report "South Brighton" is never read as Brighton."""
    out = [(q, False)]
    s = q
    while _LEAD.match(s) and len(s.split()) > 1 and not (report and re.match(r"(?:north|south|east|west)", s, re.I)):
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
        s |= g.get("grams") or set()
        for e in g.get("ends") or ():
            s |= wanted(e)
    return s


# ------------------------------------------------------------------ matching
def decide(cands, least=500):
    """(row, None) when one place is meant, (None, 'ambiguous') when several fit. least: the population from which size may
    decide; None: never."""
    top = sorted(cands, key=lambda r: (-r["pop"], int(r["id"])))
    if len(top) == 1 or all(miles((top[0]["lat"], top[0]["lon"]), (r["lat"], r["lon"])) <= 8 for r in top[1:]):
        return top[0], None
    far = [r for r in top[1:] if miles((top[0]["lat"], top[0]["lon"]), (r["lat"], r["lon"])) > 8]
    if least and top[0]["pop"] >= least and all(r["pop"] * 10 <= top[0]["pop"] for r in far):
        return top[0], None
    return None, "ambiguous"


def lookup(name, admin, gaz, county=None, report=False, a2=None, second=False):
    """The place of this name inside a country or state: (row, kind, problem). In a report (`report`) a county or
    province that is named must hold the place, a farm or ranch is no place, and where only a country is named size decides for towns of 5,000
    or more, and a name after the first (`second`) counts only for a city of 100,000 or more."""
    k = norm(name)
    if not k or not admin or len(k) < 3 or ("." not in admin and admin_of(name, gaz)):
        return None, None, None                            # "New Mexico, United States" is never a town
    state = (admin[:2], k) in gaz.admin1     # "Para, Brazil": not a town once called so
    kinds = (("city", lambda r: r["fc"] == "P" and not r["historic"]), ("site", lambda r: r["code"] in SITE_CODES),
             ("city", lambda r: r["fc"] == "P"), ("locality", lambda r: r["code"] in ("ADM3", "ADM4")))
    wider = (("county", lambda r: r["code"] == "ADM2"), ("nature", lambda r: r["code"] in NATURE_CODES))
    order = [(k, kinds + wider), ("~" + k, kinds + wider)]
    if report:                                             # "Sudbury, ON" is Greater Sudbury, not the district
        other = not _AREA_NAME.search(k) and not any(r["code"] == "ISL" and r["cc"] == admin[:2] and (
            "." not in admin or r["a1"] == admin) for r in gaz.rows.get(k, ()))
        order = [(k, kinds)] + [("~" + k, kinds)] * other + [(k, wider)]
    if report and (admin, k) == ("US.NY", "new york"):     # "New York, New York" is the city
        state, order = False, order[1:2]
    for key, tests in [o for o in order if o[0] == k] if state else order:
        rows = [r for r in gaz.rows.get(key, ()) if (r["a1"] == admin if "." in admin
                                                     else r["cc"] in FORMER.get(admin, (admin,)))]
        a2 = a2 or (gaz.county.get((admin, norm(county))) if county and "." in admin else None)
        if report:
            rows = [r for r in rows if not (a2 and r["a2"] != a2) and not (r["fc"] == "P" and _FARM.search(norm(r["name"])))]
        for kind, test in tests:
            c = [r for r in rows if test(r)]
            if report and kind == "nature":                # ("Falconbridge, Ontario, ON": not the province as a region)
                c = [] if (admin[:2], k) in gaz.admin1 else [r for r in c if _nature_named(r, name, "." not in admin)]
            if a2 and any(r["a2"] == a2 for r in c):
                c = [r for r in c if r["a2"] == a2]
            if c:
                wide = report and ("." not in admin or admin[:3] == "GB.")
                if wide and second:                        # "Eglinton Valley, near Milford": which Milford is not said
                    c = [r for r in c if r["pop"] >= 100000]
                    if not c:
                        continue
                if wide and "." not in admin:              # only the towns of the other countries are known
                    c = [r for r in c if r["cc"] in gaz.whole or r["pop"] >= 5000 or r["fc"] != "P"]
                    if not c:
                        return None, None, None
                row, why = decide(c, 5000 if wide else 500)
                if report and row and row["fc"] == "P":
                    at = (row["lat"], row["lon"])
                    if row["code"] in ("PPLX", "PPLA4") and any(miles(at, (r["lat"], r["lon"])) > 8 for r in c):
                        return None, None, "ambiguous"     # a city's quarter does not outweigh a town by its size
                    if row["pop"] < 500 and any(miles(at, (r["lat"], r["lon"])) > 8 for r in gaz.rows.get("~" + k, ())
                                                if r["pop"] >= 5000 and (r["a1"] == admin or r["cc"] == admin)):
                        return None, None, "ambiguous"     # a hamlet of that name, and a town also known by it
                    if (row["pop"] < 500 or key[0] == "~") and _near_name(k, row, gaz):
                        return None, None, "ambiguous"     # "Newburg, New York" and Newburgh, "Palos Verdes" and its Estates
                    if key[0] == "~" and row["code"] == "PPLX":
                        kind = "locality"                  # a quarter that once had this name, or lies there
                if report and row and kind == "site" and not _SITE_NAME.search(norm(name)):
                    kind = "locality"                      # an airfield called like the town: the town is meant
                return row, kind, why
    return None, None, None


_WORDS_OF = {"BCH": "beach|praia|playa|strand|spiaggia", "PRK": "park|parque|forest", "VAL": "valley|canyon|gulch|wash|valle", "LK": "lakes?|pond|lago|laguna|lagoa|lac|sea",
             "RSV": "lake|reservoir|pond|embalse|represa|dique|laguna|lago", "BAY": "bay|harbou?r|sound|cove|inlet|baia", "CAPE": "cape|point|head|cabo|punta",
             "MT": "mount|mt|mountain|hill|peak|butte|cerro|monte|pico|morro|volcan|mont", "HLL": "mount|mt|mountain|hill|peak|butte|cerro|monte|morro"}


_NATURAL = re.compile(r"\b(?:lake|lac|lago|mountains?|mount|mt|islands?|river|creek|canyon|reservoir|bay|gulf|desert|range|peak)\b", re.I)
_AREA_NAME = re.compile(r"\b(?:valley|county|islands?|coast|area|river|mountains?|hills|desert|peninsula)\b")


def _nature_named(r, name, country_only):
    """Does the name itself say that a lake, bay or hill is meant? Where only a country is named, just islands and
    districts count: a lake or a hill of that name may be missing from the gazetteer elsewhere."""
    if country_only:
        return r["code"] in ("ISL", "ISLS", "RGN", "PEN")
    words = _WORDS_OF.get(r["code"].rstrip("S") if r["code"] in ("LKS", "MTS", "HLLS") else r["code"])
    return not words or bool(re.search(rf"\b(?:{words})\b", norm(name)))


_BESIDE = ("estates", "beach", "city", "hills", "heights", "park", "village", "township", "springs", "shores", "junction")


def _near_name(k, row, gaz):
    """Is there, more than 8 miles away in the same state, a town of 5,000 or more with almost this name: "Rancho X", "X
    Estates", another spacing, one letter more, less or different?"""
    for n, la, lo, pop, _a2 in gaz.towns.get(row["a1"], ()):
        if pop < max(5000 if row["pop"] < 500 else 1000, 0) or n == k or abs(len(n) - len(k)) > 10:
            continue
        a, b = n.replace(" ", ""), k.replace(" ", "")
        if (a == b or n == "rancho " + k or n.startswith(k + " ") and n[len(k) + 1:] in _BESIDE
                or len(b) > 5 and a[0] == b[0] and _one_apart(a, b)) and miles((row["lat"], row["lon"]), (la, lo)) > 8:
            return True
    return False


def _one_apart(a, b):
    if abs(len(a) - len(b)) > 1:
        return False
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return a[i + (len(a) >= len(b)):] == b[i + (len(b) >= len(a)):]


def _elsewhere(row, name, grams, gaz):
    """The province or island a text names although the place found (in a country only) does not lie there, or None."""
    own, bad = norm(name), None
    for n in grams:
        if n in own or own in n or len(n) < 4 or n in gaz.countries or n in COUNTRY_ALIASES or n in REPORT_NAMES:
            continue
        a1 = gaz.admin1.get((row["cc"], n)) or gaz.admin1.get((row["cc"], n + " region"))
        inside = [row["a1"] == a1] if a1 else []
        if row["cc"] in ("ES", "FR", "IT"):                # where the second level is the province people name
            inside += [f"{row['a1']}.{row['a2']}" == c for c in gaz.counties(row["cc"], n)]
        inside += [row["a2"] == r["a2"] and bool(r["a2"]) or miles((row["lat"], row["lon"]), (r["lat"], r["lon"])) <= 40
                   for r in gaz.rows.get(n, ()) if r["code"] == "ISL" and r["cc"] == row["cc"] and r["pop"] > 0]
        if inside and not any(inside):
            bad = bad or n
        elif inside:
            return None
    return bad


def area_of(admin, gaz):
    """The state's or country's own row, for a text that names nothing finer."""
    if gaz.areas is None:
        gaz.areas = {}
        for r in gaz.by_id.values():
            if r["code"] == "ADM1" or r["code"] in ("PCLI", "PCLD", "TERR"):
                gaz.areas.setdefault(r["a1"] if r["code"] == "ADM1" else r["cc"], r)
    return gaz.areas.get(admin)


def match(text, gaz, hint=None, segs=None):
    """A place text to one pin. Returns a dict (row, precision, uncertainty, flags) or {'problem': reason}. hint: the
    state the record's region names, for a title that names a town only."""
    report = segs is not None                              # the pieces of a witness report (report_segs)
    if report and segs and "ends" in segs[0]:
        return _match_stretch(text, gaz, segs)
    segs = segs if report else parse(text, gaz)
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
        several = several or g.get("several", False)
        if len(g["parts"]) > 1 and any(len(p) > 1 for p in g["parts"][1:]):      # "A, B and C"
            several = True
        for pieces in g["parts"]:
            got = []
            for nth, (name, near) in enumerate(pieces):
                if nth and report and not got and not hit and not found and re.match(r"[A-Z\u00c0-\u00dd][^\d]*$", pieces[0][0]) \
                        and not re.search(r"\b(?:road|highway|route|drive|street|avenue|harbou?r)\b", pieces[0][0], re.I):   # "near Castejon and Calamocha": the first is not found
                    return {"problem": "not found", "note": pieces[0][0], "admin": admin}
                for v, away in variants(name, report):
                    if report and (_COMMON.match(v) and (v != name or len(g["parts"]) > 1)   # "Highway near Midnapore"
                                   or pieces is not g["parts"][0] and admin[:2] in ("CA", "US")
                                   and gaz.admin1.get((admin[:2], norm(v))) == admin):
                        row = why = None                   # "Route 5, Quebec": the province, not its capital
                        continue
                    row, kind, why = lookup(v, admin, gaz, g["county"], report, g.get("a2"),
                                            away or pieces is not g["parts"][0])
                    if report and row and v != name and re.match("The [A-Z]", name) and any(
                            t[3] >= 1000 and _one_apart(t[0], norm(name)) for t in gaz.towns.get(row["a1"], ())):
                        row, why = None, "ambiguous"       # "The Dallas, Oregon": Dallas or The Dalles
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
            elif got and report and got[0][1] in ("city", "site"):   # "Orlando, Miami, Florida"; "Oak Hill, Omaha"
                a, b = hit[0][0], got[0][0]
                if miles((a["lat"], a["lon"]), (b["lat"], b["lon"])) > CHECK_MI:
                    if hit[0][1] != "site" and b["pop"] >= 10 * max(a["pop"], 50):
                        return {"problem": "ambiguous", "note": f"{a['name']} and {b['name']} are far apart", "admin": admin}
                    several = True
                    hit += got
        if report and g.get("mixed") and not (hit and norm(hit[0][0]["name"]) == norm(g["mixed"])):
            return {"problem": "ambiguous", "note": f"{g['mixed']}: two places in one", "admin": admin}
        if report and hit and ("." not in admin or admin[:3] == "GB."):
            off_at = _elsewhere(hit[0][0], hit[0][0]["name"], g.get("grams") or (), gaz)
            if off_at:
                return {"problem": "ambiguous", "note": f"{hit[0][0]['name']} is not in {off_at}", "admin": admin}
        if report and hit and admin in FORMER and len(g["parts"]) > 1 and not later and not hit[0][1] == "site":
            return {"problem": "ambiguous", "note": "more is said than a former country", "admin": admin}
        if report and hit and later:
            lost = " ".join(q for q, _n in g["parts"][0])
            if _NATURAL.search(lost) and not hit[0][2] and len(lost.split()) < 4 and lost[:1].isupper():   # "Lake Baskatong, Ottawa, Canada": the lake may be far away
                return {"problem": "not found", "note": lost, "admin": admin}
            r = hit[0][0]
            if len(norm(lost)) > 5 and not hit[0][2] and r["cc"] == "US" and any(t[3] >= 1000 and _one_apart(t[0], norm(lost)) and miles((r["lat"], r["lon"]), t[1:3]) > 25
                                           for t in gaz.towns.get(r["a1"], ())):
                return {"problem": "ambiguous", "note": f"{lost} may be a town elsewhere", "admin": admin}
            a2 = gaz.county.get((r["a1"], norm(r["name"]))) if r["cc"] == "US" and r["fc"] == "P" else None
            if a2 and a2 == r["a2"]:                       # "Idyllwild Junction, Riverside, Calif": the town or the county
                g["miles"] = max(g["miles"], 26, math.ceil((gaz.reach(r, r["a1"], a2) or 0) / 5) * 5)
        if report and not hit and g["parts"] and "." in (g["admin"] or "") and not g.get("lent") and g is segs[0] and len(segs) > 1:
            return {"problem": "not found", "note": ", ".join(q for ps in g["parts"] for q, _n in ps)[:80], "admin": admin}
        if report and not hit and g["parts"] and "." in (g["admin"] or "") and len(segs) > 1:
            several = missing = True                       # one of several places was not found
        if hit:
            away = max([g["miles"]] + [_miles_from(h[0]["name"], g.get("raw") or "") for h in hit])
            found += [h + (g["off"], away, later) for h in hit]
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
        if report and away > 100:
            return {"problem": "too wide", "note": f"{away} miles from {row['name']}", "admin": area}
        if away > 25:                                      # "about 40 miles south-west of ...": an area
            return {"row": row, "precision": "region", "unc": away, "flags": flags}
        spread = max(miles((row["lat"], row["lon"]), (f[0]["lat"], f[0]["lon"])) for f in found)
        if flags and report and spread > 150:
            return {"problem": "too wide", "note": f"places up to {spread:.0f} miles apart", "admin": area}
        if flags:
            return {"row": row, "precision": "region", "unc": int(max(50 if missing else 15, math.ceil(spread / 5) * 5)),
                    "flags": flags}
        if kind == "county":
            return _wide_area(row, gaz, "county", flags, 25) if report else {"row": row, "precision": "county", "unc": 25,
                                                                             "flags": flags}
        if kind == "nature":
            unc = _nature_miles(row) if report else 25
            if unc > 250:
                return {"problem": "too wide", "note": f"{row['name']} reaches {unc} miles from its middle", "admin": area}
            return {"row": row, "precision": "region", "unc": unc, "flags": flags}
        if later and kind == "city" and row["cc"] not in OPEN_ADMIN:   # "Varzi, Pavia, Italy": Pavia is the province
            return {"row": row, "precision": "region", "unc": 30, "flags": flags}
        p = "locality" if near or later or kind == "locality" else kind
        if near and _AWAY.search(text):                    # "west of Duluth": how far is not said
            return {"row": row, "precision": p, "unc": 25, "flags": flags}
        unc = UNCERTAINTY[p] if p != "city" else 15 if row["pop"] > 500000 else 8 if row["pop"] > 100000 else 5
        return {"row": row, "precision": p, "unc": unc, "flags": flags}
    if any(g["off"] or g["water"] for g in segs):
        return {"problem": "not found", "note": "at sea or on an air route", "admin": area}
    if county and report and not flags:
        return _wide_area(county, gaz, "county", flags, 25)
    if county:
        return {"row": county, "precision": "region" if flags else "county", "unc": 40 if flags else 25,
                "flags": flags}
    left = [q for g in segs for ps in g["parts"] for q, _n in ps]
    if len(set(admins)) > 1 and len({a for a in admins if "." in a}) > 3:
        return {"problem": "too wide", "note": f"{len(set(admins))} states or countries", "admin": area}
    if report and area and not left and (flags or "." not in area):
        return {"problem": "too wide", "note": "several states or countries" if flags else "only a country is named"}
    if area:
        return {"area": area, "left": left, "flags": flags}
    return {"problem": "not found" if left else "no place named", "note": ", ".join(left)[:80]}


def _wide_area(row, gaz, precision, flags, least):
    """A county, province or state as wide as the towns in it; more than 250 miles is too wide for a pin."""
    r = gaz.reach(row, row["a1"], row["a2"] if precision == "county" else None)
    unc = max(least, math.ceil((r or 0) / 5) * 5)
    if unc > 250:
        return {"problem": "too wide", "note": f"{row['name']} reaches {unc} miles from its middle"}
    return {"row": row, "precision": precision, "unc": unc, "flags": flags}


# miles from the middle of a large natural area to its ends, where the usual 25 would say too little
LARGE = {"long island": 65, "baffin island": 480, "ellesmere island": 260, "saint lawrence island": 50, "vancouver island": 150,
         "newfoundland": 200, "lake ontario": 100, "lake erie": 125, "lake huron": 110, "lake michigan": 160, "lake superior": 180,
         "lake champlain": 60, "lake winnipeg": 140, "hawaii": 50, "manitoulin island": 50, "san joaquin valley": 125,
         "sacramento valley": 80, "imperial valley": 40, "mojave desert": 100, "black hills": 55, "ozark mountains": 150,
         "jutland": 110, "yorkshire": 55, "tasmania": 120, "sicily": 95, "sardinia": 90, "puget sound": 50, "long island sound": 55,
         "yellowstone national park": 35, "british isles": 400, "cape cod": 35, "okefenokee swamp": 30, "nullarbor plain": 200, "bass strait": 100}


def _nature_miles(row):
    return LARGE.get(norm(row["name"]), 100 if row["code"] in ("RGN", "DSRT", "STRT", "GULF", "PLAT") else 25)


def _miles_from(name, raw):
    """The miles a text gives from this very place, also inside a bracket: "(flight 140 NM ESE of Sydney)"."""
    out = 0
    for n, unit in re.findall(r"\b(\d{1,4})\s*(miles?|mi|nm|nautical miles|kms?|kilomet(?:er|re)s?)\b[^,;()\d]{0,40}?\b(?:of|from)\s+(?:the\s+)?"
                              + re.escape(fold(name)), fold(raw), re.I):
        out = max(out, round(int(n) * (0.62 if unit.lower().startswith("k") else 1)))
    return out


def _match_stretch(text, gaz, segs):
    """A stretch between two places: the place named before it, else both ends as one area, else nothing."""
    ends, first = segs[0]["ends"], [dict(segs[0])] + segs[1:]
    del first[0]["ends"]
    none = {"problem": "not found", "note": "between two places", "admin": segs[0]["admin"]}
    if segs[0]["parts"]:
        m = match(text, gaz, segs=first)
        if m.get("row"):
            if m["precision"] in ("city", "site"):
                m.update(precision="locality", unc=max(15, m["unc"]))
            return m
    m = [match("", gaz, segs=e) if e and "ends" not in e[0] else {} for e in ends]
    if not all(x.get("row") and x["precision"] in ("city", "site", "locality") for x in m):
        return none
    a, b = m[0]["row"], m[1]["row"]
    if any(r["pop"] < 500 and any(o["pop"] >= 100000 and o["cc"] == r["cc"] for o in gaz.rows.get(norm(r["name"]), ()))
           for r in (a, b)):
        return dict(none, problem="ambiguous", note="an end shares its name with a city elsewhere")
    d = miles((a["lat"], a["lon"]), (b["lat"], b["lon"]))
    if d > 100:
        return dict(none, problem="too wide", note=f"places {d:.0f} miles apart")
    return {"row": a, "precision": "region", "unc": int(max(15, math.ceil(d / 5) * 5)), "flags": [SEVERAL]}


# ------------------------------------------------------------------ one record
def texts_of(rec, kind):
    if kind == "reports":
        t = (rec.get("location") or {}).get("as_written")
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
    if kind == "reports" and texts:
        segs, note = report_segs(rec, gaz)
        if isinstance(segs, str):
            if not coords or segs != "no place named":
                return no(segs, note)
            segs = []
        tries = [(texts[0], match(texts[0], gaz, segs=segs))]
        if not coords and segs and not any(g["admin"] for g in segs):
            return no("not found", "the text names no state, province or country")
    else:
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
    own_unc = float((rec.get("location") or {}).get("uncertainty_mi") or 0) if kind == "reports" else 0
    far = lambda p: min(miles(p, (c[0], c[1])) for c in coords)
    if best:
        t, m = best
        r = m["row"]
        away = max([int(x) for q in _MILES.findall(shown) for x in q if x] or [0])
        if t != shown and 25 < away and m["unc"] < away:       # the region gives a distance, the title only the name
            m.update(precision="region", unc=away)
        if coords and far((r["lat"], r["lon"])) > max(CHECK_MI, m["unc"], own_unc):
            return no("sources disagree", f"{r['name']} is {far((r['lat'], r['lon'])):.0f} miles from the nearest "
                                          "report coordinate")
        return out_row(rid, r["lat"], r["lon"], m["precision"], m["unc"], "GeoNames" + (", agrees with a report"
                       if coords else ""), t, r, gaz, m["flags"]), None
    if coords:
        la, lo = coords[0][:2]
        spread = max(miles((la, lo), (c[0], c[1])) for c in coords)
        fl = [SEVERAL] if spread > 25 else []
        a1 = first.get("area") or first.get("admin") or ""
        if kind == "reports" and a1[:3] == "US." and a1 not in ("US.WA", "US.AK", "US.HI") and gaz.towns.get(a1) and not (
                _SEA.search(shown) or _OFF.search(shown)) and min(miles((la, lo), t[1:3]) for t in gaz.towns[a1]) > 150:
            return no("sources disagree", f"the report's coordinate lies far from {gaz.admin_name.get(a1, a1)}")
        cc = (first.get("area") or first.get("admin") or "")[:2]
        named = (PL.countries(PL.event_places(rec)) if kind == "events" else PL.countries(PL.report_places(shown))) + [""]
        if kind == "reports" and named[0] != PL.SEA:           # the country the text names, if the point lies near it:
            cc = cc if re.match(r"[A-Z]{2}$", cc) else gaz.countries.get(norm(named[0]), "")[:2]
            at = gaz.country_at(la, lo)                        # "42.39N 42.12W (Azores)" is in no country's area, "the beach
            if not cc or (at or cc) != cc or not gaz.near_country(la, lo, cc):   # city of Venice" at 34 N 118 W not in Italy
                cc = at or ""
            named = [""]
        return out_row(rid, la, lo, "region", int(max(15, own_unc, math.ceil(spread / 5) * 5)), "report", shown, None, gaz, fl,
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
        if r and kind == "reports":
            m = _wide_area(r, gaz, "region", ar[1]["flags"], 50)
            if not m.get("row"):
                return no(m["problem"], m["note"])
            return out_row(rid, r["lat"], r["lon"], "region", m["unc"], "GeoNames", ar[0], r, gaz, ar[1]["flags"]), None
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
            if kind == "reports":
                g.countries.update({k: c for k, c in REPORT_NAMES.items() if k not in g.countries})
                read = [report_segs(rec, g)[0] for rec in todo if texts_of(rec, kind)]
                return set().union({norm(n) for n in g.admin_name.values()}, set(g.countries),
                                   *[wanted(x) for x in read if not isinstance(x, str)])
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


def _read_some(paths):
    """The parts of these report files that a place needs."""
    import yaml
    out = []
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            r = yaml.load(fh, getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        out.append({k: r[k] for k in ("id", "source", "location", "event_kind") if k in r})
    return out


def load(data, kind):
    import yaml
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

    def one(p):
        with open(p, encoding="utf-8") as fh:
            return yaml.load(fh, loader)
    if kind == "reports":
        paths = glob.glob(os.path.join(data, "reports", "**", "*.yaml"), recursive=True)
        if len(paths) > 2000:                              # many files: side by side, at most four at a time
            with concurrent.futures.ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
                recs = [r for part in pool.map(_read_some, [paths[i:i + 500] for i in range(0, len(paths), 500)]) for r in part]
        else:
            recs = _read_some(paths)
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
    fp, fu = (os.path.join(a.out, ("report-" if a.records == "reports" else "") + n) for n in ("places.tsv", "unplaced.tsv"))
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
