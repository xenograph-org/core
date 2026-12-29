"""What every librarian command shares: the library (catalog, stacks, published sites, a work folder), the log,
git, building the catalog and the rooms, and reading what is published.

The published state is a folder with one sub-folder per GitHub Pages site, as the local Pages server serves it
(`library split serve --sites DIR`): `front/` is the front desk (the organization site at the root), every other
folder is a project site at /<name>/ (a room, or a generated repository: api, data, records). For the real library
that folder holds checkouts of those repositories; `--sites` may also be the published address (https://...), which
is enough to confirm steps but not to assemble the generated repositories.
"""
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

import yaml

from xenograph_library import scripts
from xenograph_library.catalog import core

DATE_ENV = "XENO_LIBRARY_DATE"          # fixes the date written in log lines (tests, rehearsals)
BASE_URL = "https://xenograph.org"
FRONT = "front"
OPEN_STATES = ("started", "copied", "published", "flipped", "forwarded", "undoing")
NOT_OPERATIONS = ("inventory", "checkout", "edition")      # one-line log entries, never open


class LibraryError(Exception):
    """A command cannot go on (the message says why and what to do)."""


def today():
    return os.environ.get(DATE_ENV) or datetime.date.today().isoformat()


def git(path, *args, check=True):
    r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if check and r.returncode != 0:
        raise LibraryError(f"git {' '.join(args)} in {os.path.basename(path)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip() if r.returncode == 0 else None


def is_git_top(path):
    top = git(path, "rev-parse", "--show-toplevel", check=False)
    return bool(top) and os.path.normcase(os.path.realpath(top)) == os.path.normcase(os.path.realpath(path))


def sha1_file(p):
    h = hashlib.sha1()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_text(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def tree_digest(root, skip=(".git",)):
    """{relative path: sha1} of every file under root."""
    out = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in skip)
        for f in sorted(files):
            p = os.path.join(d, f)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = sha1_file(p)
    return out


def replace_tree(src, dst):
    """Make dst a copy of src (a local 'publish': what a push and a Pages deployment do)."""
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def dump_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True, ensure_ascii=False)
        fh.write("\n")


def load_json(path, default=None):
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def page_path(card):
    """A record's permanent address from its card (the website's rule, site/build_site.py rec_url)."""
    rid, t = card["id"], card.get("type")
    if t == "collection":
        return f"/collections/{rid[4:] if rid.startswith('col-') else rid}/"
    if t in ("claim", "topic"):
        return f"/{t}s/{rid[4:] if rid[:4] in ('clm-', 'top-') else rid}/"
    if t == "event":
        sec = card.get("section") or "events"
        return f"/{sec}/{rid[4:] if rid.startswith('evt-') else rid}/"
    return f"/records/{core.safe_id(rid)}/"


def page_paths(card):
    """Every address a card's page may have: an event is under /events/ or, a proceeding, under /proceedings/
    (the card does not say which)."""
    p = page_path(card)
    return [p, "/proceedings/" + p[len("/events/"):]] if p.startswith("/events/") else [p]


# ---------------------------------------------------------------- reading what is published
class Sites:
    """The published library: a local folder of Pages sites, or the live address."""

    def __init__(self, where):
        self.where = where
        self.is_url = bool(where) and where.startswith(("http://", "https://"))
        self._mounts = None

    def mounts(self):
        SP = scripts.load("split/serve_pages.py")
        return SP.mounts_of(self.where)

    def get(self, path):
        """(status, body bytes, location) as GitHub Pages answers (redirects are not followed)."""
        if not self.where:
            raise LibraryError("--sites is needed to confirm what is published")
        if self.is_url:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            try:
                r = urllib.request.build_opener(NoRedirect).open(self.where.rstrip("/") + path, timeout=30)
                return r.status, r.read(), None
            except urllib.error.HTTPError as e:
                return e.code, b"", e.headers.get("Location")
        SP = scripts.load("split/serve_pages.py")
        code, what = SP.resolve(self.where, self.mounts(), path)
        if code == 301:
            return 301, b"", what
        body = b""
        if what and os.path.isfile(what):
            with open(what, "rb") as fh:
                body = fh.read()
        return code, body, None

    def follow(self, path, hops=4):
        """(final path, status, body): follows 301s and forwarding pages (meta refresh), as a reader without
        JavaScript arrives."""
        import re
        for _ in range(hops):
            code, body, loc = self.get(path)
            if code == 301:
                path = loc
                continue
            m = re.search(rb'http-equiv="refresh" content="0; url=([^"]+)"', body) if code == 200 else None
            if m:
                path = m.group(1).decode()
                continue
            return path, code, body
        return path, 0, b""

    def site_dir(self, name):
        if self.is_url or not self.where:
            return None
        return os.path.join(self.where, name)


# ---------------------------------------------------------------- the library
class Library:
    def __init__(self, catalog, stacks=None, sites=None, work=None, search=False, base_url=BASE_URL, commit=True):
        if not catalog or not os.path.isfile(os.path.join(catalog, "shelves.yaml")):
            raise LibraryError(f"--catalog {catalog}: no shelves.yaml there")
        self.catalog = os.path.abspath(catalog)
        self.stacks = {k: os.path.abspath(v) for k, v in core.parse_stacks(stacks or []).items()}
        self.sites = Sites(os.path.abspath(sites) if sites and not sites.startswith("http") else sites)
        self.work = os.path.abspath(work or os.path.join(os.path.dirname(self.catalog), "library-work"))
        self.search = search
        self.base_url = base_url
        self.commit = commit and is_git_top(self.catalog)
        self.known_ids_files = []          # extra known IDs for validating stacks (JSON [[id, type], ...])

    # -------------------------------------------------- lists
    def shelves(self, catalog=None):
        return core.Shelves(os.path.join(catalog or self.catalog, "shelves.yaml"))

    def shelf(self, name, catalog=None):
        s = self.shelves(catalog).by_name.get(name)
        if not s:
            raise LibraryError(f"no shelf {name} in shelves.yaml")
        return s

    def read_shelves_yaml(self, catalog=None):
        with open(os.path.join(catalog or self.catalog, "shelves.yaml"), encoding="utf-8") as fh:
            return fh.read()

    def pins(self, catalog=None):
        return core.load_pins(os.path.join(catalog or self.catalog, "pins.yaml"))

    def log(self):
        return core.load_log(os.path.join(self.catalog, "log.jsonl"))

    def operations(self):
        return core.operations(self.log())

    def operation(self, n):
        for k, e in self.operations():
            if k == n:
                return e
        raise LibraryError(f"no operation {n} in the log")

    def open_operations(self):
        return [(k, e) for k, e in self.operations()
                if e.get("op") not in NOT_OPERATIONS and e.get("state") in OPEN_STATES]

    def refuse_if_open(self, allow=None):
        for k, e in self.open_operations():
            if k != allow:
                raise LibraryError(f"operation {k} ({e.get('op')}, {e.get('state')}) is open: finish it with "
                                   f"`library {e.get('op')} --resume {k} --apply` or undo it with "
                                   f"`library {e.get('op')} --undo {k} --apply`")

    def next_n(self):
        ns = [e.get("n") for _n, e, _err in self.log() if e and isinstance(e.get("n"), int)]
        return (max(ns) if ns else 0) + 1

    def append(self, entry, message=None):
        """Write one log line (and commit the catalog when it is a git checkout). Returns the line."""
        line = {"n": self.next_n()}
        line.update(entry)
        line.setdefault("date", today())
        with open(os.path.join(self.catalog, "log.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        self.commit_catalog(message or f"library: log {line['n']} ({line.get('op') or 'step'} {line.get('state')})")
        return line

    def commit_catalog(self, message):
        if not self.commit:
            return None
        git(self.catalog, "add", "-A")
        if git(self.catalog, "status", "--porcelain"):
            git(self.catalog, "commit", "-q", "-m", message)
        return git(self.catalog, "rev-parse", "HEAD")

    # -------------------------------------------------- the catalog
    def build_catalog(self, catalog=None, write=True):
        """Rebuild a catalog's generated files from its lists and the stacks; returns (files, problems)."""
        cat = catalog or self.catalog
        shelves = self.shelves(cat)
        log = core.load_log(os.path.join(cat, "log.jsonl"))
        try:
            cards, stacks = core.build_cards(shelves, self.stacks, self.pins(cat), log)
        except core.CatalogError as e:
            raise LibraryError(f"catalog build: {e}")
        files = core.generated_files(shelves, cards, core.summary(shelves, cards, stacks))
        if write:
            core.write_generated(cat, files)
        problems = [r for r in core.check(cat, self.stacks) if r[0] == "problem"] if write else []
        return files, problems

    def cards(self, catalog=None):
        read, _p = core.read_cards(catalog or self.catalog)
        return {c["id"]: c for c, _f, _n in read}

    def stage_catalog(self, n, edit):
        """A proposed catalog in the work folder: the lists copied, `edit(folder)` applied, then built.
        Returns the folder."""
        out = os.path.join(self.op_dir(n), "catalog")
        if os.path.isdir(out):
            shutil.rmtree(out)
        os.makedirs(out)
        for f in ("shelves.yaml", "pins.yaml", "log.jsonl"):
            src = os.path.join(self.catalog, f)
            if os.path.isfile(src):
                shutil.copyfile(src, os.path.join(out, f))
        edit(out)
        _files, problems = self.build_catalog(out)
        if problems:
            raise LibraryError("the proposed catalog has problems: " + "; ".join(f"{c} {w}: {m}"
                                                                                for _l, c, w, m in problems[:5]))
        return out

    def op_dir(self, n):
        return os.path.join(self.work, f"op-{n}")

    # -------------------------------------------------- building
    def stacks_for_topic(self, topic, catalog=None):
        sh = self.shelves(catalog)
        names = [s["name"] for s in sh.of_kind("stacks") if s.get("topic") == topic and s["name"] in self.stacks]
        if not names:
            raise LibraryError(f"no stacks checkout of topic {topic}: give --stacks NAME=PATH")
        return names

    def data_dir(self, name, catalog=None):
        s = self.shelf(name, catalog)
        return os.path.join(self.stacks[name], *(s.get("data") or "data").split("/"))

    def build_room(self, room, catalog, out, forwards=None):
        """Build one reading room with a catalog's address index (catalog: a catalog folder)."""
        sh = self.shelves(catalog)
        topic = sh.by_name[room]["topic"]
        mine = self.stacks_for_topic(topic, catalog)
        others = [n for n in self.stacks if n not in mine and n in sh.by_name]
        argv = ["--repo", self.stacks[mine[0]], "build", "site", "--data", self.data_dir(mine[0], catalog)]
        for n in mine[1:] + others:
            argv += ["--also-data", self.data_dir(n, catalog)]
        argv += ["--split-index", os.path.join(catalog, "where"), "--part", room, "--out", out,
                 "--base-url", self.base_url]
        if forwards:
            fp = out.rstrip("/\\") + ".forwards.json"
            dump_json(fp, forwards)
            argv += ["--forwards", fp]
        if not self.search:
            argv.append("--no-search")
        run_library(argv)
        return out

    def build_front(self, catalog, room_dirs, out):
        """The front desk, built from what the rooms publish (their records), with a catalog's address index."""
        sh = self.shelves(catalog)
        topics = [s.get("topic") for s in sh.of_kind("stacks") if s["name"] in self.stacks]
        repo = self.stacks[self.stacks_for_topic(topics[0], catalog)[0]] if topics else None
        argv = (["--repo", repo] if repo else []) + ["build", "site", "--split-index", os.path.join(catalog, "where"),
                                                     "--part", FRONT, "--out", out, "--base-url", self.base_url]
        dirs = [d for d in room_dirs if os.path.isdir(os.path.join(d, "api", "v1", "records"))]
        if not dirs:
            raise LibraryError("the front desk needs at least one built room")
        for d in dirs:
            argv += ["--from-room", d]
        if not self.search:
            argv.append("--no-search")
        run_library(argv)
        return out


def run_library_status(argv):
    """`library <argv>` in its own process (each build reads its data repository at start): (exit code, output)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    pkg = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = pkg + os.pathsep + env.get("PYTHONPATH", "")
    r = subprocess.run([sys.executable, "-m", "xenograph_library", *argv], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    return r.returncode, r.stdout + (r.stderr if r.returncode else "")


def run_library(argv):
    code, out = run_library_status(argv)
    if code != 0:
        raise LibraryError(f"library {' '.join(argv[:4])} ... failed:\n{out[-3000:]}")
    return out


def write_yaml_list(path, key, items, header):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(header)
        yaml.safe_dump({key: items}, fh, sort_keys=False, allow_unicode=True, width=110)
