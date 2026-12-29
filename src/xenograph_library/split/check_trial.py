#!/usr/bin/env python3
"""Check a split-site trial build (tools/split/build_trial.py) the way readers meet it.

  python tools/split/check_trial.py --trial <folder> [--browser] [--json out.json]

Static part (no server): every link in every HTML, JSON and XML file of every site, resolved as GitHub Pages would
(tools/split/serve_pages.py): ok, into a part not built in this trial (expected), or broken. Counts links that cross
from one site to another.
--browser: starts the local Pages server and headless Chrome (tools/split/browser_check.mjs) and tests permanent and
old addresses with and without JavaScript, the 404 lookup, and one search over all parts (bytes, time, topic filter).
"""
import argparse
import collections
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import serve_pages  # noqa: E402

BASE = "https://xenograph.org"
LINK_RX = re.compile(r'(?:href|src)="([^"#]*)(?:#[^"]*)?"|url=([^"\s>]+)')
JSON_RX = re.compile(r'"(/[A-Za-z0-9._~%/-]*)"')
ABS_RX = re.compile(re.escape(BASE) + r'(/[A-Za-z0-9._~%/-]*)')


def site_of(path, mounts):
    s = path.lstrip("/").split("/", 1)[0]
    return s if s in mounts else "front"


def static_check(trial, sample_broken=15):
    sites = os.path.join(trial, "sites")
    mounts = serve_pages.mounts_of(sites)
    idx = json.load(open(os.path.join(trial, "index", "index.json"), encoding="utf-8"))
    all_parts = {p["base"].strip("/") for p in idx["parts"]}
    cache = {}
    res = collections.Counter()
    cross = collections.Counter()
    broken = collections.Counter()
    unbuilt = collections.Counter()
    files = 0
    for site in ["front"] + sorted(mounts):
        root = os.path.join(sites, site)
        for dirpath, _d, fns in os.walk(root):
            if os.path.basename(dirpath) == "pagefind" or "pagefind" in dirpath.split(os.sep):
                continue
            for fn in fns:
                if not fn.endswith((".html", ".json", ".xml")) or fn == "openapi.json":   # OpenAPI paths are relative
                    continue
                files += 1
                text = open(os.path.join(dirpath, fn), encoding="utf-8", errors="replace").read()
                links = set()
                if fn.endswith(".html"):
                    for a, b in LINK_RX.findall(text):
                        links.add(a or b)
                else:
                    links.update(JSON_RX.findall(text))
                links.update(ABS_RX.findall(text))
                for ln in links:
                    if not ln.startswith("/") or ln.startswith("//"):
                        continue
                    if "{" in ln or "<" in ln:
                        continue
                    p = urllib.parse.urlsplit(ln).path
                    if p not in cache:
                        code, what = serve_pages.resolve(sites, mounts, p)
                        if code == 301:
                            code, what = serve_pages.resolve(sites, mounts, what)
                        cache[p] = code
                    code = cache[p]
                    tsite = site_of(p, mounts)
                    if code == 200:
                        res["ok"] += 1
                        if tsite != site:
                            cross[f"{site} -> {tsite}"] += 1
                    else:
                        first = p.lstrip("/").split("/", 1)[0]
                        if first in all_parts and first not in mounts:
                            res["into_unbuilt_part"] += 1
                            unbuilt[first] += 1
                        else:
                            res["broken"] += 1
                            broken[f"{site}: {p}"] += 1
    return {"files": files, "links": dict(res), "cross_site_ok": dict(cross.most_common()),
            "into_unbuilt_by_part": dict(unbuilt.most_common()), "broken_sample": broken.most_common(sample_broken),
            "broken_distinct": len(broken)}


# ---------------------------------------------------------------- browser tests
def start_server(trial, port):
    log = os.path.join(trial, "serve_log.jsonl")
    if os.path.exists(log):
        os.remove(log)
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "serve_pages.py"), "--sites", os.path.join(trial, "sites"),
                          "--port", str(port)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                         env=dict(os.environ, SERVE_PAGES_LOG=log))
    if not p.stdout.readline().startswith("serving"):
        raise SystemExit(f"the local Pages server did not start (is port {port} in use?)")
    return p


CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
STATS = {}


def http_status(origin, path):
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    op = urllib.request.build_opener(NoRedirect)
    try:
        r = op.open(origin + path)
        return r.status, len(r.read())
    except urllib.error.HTTPError as e:
        return e.code, 0


def nav_cases(trial, n_sample=60, seed=7, old_index=None):
    """Permanent addresses of a sample of built records, with and without JavaScript, and 404-lookup cases."""
    sites = os.path.join(trial, "sites")
    mounts = serve_pages.mounts_of(sites)
    idx = json.load(open(os.path.join(trial, "index", "index.json"), encoding="utf-8"))
    built = {i for i, p in enumerate(idx["parts"]) if p["base"].strip("/") in mounts}
    pages = sorted(k for k, v in idx["pages"].items() if v in built)
    rnd = random.Random(seed)
    sample = rnd.sample(pages, min(n_sample, len(pages)))
    for want in ("events/", "collections/", "claims/", "topics/", "proceedings/"):   # each kind at least twice
        sample += [k for k in pages if k.startswith(want)][:2]
    sample += [k for k in pages if "test-ghost" in k][:3]
    base = lambda k: idx["parts"][idx["pages"][k]]["base"]   # noqa: E731
    cases = []
    for js in (True, False):
        for k in sample:
            cases.append({"name": "permanent " + ("js" if js else "nojs"), "from": f"/{k}/", "want": f"{base(k)}{k}/",
                          "js": js})
    ev = next((k for k in pages if k.startswith("events/") and os.path.isdir(
        os.path.join(sites, base(k).strip("/"), *k.split("/"), "narrative"))), None)
    if ev:
        cases.append({"name": "404 lookup: sub-page with no forwarding page", "from": f"/{ev}/narrative/",
                      "want": f"{base(ev)}{ev}/narrative/"})
    recs = [k for k in pages if k.startswith("records/")]
    rec = recs[len(recs) // 2]
    cases.append({"name": "404 lookup: old part name (part split or removed)", "from": f"/ufo-1940s-old/{rec}/",
                  "want": f"{base(rec)}{rec}/"})
    other = [idx["parts"][i]["base"] for i in sorted(built) if idx["parts"][i]["base"] != base(rec)]
    cases.append({"name": "404 lookup: wrong part (record moved)", "from": f"{other[0]}{rec}/",
                  "want": f"{base(rec)}{rec}/"})
    cases.append({"name": "404 lookup: permanent address, no JavaScript (expected to fail)",
                  "from": f"/{ev}/narrative/", "want": f"{base(ev)}{ev}/narrative/", "js": False, "timeout": 3000})
    if old_index:      # after records moved or a part was split: the addresses readers saved before still work
        old = json.load(open(old_index, encoding="utf-8"))
        moved = sorted(k for k, v in old["pages"].items()
                       if k in idx["pages"] and old["parts"][v]["base"] != idx["parts"][idx["pages"][k]]["base"]
                       and idx["pages"][k] in built)
        pick = rnd.sample(moved, min(40, len(moved)))
        pick += [k for k in moved if k not in pick and not k.startswith("records/bluebook")][:5]
        for k in pick:
            cases.append({"name": "after move: old part address", "from": f"{old['parts'][old['pages'][k]]['base']}{k}/",
                          "want": f"{base(k)}{k}/"})
            cases.append({"name": "after move: permanent address, no JavaScript", "from": f"/{k}/",
                          "want": f"{base(k)}{k}/", "js": False})
        STATS["moved_pages"] = len(moved)
    return cases


SEARCHES = [("Mantell, all topics", "/search/?q=Mantell"), ("staircase, all topics", "/search/?q=staircase"),
            ("airship, all topics", "/search/?q=airship"), ("staircase, topic ufo", "/search/?q=staircase&topic=ufo"),
            ("staircase, topic ghosts", "/search/?q=staircase&topic=ghosts"),
            ("Mantell, topic ghosts", "/search/?q=Mantell&topic=ghosts")]


def browser_checks(trial, port, old_index=None):
    origin = f"http://127.0.0.1:{port}"
    out = {"old_browse": {p: http_status(origin, p)[0] for p in (
        "/years/", "/countries/", "/collections/", "/events/", "/years/1947/", "/search/", "/ufo-1940s",
        "/ufo-1940s/", "/records/doc-atlantaconstitution-1948-07-25-chiles-whitted", "/no-such-page/")}}
    cases = {"origin": origin, "chrome": CHROME, "nav": nav_cases(trial, old_index=old_index),
             "search": [{"name": n, "url": u} for n, u in SEARCHES]}
    tmp = os.path.join(trial, "browser_cases.json")
    res = os.path.join(trial, "browser_result.json")
    json.dump(cases, open(tmp, "w", encoding="utf-8"))
    env = dict(os.environ, TRIAL_TMP=trial)
    subprocess.run(["node", os.path.join(HERE, "browser_check.mjs"), tmp, res], check=True, env=env)
    r = json.load(open(res, encoding="utf-8"))
    summary = collections.defaultdict(lambda: collections.Counter())
    ms = collections.defaultdict(list)
    for c in r["nav"]:
        key = c["name"]
        summary[key]["ok" if c["ok"] else "fail"] += 1
        if c["ms"] is not None:
            ms[key].append(c["ms"])
    out["nav"] = {k: dict(v, median_ms=sorted(ms[k])[len(ms[k]) // 2] if ms[k] else None) for k, v in summary.items()}
    out["nav_fails"] = [c for c in r["nav"] if not c["ok"]][:12]
    out.update(STATS)
    # bytes per search page load, counted at the server (Pagefind's own fetches included)
    log = [json.loads(x) for x in open(os.path.join(trial, "serve_log.jsonl"), encoding="utf-8") if x.strip()]
    for s in r["search"]:
        by = collections.Counter()
        n = collections.Counter()
        for x in log:
            if s["t0"] - 0.05 <= x["t"] <= s["t1"] + 0.05:
                path = x["path"].split("?")[0]
                kind = "pagefind" if "/pagefind/" in path else "index" if "/api/v1/" in path else "page+assets"
                by[kind] += x["bytes"]
                n[kind] += 1
                if kind == "pagefind":
                    by["pagefind:" + (path.split("/")[1] if not path.startswith("/pagefind/") else "front")] += x["bytes"]
        s["server_bytes"] = dict(by)
        s["server_requests"] = dict(n)
        s.pop("bytes", None)
        s.pop("requests", None)
    out["search"] = r["search"]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trial", required=True)
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--json")
    ap.add_argument("--old-index", help="index.json from before records moved: also test the old addresses")
    a = ap.parse_args(argv)
    out = {"static": static_check(a.trial)}
    print(json.dumps(out["static"], indent=1))
    if a.browser:
        srv = start_server(a.trial, a.port)
        try:
            out["browser"] = browser_checks(a.trial, a.port, a.old_index)
        finally:
            srv.terminate()
            srv.wait()
        print(json.dumps(out["browser"], indent=1))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    bad = out["static"]["links"].get("broken", 0)
    if a.browser:
        b = out["browser"]
        bad += sum(v.get("fail", 0) for k, v in b["nav"].items() if "expected to fail" not in k)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
