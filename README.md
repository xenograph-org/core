# core: the Xenograph library toolkit

The Xenograph is becoming a library of repositories: **stacks** hold the records (one topic each, kept whole),
**reading rooms** hold the built pages (one topic, a range of years each), the **front desk** holds the home, browse
and search pages, and the **catalog** knows which records exist, where each one lives and where it is read. This
repository is the toolkit all of them use: schema, vocabularies, validator, table and site builders, the split tools
and the catalog tools. Every other repository pins one release of it.

A record's permanent address (`https://xenograph.org/records/<id>/`) never names the repository it lives in. The
catalog decides where it leads.

## Install

```sh
pip install "xenograph-library @ git+https://github.com/xenograph-org/core@v0.2.12"
# with the site search index (Pagefind) and Parquet output:
pip install "xenograph-library[site,tables] @ git+https://github.com/xenograph-org/core@v0.2.12"
```

Python 3.10 or later. The version is pinned in `pyproject.toml` and `src/xenograph_library/__init__.py`; a data
repository names the tag it uses, so a change here reaches it only when it moves its pin.

## The `library` command

```
library [--repo DIR] <command> [options]
```

`DIR` is the data repository (default: the current folder). Commands that read records take `--data PATH`, where PATH
is a repository (a folder with `data/` in it, which then also becomes the repository) or a record folder.
`library <command> --help` shows a command's own options; they are the options the scripts always had.

| Command | What it does | Was |
|---|---|---|
| `library validate --data <repo>` | schema, references, wording and privacy checks; exit 1 on errors | `python validate/validate.py` |
| `library tidy [--check]` | sorts timelines, refreshes generated counts | `python build/tidy.py` |
| `library privacy` | the privacy check alone | `python validate/privacy.py` |
| `library build tables` | SQLite and Parquet tables | `python build/build.py` |
| `library build site` | the website, or one reading room (`--split-index DIR --part NAME`) | `python site/build_site.py` |
| `library check-site` | the site checks (`--changed-since REF`: only the pages of changed records) | `python site/check_site.py` |
| `library compare-builds A B` | compares two built sites | `python site/compare_builds.py` |
| `library split partition` | places records in rooms (`assign`), measures and reports sizes | `python tools/split/partition.py` |
| `library split build-trial`, `check-trial`, `serve` | the split trial's build, reader checks and local Pages server | `tools/split/*.py` |
| `library catalog build` | writes the catalog's cards, address index and summary | new |
| `library catalog check` | checks a catalog (with `--stacks`, against the records) | new |
| `library build site --from-room DIR` | the front desk, from the rooms' records (`api/v1/records/`) | new |
| `library add-shelf`, `move`, `split`, `merge`, `withdraw`, `merge-ids` | librarian operations: dry run by default, `--apply`, `--resume N`, `--undo N` | new |
| `library checkout`, `inventory`, `edition` | an edition's shelves in one folder; stocktaking; a combined release | new |
| `library reserve`, `release`, `wants` | reservations of cases before they are written; what the archive still needs | new |
| `library assemble`, `check-room`, `check-library` | builds rooms, front desk and generated repositories; checks one room; checks every link and address | new |
| `library version` | prints the version | new |

Examples:

```sh
library validate --data path/to/ufo-records
library --repo path/to/ufo-records build site --out build/site
library build site --data path/to/ufo-records --split-index path/to/catalog/where --part ufo-early --out build/ufo-early
library catalog build --shelves catalog/shelves.yaml --stacks ufo-records=path/to/ufo-records --out catalog
library catalog check catalog --stacks ufo-records=path/to/ufo-records
```

The librarian commands (add-shelf, move, split, merge, checkout, inventory, withdraw, merge-ids, edition, reserve,
release, wants) are described in [docs/librarian.md](docs/librarian.md): the safe order of a move, resume, undo, and
the generated repositories (`api`, `data`, `records`). They work on local checkouts and never push: a step that needs
a push or a deployment stops and says what to publish.

## What is in here

| Folder | What |
|---|---|
| `src/xenograph_library/schema/` | JSON Schemas of every record type and the vocabularies (`vocab/`) |
| `src/xenograph_library/validate/` | the validator and the privacy check (patterns, and an allowlist for the toolkit's own files) |
| `src/xenograph_library/build/` | the record loader, the tables (SQLite, Parquet), tidy, the Books and media list |
| `src/xenograph_library/site/` | the site builder, its templates, styles and scripts, the site checks, the room (split) build |
| `src/xenograph_library/split/` | the partition rule and the trial's tools (rooms by topic and years: `parts.yaml`) |
| `src/xenograph_library/catalog/` | catalog build and check |
| `src/xenograph_library/librarian/` | the librarian commands, the front desk and generated repositories, the library checks |
| `tests/` | unit tests and fixtures: bad records the validator must refuse, invented ghost records for a second topic, catalogs the check must refuse |
| `docs/librarian.md` | the librarian commands: arguments, the safe order of a move, undo, resume |
| `docs/map.md` | the map of cases (`/map/`): where the pins come from, how to add new ones, the background map, licences |

The modules were moved from the archive repository as they were. Each still runs as a script with its own options;
the `library` command runs it, and the data repository comes from `--repo` (environment variable `XENO_DATA_REPO`).
Files that belong to a data repository are read from it: records, write-ups, `README.md`, `AGENTS.md`, `VERSION`,
hosted pictures. Site settings (`site_config.yaml`, `featured.yaml`, `verification.yaml`, `bluebook_years.yaml`) and the
privacy allowlist are read from the data repository's `site/` and `validate/` folders when it has them, else from the
toolkit's copies.

## Tests

```sh
pip install -e .
python -m unittest discover -s tests
python tests/test_reader.py
```

`tests/rehearsal.py` runs the librarian's rehearsal on copies of two rooms of the records repository and the ghost
fixtures (moves, stops and resumes, undo, split and merge, withdraw, merge-ids, inventory); it needs a checkout of the
records repository and of the catalog and takes about half an hour.

`.github/workflows/test.yml` runs the cheap checks first (unit tests and fixtures), then the toolkit against the
present public records repository.

## Licences

Code: Apache 2.0 ([LICENSE](LICENSE)). The vocabularies in `schema/vocab/`: CC BY 4.0, as the records
([DATA_LICENSE](DATA_LICENSE)).
