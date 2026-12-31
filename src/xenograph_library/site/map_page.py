"""The map page (/map/), its data files (/map/cases.json, /map/reports/) and the Google Earth files (/map/cases.kml,
/map/reports.kmz).

Mixed into build_site.Site; build_site calls bind() first so the helpers it defines are available here. Where each case
sits comes from site/map/places.tsv and why a case has no pin from site/map/unplaced.tsv; the witness reports have tables of
their own, report-places.tsv and report-unplaced.tsv. All four are written by site/geocode.py (a data repository's own
site/map/ comes first when it has one). Nothing is looked up at build time. The layout of the data files is in docs/map.md.
"""
import csv
import io
import json
import math
import os
import re
import shutil
import zipfile
from xml.sax.saxutils import escape

plural = clip = human_date = safe_id = site_file = CFG = HERE = None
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
REPORT_REASONS = {"sources disagree": "The sources, or the text and its coordinate, give different places",
                  "too wide": "Only a wide area is named, such as a country or a large state",
                  "not found": "The place named was not found in the gazetteer, lies at sea or on an air route, or is only described"}
REPORT_FILE = 400                          # most reports in one file of details
FILES = ("map.js", "map.css", "outlines.json", "maplibre-gl.js", "maplibre-gl.css", "maplibre-gl-LICENSE.txt")


def bind(**names):
    globals().update(names)


def read_table(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8", newline="") as fh:
        return {r["id"]: r for r in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)}


def exact_words(row, what="case"):
    """'Somewhere in this area, within about 60 miles of the pin. The case names several places; ...'"""
    out = EXACT.get(row["precision"], EXACT["region"])
    if row.get("uncertainty_mi"):
        out += f", within about {row['uncertainty_mi']} miles of the pin"
    if SEVERAL in (row.get("flags") or ""):
        out += f". The {what} names several places; the pin is at the main or first one"
    if what == "report" and row.get("source") == "report":
        out += ". The pin is the report's own coordinate, rounded"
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


def report_files(rows):
    """The witness reports as the page loads them: (index, {file name: details}). The index holds what the pins, the filters
    and the counts need, one list per column; the details (title, place, case) come in files of nearby reports, a square of
    10 degrees each, cut at REPORT_FILE. A row's place in the index tells its file."""
    square = lambda r: (math.floor(r["lat"] / 10) * 10, math.floor(r["lon"] / 10) * 10)
    rows = sorted(rows, key=lambda r: (square(r), r["lat"], r["lon"], r["when"] or 99999999, r["path"]))
    index = {"version": 1, "kind": "reports", "total": len(rows), "countries": [], "collections": [], "files": [],
             **{k: [] for k in ("lat", "lon", "when", "country", "collection", "flags")}}
    files, seen, now, data = {}, {}, None, None

    def ref(where, table, value):
        at = seen.setdefault((id(where), table), {})
        key = json.dumps(value)
        if key not in at:
            at[key] = len(where[table])
            where[table].append(value)
        return at[key]
    keep = []                                              # (ids of living lists only: none may be reused)
    for i, r in enumerate(rows):
        if square(r) != now or len(data["rows"]) >= REPORT_FILE:
            part = part + 1 if square(r) == now else 1
            now = square(r)
            name = f"{now[0]}_{now[1]}_{part}"
            data = {"version": 1, "kind": "reports", "fields": ["path", "title", "date", "exact", "place", "cases"],
                    "exact": [], "places": [], "cases": [], "rows": []}
            files[name] = data
            keep.append(data)
            index["files"].append([name, i])
        index["lat"].append(round(r["lat"] * 100))
        index["lon"].append(round(r["lon"] * 100))
        index["when"].append(r["when"])
        index["country"].append(ref(index, "countries", r["country"]))
        index["collection"].append(ref(index, "collections", r["collection"]))
        index["flags"].append(r["to_town"] + (2 if r["cases"] else 0))
        data["rows"].append([r["path"], r["title"], r["date"], ref(data, "exact", r["exact"]), ref(data, "places", r["place"]),
                             [ref(data, "cases", c) for c in r["cases"]]])
    return index, files


def kmz(rows, name, base, release):
    """The reports as a zipped KML file: one folder per collection and in it one per decade."""
    folders = {}
    for r in sorted(rows, key=lambda r: (r["collection"], r["when"] or 99999999, r["path"])):
        folders.setdefault(r["collection"], {}).setdefault(f"{r['when'] // 100000 * 10}s" if r["when"] else "Year not given",
                                                           []).append(r)
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"<name>{escape(name)}: witness reports on the map</name>",
           f"<description>{escape(f'{len(rows)} witness reports, release {release}. {base}/map/ - Coordinates: GeoNames (CC BY 4.0) and the records. A pin marks a town or a wider area, never an address.')}</description>",
           '<Style id="town"><IconStyle><color>ff052e7a</color><scale>0.7</scale></IconStyle><LabelStyle><scale>0</scale></LabelStyle></Style>',
           '<Style id="area"><IconStyle><color>99b5cbe8</color><scale>0.6</scale></IconStyle><LabelStyle><scale>0</scale></LabelStyle></Style>']
    for collection, decades in folders.items():
        out.append(f"<Folder><name>{escape(collection)}</name><visibility>1</visibility>")
        for decade, items in decades.items():
            out.append(f"<Folder><name>{decade}</name>")
            for r in items:
                text = f"{r['date']}<br>{escape(r['place'])}<br>{escape(r['exact'])}<br>{escape(collection)}<br>"
                text += "".join(f'Part of the full case <a href="{escape(base + url)}">{escape(title)}</a><br>' for url, title in r["cases"])
                text += f"<a href=\"{escape(base + r['url'])}\">Open the report</a>"
                out.append(f"<Placemark><name>{escape(r['title'])}</name><description>{escape(text)}</description>"
                           f"<styleUrl>#{'town' if r['to_town'] else 'area'}</styleUrl>"
                           f"<Point><coordinates>{r['lon']},{r['lat']}</coordinates></Point></Placemark>")
            out.append("</Folder>")
        out.append("</Folder>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr(zipfile.ZipInfo("doc.kml", (2000, 1, 1, 0, 0, 0)), "\n".join(out) + "\n</Document></kml>\n",
                   compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)      # (a fixed date: the same records, the same file)
    return buf.getvalue()


def size_words(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{max(1, round(n / 1e3))} KB"


def day_number(value):
    """19570104 from the date a record gives, 19570100 when it gives no day, 0 without a year."""
    m = re.match(r"(\d{4})(?:-(\d\d)(?:-(\d\d))?)?", str((value.get("value") if isinstance(value, dict) else value) or ""))
    return int(m.group(1)) * 10000 + int(m.group(2) or 0) * 100 + int(m.group(3) or 0) if m else 0


class MapPages:
    def report_rows(self):
        """(witness reports with a pin, {reason: [[address, title], ...]} without one)."""
        pins = read_table(site_file(os.path.join("map", "report-places.tsv")))
        if not pins:
            return [], {}
        why = read_table(site_file(os.path.join("map", "report-unplaced.tsv")))
        names = {r["id"]: re.split(r"\s*\(|, ", str(r.get("name") or r["id"]))[0] for r in self.recs.get("source") or []}
        cases = {}
        for ev in self.events:
            if not self.is_stub(ev):
                for m in (ev.get("members") or {}).get("reports") or []:
                    cases.setdefault(m, []).append([self.rec_url(ev["id"]), clip(str(ev.get("title") or ev["id"]), TITLE_MAX)])
        rows, left = [], {}
        for rec in self.recs.get("report") or []:
            rid = rec["id"]
            url, title, r = self.rec_url(rid), clip(str(self.title_of(rid)), TITLE_MAX), pins.get(rid)
            start = (rec.get("observed") or {}).get("start")
            if not r:
                left.setdefault((why.get(rid) or {}).get("reason") or NOT_YET, []).append((day_number(start) or 99999999, url, title))
                continue
            rows.append({"path": safe_id(rid) if url == f"/records/{safe_id(rid)}/" else url, "url": url, "title": title,
                         "date": human_date(start, fallback="Date not given"), "when": day_number(start),
                         "lat": float(r["lat"]), "lon": float(r["lon"]), "exact": exact_words(r, "report"),
                         "to_town": int(r["precision"] in TO_TOWN),
                         # beside a report's own coordinate the page gives the country only; the title has the wording
                         "place": place_name(r) if r.get("matched_name") else r.get("country") or "Country not given",
                         "country": r.get("country") or "Country not given", "cases": cases.get(rid, []),
                         "collection": names.get(rec.get("source")) or str(rec.get("source") or "Collection not given")})
        return rows, {k: [[u, t] for _d, u, t in sorted(v)] for k, v in left.items()}

    def build_map_reports(self):
        """Writes the reports' files; returns what the page says about them."""
        rows, left = self.report_rows()
        if not rows:
            return None
        dump = lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n"
        index, files = report_files(rows)
        index["release"], index["credit"] = self.release, "Coordinates: GeoNames (CC BY 4.0) and the records' own text"
        self.write("/map/reports/index.json", dump(index))
        for name, data in files.items():
            self.write(f"/map/reports/{name}.json", dump(data))
        packed = kmz(rows, CFG["name"], self.base, self.release)
        os.makedirs(os.path.join(self.out, "map"), exist_ok=True)
        with open(os.path.join(self.out, "map", "reports.kmz"), "wb") as fh:
            fh.write(packed)
        groups, words = [], dict(REASONS) | REPORT_REASONS
        for reason in [k for k in list(dict(REASONS)) + sorted(left) if k in left]:
            if any(g["reason"] == reason for g in groups):
                continue
            src = f"/map/reports/no-pin-{re.sub('[^a-z]+', '-', reason.lower())}.json"
            self.write(src, dump(left[reason]))
            groups.append({"reason": reason, "heading": words.get(reason) or reason.capitalize(), "n": len(left[reason]), "src": src})
        count = lambda k: {v: sum(1 for r in rows if r[k] == v) for v in sorted({r[k] for r in rows})}
        years = [r["when"] // 10000 for r in rows if r["when"]]
        return {"total": len(rows), "without": sum(g["n"] for g in groups), "groups": groups, "countries": count("country"),
                "collections": sorted(count("collection").items(), key=lambda x: (-x[1], x[0])), "kmz_size": size_words(len(packed)),
                "first": min(years, default=0), "last": max(years, default=0)}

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
        reports = self.build_map_reports()
        lead = (f"{plural(len(rows), 'full case')} on a world map, each at the town or area its record names. "
                "Filter by year and country, then open a pin to go to the case.")
        heading = "Map of cases"
        countries = [(k, f"{k} ({n})") for k, n in sorted(by_country.items())]
        if reports:
            heading = "Map of cases and reports"
            lead = (f"{plural(len(rows), 'full case')} and {plural(reports['total'], 'witness report')} on a world map, each at the town "
                    "or area its record names. Filter by year, country and collection, then open a pin to go to the record.")
            both = sorted(set(by_country) | set(reports["countries"]))
            countries = [(k, f"{k} (" + ", ".join(plural(n, w) for n, w in ((by_country.get(k), "case"), (reports["countries"].get(k), "report"))
                                                  if n) + ")") for k in both]
        self.write("/map/cases.json", json.dumps(columns(rows, self.release), ensure_ascii=False,
                                                 separators=(",", ":")) + "\n")
        self.write("/map/cases.kml", kml(rows, CFG["name"], self.base, self.release))
        dst = os.path.join(self.out, "assets", "map")
        os.makedirs(dst, exist_ok=True)
        for fn in FILES:
            shutil.copyfile(os.path.join(HERE, "map", fn), os.path.join(dst, fn))
        self.page("/map/", heading, lead, "", crumbs=[("Home", "/"), ("Cases", "/events/"), ("Map", None)],
                  ld={"@context": "https://schema.org", "@type": "CollectionPage", "name": heading,
                      "description": lead, "url": self.base + "/map/"},
                  template="pages/map.html",
                  page_ctx={"lead": lead, "total": len(rows), "groups": groups, "without": none,
                            "first": min([min(years, default=0)] + ([reports["first"]] if reports else [])),
                            "last": max([r["end_year"] for r in rows] + ([reports["last"]] if reports else []), default=0),
                            "heading": heading, "reports": reports, "countries": countries, "map": CFG["map"]})
