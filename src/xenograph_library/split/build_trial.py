#!/usr/bin/env python3
"""Build the split-site trial: the index, then each part one at a time (a build reads every record: ~4 GB).

  python tools/split/build_trial.py --out <folder> [--parts front,ufo-1940s,ufo-early,ufo-shared,ghosts]

Writes <folder>/index/ (partition.py) and <folder>/sites/<part>/ (site/build_site.py --part); serve it with
tools/split/serve_pages.py. Ghost records are the invented test data in tests/split/ghosts-data/.
"""
import argparse
import os
import subprocess
import sys
import time

# CORE: the toolkit; REPO: the data repository (XENO_DATA_REPO, which `library --repo` sets; else the current folder)
CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.abspath(os.environ.get("XENO_DATA_REPO") or os.getcwd())
UFO = os.path.join(REPO, "data")
GHOSTS = os.path.join(REPO, "tests", "split", "ghosts-data")


def run(cmd):
    t = time.time()
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)
    return time.time() - t


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--parts", default="front,ufo-1940s,ufo-early,ufo-shared,ghosts")
    ap.add_argument("--scheme", default=os.path.join(CORE, "split", "parts.yaml"))
    ap.add_argument("--base-url", default="https://xenograph.org")
    ap.add_argument("--skip-index", action="store_true")
    a = ap.parse_args(argv)
    idx = os.path.join(a.out, "index")
    if not a.skip_index:
        run([sys.executable, os.path.join(CORE, "split", "partition.py"), "assign", "--scheme", a.scheme,
             "--out", idx])
    for part in a.parts.split(","):
        main_data, other = (GHOSTS, UFO) if part.startswith("ghosts") else (UFO, GHOSTS)
        sec = run([sys.executable, os.path.join(CORE, "site", "build_site.py"), "--out",
                   os.path.join(a.out, "sites", part), "--data", main_data, "--also-data", other,
                   "--split-index", idx, "--part", part, "--base-url", a.base_url])
        print(f"built {part} in {sec:.0f} s", flush=True)
    mark_unbuilt(a.out)
    return 0


def mark_unbuilt(out):
    """Trial only: parts the trial did not build are marked "search": false in the front door's parts.json, so the
    search box merges only what exists (on the real site every part is published)."""
    import json
    fp = os.path.join(out, "sites", "front", "api", "v1", "parts.json")
    if not os.path.isfile(fp):
        return
    d = json.load(open(fp, encoding="utf-8"))
    for p in d["parts"]:
        built = os.path.isdir(os.path.join(out, "sites", p["base"].strip("/")))
        p.pop("search", None)
        if not built:
            p["search"] = False
    with open(fp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=1)


if __name__ == "__main__":
    sys.exit(main())
