"""The map: the coordinate rules (site/geocode.py), the tables it wrote (site/map/) and the page (site/map_page.py)."""
import contextlib
import csv
import importlib.util
import io
import json
import os
import re
import tempfile
import unittest
import xml.dom.minidom
import zipfile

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


def report_dump(folder):
    """A gazetteer for the places of witness reports."""
    def write(fn, rows):
        with open(os.path.join(folder, fn), "w", encoding="utf-8", newline="\n") as fh:
            fh.writelines("\t".join(map(str, r)) + "\n" for r in rows)
    write("countryInfo.txt", [[cc, "", "", cc, name, ""] for cc, name in (
        ("US", "United States"), ("AR", "Argentina"), ("AU", "Australia"), ("BR", "Brazil"), ("CA", "Canada"), ("CL", "Chile"),
        ("DK", "Denmark"), ("ES", "Spain"), ("HR", "Croatia"), ("IT", "Italy"), ("NZ", "New Zealand"), ("RS", "Serbia"))])
    write("admin1CodesASCII.txt", [[c, n, n, 1] for c, n in (
        ("US.OH", "Ohio"), ("US.WA", "Washington"), ("US.TX", "Texas"), ("US.ND", "North Dakota"), ("AR.01", "Buenos Aires"),
        ("AU.08", "Western Australia"), ("BR.27", "Sao Paulo"), ("BR.21", "Rio de Janeiro"), ("CA.01", "Alberta"),
        ("CA.10", "Quebec"), ("CA.08", "Ontario"), ("ES.55", "Castille and Leon"), ("ES.53", "Canary Islands"),
        ("US.CA", "California"), ("US.LA", "Louisiana"), ("US.NY", "New York"), ("US.NJ", "New Jersey"), ("US.OR", "Oregon"), ("US.MS", "Mississippi"),
        ("CL.07", "Coquimbo Region"), ("IT.15", "Sicily"), ("IT.09", "Lombardy"), ("NZ.E9", "Canterbury"))])
    write("admin2Codes.txt", [["IT.15.PA", "Palermo", "Palermo", 1], ["IT.09.BS", "Brescia", "Provincia di Brescia", 2],
                              ["ES.55.SO", "Soria", "Soria", 3], ["ES.53.TF", "Santa Cruz de Tenerife", "Santa Cruz de Tenerife", 4],
                              ["CA.08.3552", "Sudbury", "Sudbury District", 5]])
    at = iter(range(100, 200))

    def row(name, lat, lon, a1, pop, code="PPL", a2="", alt="", fc="P"):
        i = next(at)
        cc, a = a1.split(".")
        return [i, name, name, alt, lat, lon, fc, code, cc, "", a, a2, "", "", pop, "", "", "", ""]
    write("ES.txt", [])                                    # (Spain with its small places)
    write("cities500.txt", [
        row("Ohio", 40.25, -83.0, "US.OH", 0, "ADM1", fc="A"),
        row("Lubbock", 33.578, -101.855, "US.TX", 250000), row("Minot", 48.233, -101.296, "US.ND", 48000),
        row("Perth", -31.95, 115.86, "AU.08", 2000000), row("Perth", 46.4, -119.0, "US.WA", 900),
        row("Tandil", -37.32, -59.13, "AR.01", 110000), row("Lins", -21.67, -49.75, "BR.27", 70000),
        row("Lins", -22.5, -43.5, "BR.21", 9000), row("Bowden", 51.93, -114.03, "CA.01", 1200),
        row("The Village", 51.0, -114.0, "CA.01", 900), row("Los Vilos", -31.91, -71.51, "CL.07", 13000),
        row("Zagreb", 45.81, 15.98, "HR.21", 700000), row("Novi", 45.0, 16.0, "HR.21", 6000), row("Novi", 44.0, 20.0, "RS.01", 7000),
        row("R\u00f8dovre", 55.68, 12.45, "DK.17", 36000), row("Brighton", -45.95, 170.33, "NZ.F7", 1400),
        row("Milford", -36.77, 174.77, "NZ.E7", 6000), row("Acquafredda", 45.31, 10.41, "IT.09", 1500, a2="BS"),
        row("Hamlet", 41.0, -83.0, "US.OH", 0), row("Hamlet Heights", 39.5, -84.5, "US.OH", 9000, alt="Hamlet"),
        row("Riverton", 41.2, -82.0, "US.OH", 2000), row("Riverton", 39.0, -83.0, "US.OH", 90000, "PPLX"),
        row("Bigtown", 40.0, -83.0, "US.OH", 90000), row("Smallville", 41.5, -81.0, "US.OH", 800),
        row("Fazenda Boa", -21.0, -49.0, "BR.27", 0), row("Izana", 41.67, -2.61, "ES.55", 0, a2="SO"),
        row("Tenerife", 28.33, -16.51, "ES.53", 900000, "ISL", "TF", fc="T"),
        row("Santa Cruz de Tenerife", 28.47, -16.25, "ES.53", 211000, "PPLA", "TF", alt="Tenerife"),
        row("Palos Verdes", 33.4, -118.4, "US.CA", 0), row("Rancho Palos Verdes", 33.74, -118.39, "US.CA", 42000),
        row("Newburg", 42.9, -75.0, "US.NY", 0), row("Newburgh", 41.5, -74.0, "US.NY", 28000),
        row("Dallas", 44.9, -123.3, "US.OR", 15000), row("The Dalles", 45.6, -121.2, "US.OR", 15000),
        row("Ville-Marie", 45.5, -73.57, "CA.10", 104944, "PPLA4"), row("Ville-Marie", 47.33, -79.43, "CA.10", 2831),
        row("Greater Sudbury", 46.49, -80.99, "CA.08", 166004, "PPLA3", alt="Sudbury"),
        row("Sudbury", 47.17, -82.0, "CA.08", 22368, "ADM2", "3552", fc="A"),
        row("Chapleau", 47.84, -83.4, "CA.08", 2000, a2="3552"), row("Riverbank", 41.05, -83.0, "US.OH", 700),
        row("Newton", 30.4, -93.8, "US.LA", 0), row("Lake Charles", 30.2, -93.2, "US.LA", 80000),
        row("New York City", 40.71, -74.0, "US.NY", 8000000, alt="New York"), row("Highway", 41.1, -83.3, "US.OH", 0),
        row("Pecos Mills", 31.0, -103.0, "US.TX", 40), row("Mills", 35.0, -101.0, "US.TX", 90),
        row("Pecos", 31.4, -103.5, "US.TX", 9000), row("Levittown", 40.0, -74.9, "US.NJ", 31000)])


class Reports(unittest.TestCase):
    """The places of witness reports (--records reports)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        report_dump(self.tmp.name)

    def one(self, words, source="bluebook", coords=(), **loc):
        rec = {"id": "r1", "source": source, "location": dict({"as_written": words, "status": "known"}, **loc)}
        rows, listed, _s = GEO.run([rec], self.tmp.name, [], [], "reports", {"r1": list(coords)})
        return rows[0] if rows else listed[0]["reason"]

    def named(self, *a, **k):
        r = self.one(*a, **k)
        return r if isinstance(r, str) else (r["matched_name"], r["precision"])

    def test_short_state_names(self):
        self.assertEqual(self.named("Lubbock, Tex"), ("Lubbock, Texas, United States", "city"))
        self.assertEqual(self.named("Minot, N Dakota"), ("Minot, North Dakota, United States", "city"))

    def test_the_codes_of_a_national_archive_are_its_own(self):
        self.assertEqual(self.named("Perth, WA", "australia-naa")[0], "Perth, Western Australia, Australia")
        self.assertEqual(self.named("Lins, SP", "brazil")[0], "Lins, Sao Paulo, Brazil")
        self.assertEqual(self.named("Tandil - Pcia. de Bs. As.", "argentina-ciae")[0], "Tandil, Buenos Aires, Argentina")
        self.assertEqual(self.named("un sector de la ciudad de Los Vilos, Regi\u00f3n de Coquimbo", "chile-sefaa"),
                         ("Los Vilos, Coquimbo Region, Chile", "locality"))
        self.assertEqual(self.named("2610 R\u00d8DOVRE", "denmark")[1], "city")

    def test_an_italian_province_must_hold_the_place(self):
        self.assertEqual(self.named("ACQUAFREDDA (BS)", "italy")[1], "city")
        self.assertEqual(self.one("ACQUAFREDDA (PA)", "italy"), "not found")

    def test_a_former_country_needs_one_place_in_all_of_todays(self):
        self.assertEqual(self.named("Zagreb, Yugoslavia")[0].split(", ")[-1], "Croatia")
        self.assertEqual(self.one("Novi, Yugoslavia"), "ambiguous")

    def test_a_compass_word_is_part_of_the_name(self):
        self.assertEqual(self.one("Over South Brighton (Canterbury)", "nzdf"), "not found")

    def test_a_second_name_counts_only_for_a_city_where_no_province_is_named(self):
        self.assertEqual(self.one("Eglinton Valley, near Milford", "nzdf"), "not found")

    def test_words_without_a_capital_are_no_name(self):
        self.assertEqual(self.one("Nowhereville, rural area near the village, AB", "canada"), "not found")

    def test_distance_from_a_town(self):
        r = self.one("Bowden, Highway 2 about ten miles south of the town, AB", "canada")
        self.assertEqual((r["precision"], r["flags"]), ("locality", ""))
        self.assertEqual(self.named("40 Mi E of Lubbock, Texas")[1], "region")
        self.assertEqual(self.one("250 miles north of Lubbock, Texas"), "too wide")

    def test_size_never_hides_a_second_place(self):
        self.assertEqual(self.one("Hamlet, Ohio"), "ambiguous")
        self.assertEqual(self.one("Riverton, Ohio"), "ambiguous")
        self.assertEqual(self.one("Smallville, Bigtown, Ohio"), "ambiguous")

    def test_an_island_or_province_in_the_text_must_hold_the_place(self):
        self.assertEqual(self.one("Izana (2,367 m), centre of Tenerife, at the transmitter", "spain"), "ambiguous")
        self.assertEqual(self.named("Izana (Soria)", "spain")[0].split(", ")[0], "Izana")
        self.assertEqual(self.named("Mirador, Tenerife", "spain")[1], "region")     # the island, not its capital

    def test_a_hamlet_gives_way_to_a_town_of_almost_its_name(self):
        for words in ("Dapple Gray Lane, Palos Verdes, California", "Newburg, New York", "The Dallas, Oregon"):
            self.assertEqual(self.one(words), "ambiguous", words)
        self.assertEqual(self.named("Dallas, Oregon")[1], "city")

    def test_a_borough_does_not_outweigh_a_town(self):
        self.assertEqual(self.one("Ville-Marie, QC", "canada"), "ambiguous")

    def test_a_city_known_by_a_shorter_name_comes_before_the_district(self):
        self.assertEqual(self.named("Sudbury, from a backyard, ON", "canada"), ("Greater Sudbury, Ontario, Canada", "city"))

    def test_a_stretch_has_no_pin_at_one_end(self):
        r = self.one("on the road between Riverbank and Bigtown, Ohio")
        self.assertEqual((r["precision"], r["flags"], int(r["uncertainty_mi"])), ("region", GEO.SEVERAL, 75))
        for words in ("coast road between Milltown and Bigtown, east of Smallville, Ohio", "Bigtown to Nowhereville, Ohio",
                      "on the road from Nowhereville to Bigtown, Ohio", "Bigtown-Nowhereville road, Ohio"):
            self.assertEqual(self.one(words), "not found", words)
        r = self.one("Bigtown, on the highway between Nowhereville and Bigtown, Ohio")
        self.assertEqual((r["precision"], int(r["uncertainty_mi"])), ("locality", 15))

    def test_two_places_run_together(self):
        self.assertEqual(self.one("Levittown, New York Haddenfield, New Jersey"), "ambiguous")
        self.assertEqual(self.one("Newton, Miss, Lake Charles, La."), "not found")      # not Newton, Louisiana

    def test_a_distance_in_a_bracket(self):
        self.assertEqual(self.one("Over the Lubbock area, Texas (140 NM ESE of Lubbock)"), "too wide")

    def test_a_state_reaches_as_far_as_its_towns(self):
        self.assertGreaterEqual(int(self.one("Northern Ohio")["uncertainty_mi"]), 80)

    def test_a_named_country_stays_beside_a_coordinate_near_it(self):
        at = {"coords": [(33.9, -102.1, "exact")]}
        self.assertEqual(self.one("33.9N 102.1W (Texas)", **at)["country"], "United States")
        self.assertEqual(self.one("the beach city of Croatia", "document", **at)["country"], "")
        self.assertEqual(self.one("42.39N 42.12W (Texas)", coords=[(42.65, -42.2, "")])["country"], "")

    def test_a_common_word_is_no_name_beside_another(self):
        self.assertEqual(self.named("Highway near Riverbank, Ohio")[0].split(",")[0], "Riverbank")

    def test_a_name_with_a_stray_comma(self):
        self.assertEqual(self.named("Pecos,Mills, Texas")[0].split(",")[0], "Pecos Mills")

    def test_the_city_of_new_york(self):
        self.assertEqual(self.named("New York, New York")[0], "New York City, New York, United States")

    def test_a_lake_is_not_put_at_the_next_city(self):
        self.assertEqual(self.one("Lake Baskatong, Bigtown, Ohio"), "not found")
        self.assertEqual(self.named("Brushy Creek, near Bigtown, Ohio")[1], "locality")

    def test_no_pin_at_the_second_place_when_the_first_is_not_found(self):
        self.assertEqual(self.one("Nowhereville and Bigtown, Ohio"), "not found")
        self.assertEqual(self.named("Bigtown and Nowhereville, Ohio")[1], "region")

    def test_two_places_with_a_slash(self):
        self.assertEqual(self.one("Lubbock, Texas/Bigtown, Ohio"), "too wide")

    def test_what_gets_no_pin(self):
        for words, source, why in (("K-14, map grid CV4359; wire from Perth, Australia", "bluebook", "not found"),
                                   ("radial 145 from Lins, SP", "brazil", "not found"),
                                   ("35.07N 138.52E", "bluebook", "not found"), ("Lins", "document", "not found"),
                                   ("Fazenda Boa, SP", "brazil", "not found"), ("Low Earth orbit", "document", "not on Earth"),
                                   ("Texas - Ohio Area", "bluebook", "too wide"), ("Croatia", "bluebook", "too wide"),
                                   ("not stated", "canada", "no place named")):
            self.assertEqual(self.one(words, source), why, words)
        self.assertEqual(self.one("Lubbock, Texas", status="conflicting"), "sources disagree")

    def test_a_reports_own_coordinate_is_only_an_area(self):
        r = self.one("a back yard", "document", coords=[(33.57812, -101.85512, "exact")], uncertainty_mi=40)
        self.assertEqual((r["lat"], r["lon"], r["precision"], int(r["uncertainty_mi"])), (33.6, -101.9, "region", 40))

    def test_the_tables_of_the_full_cases_are_not_touched(self):
        data, out = os.path.join(self.tmp.name, "data"), os.path.join(self.tmp.name, "out")
        os.makedirs(os.path.join(data, "reports", "x"))
        with open(os.path.join(data, "reports", "x", "r1.yaml"), "w", encoding="utf-8") as fh:
            fh.write("id: r1\nsource: bluebook\nlocation: {as_written: 'Lubbock, Texas', status: known}\n")
        GEO.write_tsv(os.path.join(out, "places.tsv"), GEO.FIELDS, [{"id": "evt-a", "source": "by hand"}])
        full = GEO.read_tsv(os.path.join(out, "places.tsv"))
        with contextlib.redirect_stdout(io.StringIO()):
            GEO.main(["--data", data, "--gazetteer", self.tmp.name, "--records", "reports", "--out", out])
        self.assertEqual(GEO.read_tsv(os.path.join(out, "places.tsv")), full)
        self.assertEqual([r["id"] for r in GEO.read_tsv(os.path.join(out, "report-places.tsv"))], ["r1"])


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

    def test_every_report_row_follows_the_rules(self):
        pins, none = table("report-places.tsv"), table("report-unplaced.tsv")
        self.assertGreater(len(pins), 10000)
        ids = [r["id"] for r in pins + none]
        self.assertEqual(len(ids), len(set(ids)))
        for r in pins:
            self.assertIn(r["precision"], GEO.PRECISIONS, r["id"])
            places = 2 if r["precision"] in ("site", "city", "locality") else 1
            for v in (r["lat"], r["lon"]):
                self.assertRegex(v, r"^-?\d+(\.\d{1,%d})?$" % places, r["id"])
            self.assertGreater(int(r["uncertainty_mi"]), 0, r["id"])
            if not r["matched_name"]:                     # its own coordinate: an area, never a spot
                self.assertNotIn(r["precision"], ("site", "city", "locality"), r["id"])
        self.assertEqual({r["reason"] for r in none} - {k for k, _w in MP.REASONS} - set(MP.REPORT_REASONS), set())


class FakeSite(MP.MapPages):
    """Just enough of build_site.Site for the map."""
    def __init__(self, out, events):
        self.out, self.events, self.base, self.release = out, events, "https://example.org", "v1"
        self.files, self.ctx, self.recs = {}, None, {}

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
        return f"/events/{rid[4:]}/" if rid.startswith("evt-") else f"/records/{rid.replace(':', '-')}/"

    def title_of(self, rid):
        return f"Title of {rid}"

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
                site_file=lambda n: os.path.join(self.tmp.name, n), CFG={"name": "Test", "map": {}}, HERE=SITE,
                human_date=lambda v, fallback="": (v or {}).get("value") or fallback, safe_id=lambda i: i.replace(":", "-"))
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

    def test_without_a_table_of_reports_the_page_is_the_map_of_cases(self):
        self.assertIsNone(self.site.ctx["reports"])
        self.assertEqual(self.site.ctx["heading"], "Map of cases")
        self.assertFalse([f for f in self.site.files if "reports" in f])


class ReportPage(Page):
    """The same page with witness reports: what holds for the cases must hold still, and the reports come beside them."""
    def setUp(self):
        super().setUp()
        d, row = os.path.join(self.tmp.name, "map"), dict.fromkeys(GEO.FIELDS, "")
        pin = lambda i, lat, lon, **kw: dict(row, id=i, lat=lat, lon=lon, precision="city", uncertainty_mi=5,
                                             country="United States", matched_name="Milltown, Ohio, United States") | kw
        GEO.write_tsv(os.path.join(d, "report-places.tsv"), GEO.FIELDS, [
            pin("bb:r1", 40.12, -82.99), pin("r2", 40.12, -82.99), pin("r4", -33.4, -70.7, country="Chile", matched_name="",
                                                                      source="report", precision="region", uncertainty_mi=30,
                                                                      place_text="12 Mill Road")]
            + [pin(f"many{i:04}", 51.5, -0.1, country="United Kingdom") for i in range(900)])
        GEO.write_tsv(os.path.join(d, "report-unplaced.tsv"), GEO.LIST_FIELDS, [{"id": "r3", "reason": "too wide"}])
        rep = lambda i, day, source="bluebook": {"id": i, "source": source, "observed": {"start": {"value": day}}}
        self.site.recs = {"source": [{"id": "bluebook", "name": "Project Blue Book (files)"}],
                          "report": [rep("r2", "1951"), rep("bb:r1", "1949-05-01T21:00"), rep("r3", "1960-01"), rep("r4", None, "other")]
                          + [rep(f"many{i:04}", "1970-02-03") for i in range(900)]}
        self.site.events[1]["members"] = {"reports": ["bb:r1"]}              # evt-a
        self.before = self.site.files.copy()
        self.site.build_map()
        self.index = json.loads(self.site.files["/map/reports/index.json"])

    def rows(self):
        """Every report as the browser puts it together."""
        out, ix = {}, self.index
        for n, (name, first) in enumerate(ix["files"]):
            d = json.loads(self.site.files[f"/map/reports/{name}.json"])
            end = ix["files"][n + 1][1] if n + 1 < len(ix["files"]) else ix["total"]
            self.assertEqual(len(d["rows"]), end - first)
            self.assertLessEqual(len(d["rows"]), MP.REPORT_FILE)
            for i, r in enumerate(d["rows"], first):
                r = dict(zip(d["fields"], r))
                out[r["path"]] = r | {"exact": d["exact"][r["exact"]], "place": d["places"][r["place"]],
                                      "cases": [d["cases"][c] for c in r["cases"]], "lat": ix["lat"][i], "lon": ix["lon"][i],
                                      "when": ix["when"][i], "country": ix["countries"][ix["country"][i]],
                                      "collection": ix["collections"][ix["collection"][i]], "flags": ix["flags"][i]}
        return out

    def test_without_a_table_of_reports_the_page_is_the_map_of_cases(self):
        self.assertEqual(self.site.ctx["heading"], "Map of cases and reports")

    def test_the_files_of_the_cases_do_not_change(self):
        for f in ("/map/cases.json", "/map/cases.kml"):
            self.assertEqual(self.before[f], self.site.files[f])

    def test_every_report_is_in_one_file_with_its_facts(self):
        rows = self.rows()
        self.assertEqual((self.index["total"], len(rows)), (903, 903))
        r = rows["bb-r1"]
        self.assertEqual((r["lat"], r["lon"], r["when"], r["country"], r["collection"], r["flags"]),
                         (4012, -8299, 19490501, "United States", "Project Blue Book", 3))
        self.assertEqual((r["title"], r["place"]), ("Title of bb:r1", "Milltown, Ohio, United States"))
        self.assertEqual((rows["r2"]["when"], rows["r2"]["flags"], rows["r2"]["cases"]), (19510000, 1, []))

    def test_a_report_of_a_full_case_names_and_links_the_case(self):
        self.assertEqual(self.rows()["bb-r1"]["cases"], [["/events/a/", "Lights & more a"]])

    def test_an_own_coordinate_shows_no_address(self):
        r = self.rows()["r4"]
        self.assertEqual((r["place"], r["when"], r["date"], r["flags"]), ("Chile", 0, "Date not given", 0))
        self.assertIn("own coordinate, rounded", r["exact"])
        self.assertNotIn("Mill Road", json.dumps(self.site.files))

    def test_reports_without_a_pin_are_counted_and_listed_apart(self):
        c = self.site.ctx["reports"]
        self.assertEqual((c["total"], c["without"]), (903, 1))
        self.assertEqual(json.loads(self.site.files[c["groups"][0]["src"]]), [["/records/r3/", "Title of r3"]])

    def test_zipped_google_earth_file(self):
        path = os.path.join(self.site.out, "map", "reports.kmz")
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.namelist(), ["doc.kml"])
            doc = xml.dom.minidom.parseString(z.read("doc.kml"))
        text = [m.getElementsByTagName("description")[0].firstChild.data for m in doc.getElementsByTagName("Placemark")]
        self.assertEqual(len(text), 903)
        one = [t for t in text if "/records/bb-r1/" in t]
        self.assertIn('Part of the full case <a href="https://example.org/events/a/">', one[0])
        with open(path, "rb") as fh:
            was = fh.read()
        self.site.build_map()
        with open(path, "rb") as fh:
            self.assertEqual(was, fh.read())                            # the same records give the same file

    def test_country_choices_hold_both_kinds(self):
        names = dict(self.site.ctx["countries"])
        self.assertIn("Chile", names)
        self.assertRegex(names["United States"], r"2 cases?, 2 reports?")


if __name__ == "__main__":
    unittest.main()
