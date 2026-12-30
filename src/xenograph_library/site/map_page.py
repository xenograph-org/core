"""The map page (/map/), its data file (/map/cases.json) and the Google Earth file (/map/cases.kml).

Mixed into build_site.Site; build_site calls bind() first so the helpers it defines are available here. Where each case
sits comes from site/map/places.tsv and why a case has no pin from site/map/unplaced.tsv, both written by
site/geocode.py (a data repository's own site/map/ comes first when it has one). Nothing is looked up at build time.
The layout of the data file, and how it can grow to many reports, is in docs/map.md.
"""
import csv
import json
import os
import shutil
from xml.sax.saxutils import escape

plural = clip = site_file = CFG = HERE = None
SEVERAL = "several places"
TITLE_MAX = 110
TO_TOWN = ("site", "city")                 # drawn as full pins; anything wider gets an open pin
NOT_YET = "not placed yet"
# How exact a pin is, in reader words, by the table's `precision`.
EXACT = {"site": "At the airfield, base or landmark the record names",
         "city": "Somewhere in or near this town",
         "locality": "Somewhere around this place",
         "county": "Somewhere in this county or district",
         "region": "Somewhere in this area",
         "country": "Somewhere in this country"}
# Why a case has no pin: heading, in the order the page lists them.
REASONS = [("not a place", "Hearings, documents and programmes, which are not tied to one place"),
           ("not on Earth", "In space"),
           ("too wide", "The area named is too wide for one pin"),
           ("ambiguous", "The name fits more than one place"),
           ("not found", "The place named was not found in the gazetteer"),
           ("no place named", "The record names no place"),
           (NOT_YET, "Not placed yet")]
FILES = ("map.js", "map.css", "outlines.json", "maplibre-gl.js", "maplibre-gl.css", "maplibre-gl-LICENSE.txt")


def bind(**names):
    globals().update(names)


def read_table(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8", newline="") as fh:
        return {r["id"]: r for r in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)}


def exact_words(row):
    """'Somewhere in this area, within about 60 miles of the pin. The case names several places; ...'"""
    out = EXACT.get(row["precision"], EXACT["region"])
    if row.get("uncertainty_mi"):
        out += f", within about {row['uncertainty_mi']} miles of the pin"
    if SEVERAL in (row.get("flags") or ""):
        out += ". The case names several places; the pin is at the main or first one"
    return out + "."


def place_name(row):
    """The gazetteer's full name, or the record's own wording where the pin was set by hand."""
    name = clip(row.get("matched_name") or row.get("place_text") or "", 90)
    country = row.get("country") or ""
    return name if not country or country in name else f"{name}, {country}" if name else country


def columns(rows, release):
    """The data file: repeated texts are kept once and pointed at by number, one short list per case."""
    tables = {"exact": [], "places": [], "countries": []}
    seen = {k: {} for k in tables}

    def ref(table, key, value):
        if key not in seen[table]:
            seen[table][key] = len(tables[table])
            tables[table].append(value)
        return seen[table][key]
    data = [[r["path"], r["title"], r["date"], r["year"], r["end_year"], r["lat"], r["lon"],
             ref("exact", (r["exact"], r["to_town"]), [r["exact"], r["to_town"]]), ref("places", r["place"], r["place"]),
             ref("countries", r["country"], r["country"])] for r in rows]
    return {"version": 1, "release": release, "kind": "cases",
            "credit": "Coordinates: GeoNames (CC BY 4.0) and the records' own text",
            "fields": ["path", "title", "date", "year", "end_year", "lat", "lon", "exact", "place", "country"],
            **tables, "rows": data}


def kml(rows, name, base, release):
    """A plain KML file: one folder per decade, a link to each case's permanent address."""
    folders = {}
    for r in rows:
        folders.setdefault(f"{r['year'] // 10 * 10}s" if r["year"] else "Year not given", []).append(r)
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"<name>{escape(name)}: cases on the map</name>",
           f"<description>{escape(f'{len(rows)} cases, release {release}. {base}/map/ - Coordinates: GeoNames (CC BY 4.0) and the records. A pin marks a town or a wider area, never an address.')}</description>",
           '<Style id="town"><IconStyle><color>ff606b0e</color></IconStyle></Style>',
           '<Style id="area"><IconStyle><color>99cbd17f</color><scale>0.8</scale></IconStyle></Style>']
    for folder, items in folders.items():
        out.append(f"<Folder><name>{folder}</name>")
        for r in items:
            url = base + r["url"]
            text = f"{r['date']}<br>{escape(r['place'])}<br>{escape(r['exact'])}<br><a href=\"{escape(url)}\">Open the case</a>"
            out.append(f"<Placemark><name>{escape(r['title'])}</name><description>{escape(text)}</description>"
                       f"<styleUrl>#{'town' if r['to_town'] else 'area'}</styleUrl>"
                       f"<Point><coordinates>{r['lon']},{r['lat']}</coordinates></Point></Placemark>")
        out.append("</Folder>")
    return "\n".join(out) + "\n</Document></kml>\n"


class MapPages:
    def map_rows(self):
        """(rows with a pin in date order, [(reason, [case, ...])] without one). Every full case is in one of them."""
        pins = read_table(site_file(os.path.join("map", "places.tsv")))
        why = read_table(site_file(os.path.join("map", "unplaced.tsv")))
        rows, left = [], {}
        for ev in sorted((e for e in self.events if not self.is_stub(e)), key=lambda e: (self.period_key(e), e["id"])):
            url, title = self.rec_url(ev["id"]), clip(str(ev.get("title") or ev["id"]), TITLE_MAX)
            r = pins.get(ev["id"])
            if not r:
                reason = (why.get(ev["id"]) or {}).get("reason") or NOT_YET
                left.setdefault(reason, []).append({"title": title, "url": url, "date": self.period_text(ev)})
                continue
            year = self.year_of_event(ev)
            end = (ev.get("period") or {}).get("end")
            end = str(end.get("value") if isinstance(end, dict) else end or "")[:4]
            slug = self.slug(ev["id"])
            rows.append({"path": slug if url == f"/events/{slug}/" else url, "url": url, "title": title,
                         "date": self.period_text(ev), "year": year or 0,
                         "end_year": max(year or 0, int(end) if end.isdigit() else 0),
                         "lat": float(r["lat"]), "lon": float(r["lon"]), "exact": exact_words(r),
                         "to_town": int(r["precision"] in TO_TOWN), "place": place_name(r),
                         "country": r.get("country") or "Country not given"})
        known = [k for k, _w in REASONS]
        groups = [{"heading": w, "cases": left[k]} for k, w in REASONS if k in left]
        groups += [{"heading": k.capitalize(), "cases": v} for k, v in left.items() if k not in known]
        return rows, groups

    def build_map(self):
        rows, groups = self.map_rows()
        none = sum(len(g["cases"]) for g in groups)
        years = [r["year"] for r in rows if r["year"]]
        by_country = {}
        for r in rows:
            by_country[r["country"]] = by_country.get(r["country"], 0) + 1
        lead = (f"{plural(len(rows), 'full case')} on a world map, each at the town or area its record names. "
                "Filter by year and country, then open a pin to go to the case.")
        self.write("/map/cases.json", json.dumps(columns(rows, self.release), ensure_ascii=False,
                                                 separators=(",", ":")) + "\n")
        self.write("/map/cases.kml", kml(rows, CFG["name"], self.base, self.release))
        dst = os.path.join(self.out, "assets", "map")
        os.makedirs(dst, exist_ok=True)
        for fn in FILES:
            shutil.copyfile(os.path.join(HERE, "map", fn), os.path.join(dst, fn))
        self.page("/map/", "Map of cases", lead, "", crumbs=[("Home", "/"), ("Cases", "/events/"), ("Map", None)],
                  ld={"@context": "https://schema.org", "@type": "CollectionPage", "name": "Map of cases",
                      "description": lead, "url": self.base + "/map/"},
                  template="pages/map.html",
                  page_ctx={"lead": lead, "total": len(rows), "groups": groups, "without": none,
                            "first": min(years, default=0), "last": max([r["end_year"] for r in rows], default=0),
                            "countries": sorted(by_country.items()), "map": CFG["map"]})
