"""The map: the coordinate rules (site/geocode.py), the tables it wrote (site/map/) and the page (site/map_page.py)."""
import csv
import importlib.util
import json
import os
import re
import tempfile
import unittest
import xml.dom.minidom

SITE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src", "xenograph_library", "site"))


def module(name):
    spec = importlib.util.spec_from_file_location("map_test_" + name, os.path.join(SITE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEO, MP = module("geocode"), module("map_page")


def table(name):
    with open(os.path.join(SITE, "map", name), encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE))


def dump(folder):
    """A gazetteer of a few rows, in the layout of the GeoNames files."""
    def write(fn, rows):
        with open(os.path.join(folder, fn), "w", encoding="utf-8", newline="\n") as fh:
            fh.writelines("\t".join(map(str, r)) + "\n" for r in rows)
    write("countryInfo.txt", [["US", "USA", "840", "US", "United States", "Washington"], ["FR", "FRA", "250", "FR", "France", "Paris"]])
    write("admin1CodesASCII.txt", [["US.OH", "Ohio", "Ohio", 1], ["US.MI", "Michigan", "Michigan", 2]])
    write("admin2Codes.txt", [["US.OH.001", "Alpha County", "Alpha County", 3], ["US.OH.002", "Beta County", "Beta County", 4]])

    def row(i, name, lat, lon, cc, a1, a2, pop, fc="P", code="PPL"):
        return [i, name, name, "", lat, lon, fc, code, cc, "", a1, a2, "", "", pop, "", "", "", ""]
    write("US.txt", [row(10, "Milltown", 40.123456, -82.987654, "US", "OH", "001", 9000),
                     row(11, "Fairview", 41.2, -81.2, "US", "OH", "001", 900),
                     row(12, "Fairview", 39.2, -84.2, "US", "OH", "002", 800),
                     row(13, "Milltown", 43.5, -84.5, "US", "MI", "", 7000),
                     row(14, "Lakeside", 41.7, -82.7, "US", "OH", "002", 5000),
                     row(1, "Ohio", 40.25, -83.0, "US", "OH", "", 0, "A", "ADM1"),
                     row(2, "Michigan", 44.25, -85.5, "US", "MI", "", 0, "A", "ADM1")])


def case(rid, region, title=""):
    return {"id": rid, "title": title or region, "region": region}


class Geocoder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        dump(self.tmp.name)

    def run_on(self, records, places=(), unplaced=(), **kw):
        rows, listed, st = GEO.run(records, self.tmp.name, list(places), list(unplaced), **kw)
        return {r["id"]: r for r in rows}, {r["id"]: r for r in listed}, st

    def test_town_in_the_state_named(self):
        rows, _u, _s = self.run_on([case("evt-a", "Milltown, Ohio"), case("evt-b", "Milltown, Michigan")])
        self.assertEqual((rows["evt-a"]["geonames_id"], rows["evt-b"]["geonames_id"]), ("10", "13"))
        self.assertEqual((rows["evt-a"]["precision"], rows["evt-a"]["country"]), ("city", "United States"))

    def test_ambiguous_town_is_listed_and_a_county_decides(self):
        rows, listed, _s = self.run_on([case("evt-a", "Fairview, Ohio"), case("evt-b", "Fairview, Beta County, Ohio")])
        self.assertNotIn("evt-a", rows)
        self.assertEqual(listed["evt-a"]["reason"], "ambiguous")
        self.assertEqual(rows["evt-b"]["geonames_id"], "12")

    def test_unknown_town_is_not_guessed(self):
        rows, listed, _s = self.run_on([case("evt-a", "Nowhereville, Ohio")])
        self.assertEqual((rows, listed["evt-a"]["reason"]), ({}, "not found"))

    def test_several_places_one_pin_at_the_first(self):
        rows, _u, _s = self.run_on([case("evt-a", "Milltown and Lakeside, Ohio")])
        r = rows["evt-a"]
        self.assertEqual((r["geonames_id"], r["precision"], r["flags"]), ("10", "region", GEO.SEVERAL))
        self.assertGreaterEqual(int(r["uncertainty_mi"]), GEO.miles((40.12, -82.99), (41.7, -82.7)) * 0.9)

    def test_rounding_hides_exact_spots(self):
        self.assertEqual(GEO.round_for("city", 40.123456, -82.987654), (40.12, -82.99))
        self.assertEqual(GEO.round_for("locality", 40.123456, -82.987654), (40.12, -82.99))
        self.assertEqual(GEO.round_for("region", 40.123456, -82.987654), (40.1, -83.0))

    def test_report_coordinate_is_never_published_finely(self):
        rec = case("evt-a", "Nowhereville, Ohio")
        rows, _u, _s = self.run_on([rec], coords={"evt-a": [(40.123456, -82.987654, "exact")]})
        r = rows["evt-a"]
        self.assertEqual((r["lat"], r["lon"], r["precision"], r["source"]), (40.1, -83.0, "region", "report"))
        self.assertGreaterEqual(int(r["uncertainty_mi"]), 15)

    def test_report_far_from_the_town_is_listed(self):
        rows, listed, _s = self.run_on([case("evt-a", "Milltown, Ohio")], coords={"evt-a": [(30.0, -90.0, "")]})
        self.assertEqual((rows, listed["evt-a"]["reason"]), ({}, "sources disagree"))

    def test_hearing_has_no_pin(self):
        rows, listed, _s = self.run_on([dict(case("evt-a", "Milltown, Ohio"), event_kind="proceeding")])
        self.assertEqual((rows, listed["evt-a"]["reason"]), ({}, "not a place"))

    def test_rerun_keeps_rows_set_by_hand(self):
        recs = [case("evt-a", "Milltown, Ohio")]
        hand = {"evt-a": {"id": "evt-a", "place": "14", "precision": "city", "unc": "9", "flags": "", "country": "", "note": "read"}}
        rows, _u, _s = self.run_on(recs, hand=hand)
        self.assertEqual((rows["evt-a"]["geonames_id"], rows["evt-a"]["source"]), ("14", "by hand"))
        fp = os.path.join(self.tmp.name, "out", "places.tsv")
        GEO.write_tsv(fp, GEO.FIELDS, rows.values())
        for refresh in (False, True):
            again, _u, st = self.run_on(recs + [case("evt-b", "Lakeside, Ohio")], GEO.read_tsv(fp), refresh=refresh)
            self.assertEqual((again["evt-a"]["geonames_id"], again["evt-a"]["note"], st["new"]), ("14", "read", 1))
            self.assertIn("evt-b", again)


class Tables(unittest.TestCase):
    def test_every_row_follows_the_rules(self):
        pins, none = table("places.tsv"), table("unplaced.tsv")
        self.assertGreater(len(pins), 1000)
        ids = [r["id"] for r in pins + none]
        self.assertEqual(len(ids), len(set(ids)))
        for r in pins:
            self.assertIn(r["precision"], GEO.PRECISIONS, r["id"])
            places = 2 if r["precision"] in ("site", "city", "locality") else 1
            for v, top in ((r["lat"], 90), (r["lon"], 180)):
                self.assertRegex(v, r"^-?\d+(\.\d{1,%d})?$" % places, r["id"])
                self.assertLessEqual(abs(float(v)), top)
            self.assertGreater(int(r["uncertainty_mi"]), 0, r["id"])
            if GEO.SEVERAL in r["flags"]:
                self.assertNotIn(r["precision"], ("site", "city", "locality"), r["id"])
        self.assertTrue(all(r["reason"] for r in none))
        self.assertEqual({r["reason"] for r in none} - {k for k, _w in MP.REASONS}, set())


class FakeSite(MP.MapPages):
    """Just enough of build_site.Site for the map."""
    def __init__(self, out, events):
        self.out, self.events, self.base, self.release = out, events, "https://example.org", "v1"
        self.files, self.ctx = {}, None

    def is_stub(self, e):
        return e.get("record_status") == "stub"

    def period_key(self, e):
        return e["period"]["start"]

    def year_of_event(self, e):
        return int(e["period"]["start"][:4])

    def period_text(self, e):
        return e["period"]["start"]

    def slug(self, rid):
        return rid[4:]

    def rec_url(self, rid):
        return f"/events/{rid[4:]}/"

    def write(self, path, text):
        self.files[path] = text

    def page(self, path, *a, **kw):
        self.ctx = kw["page_ctx"]


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = os.path.join(self.tmp.name, "map")
        row = dict.fromkeys(GEO.FIELDS, "")
        GEO.write_tsv(os.path.join(d, "places.tsv"), GEO.FIELDS, [
            dict(row, id="evt-a", lat=40.12, lon=-82.99, precision="city", uncertainty_mi=5, country="United States",
                 matched_name='Milltown "the Mill", Ohio, United States'),
            dict(row, id="evt-b", lat=40.1, lon=-83.0, precision="region", uncertainty_mi=60, country="United States",
                 place_text="Milltown and Lakeside", flags=GEO.SEVERAL)])
        GEO.write_tsv(os.path.join(d, "unplaced.tsv"), GEO.LIST_FIELDS, [{"id": "evt-c", "reason": "not on Earth"}])
        MP.bind(plural=lambda n, w: f"{n} {w}s", clip=lambda s, n: s if len(s) <= n else s[:n - 1] + "...",
                site_file=lambda n: os.path.join(self.tmp.name, n), CFG={"name": "Test", "map": {}}, HERE=SITE)
        ev = [{"id": f"evt-{k}", "title": f"Lights & more {k}", "period": {"start": y, "end": e}}
              for k, y, e in (("b", "1950", "1952-03"), ("a", "1949-05-01", None), ("c", "1965", None), ("d", "1970", None))]
        ev.append({"id": "evt-s", "title": "Placeholder", "record_status": "stub", "period": {"start": "1950"}})
        self.site = FakeSite(os.path.join(self.tmp.name, "out"), ev)
        self.site.build_map()

    def test_data_file(self):
        d = json.loads(self.site.files["/map/cases.json"])
        rows = [dict(zip(d["fields"], r)) for r in d["rows"]]
        self.assertEqual([r["path"] for r in rows], ["a", "b"])            # by date; short entries are not on the map
        self.assertEqual((rows[1]["year"], rows[1]["end_year"]), (1950, 1952))
        self.assertEqual(d["exact"][rows[0]["exact"]], ["Somewhere in or near this town, within about 5 miles of the pin.", 1])
        text, town = d["exact"][rows[1]["exact"]]
        self.assertEqual(town, 0)
        self.assertIn("several places", text)
        self.assertEqual(d["places"][rows[0]["place"]], 'Milltown "the Mill", Ohio, United States')
        self.assertEqual(d["places"][rows[1]["place"]], "Milltown and Lakeside, United States")

    def test_every_case_without_a_pin_is_listed_with_its_reason(self):
        c = self.site.ctx
        self.assertEqual((c["total"], c["without"]), (2, 2))
        self.assertEqual([(g["heading"], [x["url"] for x in g["cases"]]) for g in c["groups"]],
                         [("In space", ["/events/c/"]), ("Not placed yet", ["/events/d/"])])

    def test_google_earth_file(self):
        doc = xml.dom.minidom.parseString(self.site.files["/map/cases.kml"].encode("utf-8"))
        marks = doc.getElementsByTagName("Placemark")
        self.assertEqual(len(marks), 2)
        self.assertIn('<a href="https://example.org/events/a/">', marks[0].getElementsByTagName("description")[0].firstChild.data)
        self.assertEqual(marks[0].getElementsByTagName("coordinates")[0].firstChild.data, "-82.99,40.12")

    def test_files_the_page_needs_are_copied_with_the_licence(self):
        have = set(os.listdir(os.path.join(self.site.out, "assets", "map")))
        with open(os.path.join(SITE, "templates", "pages", "map.html"), encoding="utf-8") as fh:
            asked = set(re.findall(r"/assets/map/([\w.-]+)", fh.read()))
        self.assertEqual(asked - have, set())
        self.assertIn("maplibre-gl-LICENSE.txt", have)

    def test_nothing_needs_a_key_or_a_banned_service(self):
        for fn in ("map/map.js", "templates/pages/map.html", "site_config.yaml", "map_page.py"):
            with open(os.path.join(SITE, *fn.split("/")), encoding="utf-8") as fh:
                text = fh.read()
            self.assertIsNone(re.search(r"api[_-]?key|access_?token|maps\.google|googleapis\.com/maps|mapbox\.com", text, re.I), fn)


if __name__ == "__main__":
    unittest.main()
