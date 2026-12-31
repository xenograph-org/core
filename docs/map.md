# The map of cases and reports (`/map/`)

A world map of the full cases and the witness reports, built with the front desk. This file says where the pins come from, how to add new ones,
what the page needs and what it may cost to change.

| Part | File |
|---|---|
| Coordinates, one row per case | `site/map/places.tsv` |
| Cases without a pin, with the reason | `site/map/unplaced.tsv` |
| The same two tables for the witness reports | `site/map/report-places.tsv`, `report-unplaced.tsv` |
| The script that writes them | `site/geocode.py` |
| The page, its data files and the Google Earth files | `site/map_page.py`, `site/templates/pages/map.html` |
| What runs in the browser | `site/map/map.js`, `site/map/map.css` |
| Country outlines | `site/map/outlines.json` |
| Map software and its licence | `site/map/maplibre-gl.js`, `maplibre-gl.css`, `maplibre-gl-LICENSE.txt` |
| Background map addresses | `site/site_config.yaml`, `map:` |

(`site/` is `src/xenograph_library/site/`.) A data repository can carry its own `site/map/places.tsv` and
`unplaced.tsv`; they are then used instead of the toolkit's.

## Coordinates

Download the files the script's help names from <https://download.geonames.org/export/dump/> into an empty folder
(`cities500.zip`, `countryInfo.txt`, `admin1CodesASCII.txt`, `admin2Codes.txt`, and the country files for the countries
with small places in the records), then:

```
python -m xenograph_library.site.geocode --data <repo>/data --gazetteer <folder>
```

Rows that are already there stay as they are, and rows set by hand always stay. Only new cases are matched. `--refresh`
matches everything again except the rows set by hand. A case the script cannot place safely goes to `unplaced.tsv`
with the reason. To place it after reading the record, give `--by-hand` a file of rows (the format is in the script's
help). A new case with no row in either table is listed on the page as "Not placed yet"; nothing else breaks.

The rules, in short: a name counts only inside the state, province or country the record names; a name that fits
several places is never settled by guessing; a case with several places has one pin, at the main or first one, marked
`several places`.

**Privacy.** A town is the finest level for private places. Coordinates are rounded: two decimals for `site`, `city`
and `locality`, one for `county`, `region` and `country`. A coordinate from a witness report is never published as it
is; it is used only as an area, with one decimal. `tests/test_map.py` checks every row.

| `precision` | On the page | Pin |
|---|---|---|
| `site` | an airfield, base or landmark | full |
| `city` | somewhere in or near this town | full |
| `locality` | somewhere around this place | open |
| `county`, `region`, `country` | somewhere in this county, area, country | open |

## The page

- Pins are ordinary buttons laid over the map. They need no fonts or pictures from the background service.
- The view, the filters and the opened case are in the address:
  `/map/#map=5/46/2&from=1954&to=1954&country=France&case=<slug>`. All parts are optional.
- The list under the map holds the cases, then the reports, in the visible part of the map that match the filters. If the browser cannot
  draw the map, it holds every case that matches the filters.
- Links go to each case's permanent address (`/events/<slug>/`).

## Background map

The country outlines come from this site and are always drawn first. The detailed background replaces them once the
service has answered. If it does not answer, the outlines stay and the page says so.

The default service is OpenFreeMap: no key, no account, no cookies, no limit on map views, credit required (the map
shows it by itself). It promises no uptime and may stop without notice. Its files are delivered through Cloudflare. To
change the service, put another MapLibre style address in `map.style` in `site_config.yaml` and change `map.credit`.
To use only the outlines, leave the address empty.

## Data files

`/map/cases.json` holds `fields` (the names of the columns), `rows` (one short list per case) and the tables `exact`,
`places` and `countries`, which hold each repeated text once; a row points at them by number. An entry of `exact` is
`[text, 1 for a town or landmark, 0 for a wider area]`. `path` is the case's slug, or a full path starting with `/`
when the page is not under `/events/`. About 1,400 cases take under 300 KB.

The witness reports come in files of their own:

- `/map/reports/index.json` holds one list per column for all reports: `lat` and `lon` in hundredths of a degree, `when`
  (19570104; 0 for a missing month or day, or all 0 without a year), `country` and `collection` (numbers in the tables
  `countries` and `collections`) and `flags` (1: a town or landmark; 2: belongs to a full case). `files` lists
  `[file name, number of its first row]`. With it the map groups, filters and counts every report at every zoom.
- `/map/reports/<lat>_<lon>_<n>.json` holds the details of the reports in one square of 10 degrees, at most 400 in a
  file: `path` (the page is `/records/<path>/`), `title`, `date`, `exact`, `place` and `cases` (the full cases it belongs
  to, as `[address, title]`). A file is read when a pin or a part of the list needs it.
- `/map/reports/no-pin-<reason>.json` lists the reports without a pin, read when that list is opened.
- `/map/reports.kmz` is the zipped Google Earth file.

An index with counts only, per square, decade and country, was considered first. It would be smaller, but the page could
not group, filter by collection and count exactly before it had read most of the detail files.

## Witness reports

```
python -m xenograph_library.site.geocode --records reports --data <repo>/data --gazetteer <folder>
```

writes `report-places.tsv` and `report-unplaced.tsv`, by record ID. The tables of the full cases are not opened for
writing. How a report's place is read is in the script's help (rule 6); the main point is that a national archive's own
files are read inside its country unless the text names another. A place that cannot be settled gets no pin. When the
two tables are missing, the page is the map of cases alone. A report added later without a row is listed as "Not placed yet".

On the page the cases are read and drawn first, then the index of the reports. Cases are round pins, reports square ones;
the two are grouped apart, and a pin of reports that would lie under a pin of cases is moved aside. The address has three
more parts: `show=cases` or `show=reports` (both without it), `collection=<name>`, and `report=<path>&at=<lat>/<lon>` for
an opened report. Beside a report's own coordinate the page gives the country only.

## Licences

- Coordinates: [GeoNames](https://www.geonames.org/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
  rounded, with corrections by hand.
- Outlines: [Natural Earth](https://www.naturalearthdata.com/) 1:110m countries, public domain, simplified to one decimal.
- [MapLibre GL JS](https://maplibre.org/) 5.24.2, BSD 3-Clause. To update it, replace the two files and the licence with
  those of the new release (`dist/maplibre-gl.js`, `dist/maplibre-gl.css`, `LICENSE.txt`).
- Background: [OpenFreeMap](https://openfreemap.org/), © OpenMapTiles, data from OpenStreetMap (ODbL).
