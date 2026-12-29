#!/usr/bin/env python3
"""Serve a split-site build the way GitHub Pages serves an organization site plus its project sites.

  python tools/split/serve_pages.py --sites <folder with front/ and one folder per part> [--port 8000]

  /              -> <sites>/front/      (the organization's own site: the front door)
  /<part>/...    -> <sites>/<part>/     (a project site per part, as at domain/<repo name>/)

Like GitHub Pages: a folder without its trailing slash gets a 301 to the slash form, /x serves x.html when there
is one, a missing file gets the 404.html of the site it falls in (the front door's when no part matches) with
status 404, and there are no other redirects. Every response carries Access-Control-Allow-Origin: *.
"""
import argparse
import http.server
import json
import mimetypes
import os
import posixpath
import sys
import threading
import time
import urllib.parse

LOG_FILE = os.environ.get("SERVE_PAGES_LOG")
LOG_LOCK = threading.Lock()
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")


def mounts_of(sites):
    return {name: os.path.join(sites, name) for name in os.listdir(sites)
            if os.path.isdir(os.path.join(sites, name)) and name != "front"}


def resolve(sites, mounts, raw_path):
    """(status, file or Location) for a URL path, as GitHub Pages would answer: 200 file, 301 location, 404 file."""
    url = urllib.parse.urlsplit(raw_path)
    path = posixpath.normpath(urllib.parse.unquote(url.path or "/"))
    if (url.path or "/").endswith("/") and path != "/":
        path += "/"
    q = f"?{url.query}" if url.query else ""
    seg = path.lstrip("/").split("/", 1)
    if seg[0] in mounts:
        root, rest = mounts[seg[0]], ("/" + seg[1]) if len(seg) > 1 else ""
        if rest == "":
            return 301, f"/{seg[0]}/{q}"
    else:
        root, rest = os.path.join(sites, "front"), path
    fs = os.path.join(root, *[p for p in rest.split("/") if p])
    if os.path.isdir(fs):
        if not rest.endswith("/"):
            return 301, url.path + "/" + q
        fs = os.path.join(fs, "index.html")
    elif not os.path.isfile(fs) and os.path.isfile(fs + ".html"):
        fs += ".html"
    if os.path.isfile(fs):
        return 200, fs
    nf = os.path.join(root, "404.html")
    if not os.path.isfile(nf):
        nf = os.path.join(sites, "front", "404.html")
    return 404, nf


def make_handler(sites, log):
    mounts = mounts_of(sites)

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle_one_request(self):
            try:
                super().handle_one_request()
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                self.close_connection = True      # the browser went away mid-response (a redirect); not an error

        def log_message(self, fmt, *args):
            if log:
                sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        def send(self, code, body=b"", ctype="text/html; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            if LOG_FILE:   # one JSON line per response, for counting bytes per page load (check_trial.py)
                with LOG_LOCK, open(LOG_FILE, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"t": time.time(), "path": self.path, "code": code, "bytes": len(body)}) + "\n")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            code, what = resolve(sites, mounts, self.path)
            if code == 301:
                return self.send(301, extra={"Location": what})
            if code == 200:
                with open(what, "rb") as fh:
                    body = fh.read()
                ctype = mimetypes.guess_type(what)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                    ctype += "; charset=utf-8"
                return self.send(200, body, ctype)
            body = open(what, "rb").read() if os.path.isfile(what) else b"Not found"
            return self.send(404, body)

    return H


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sites", required=True)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--log", action="store_true")
    a = ap.parse_args(argv)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(os.path.abspath(a.sites), a.log))
    print(f"serving {a.sites} at http://127.0.0.1:{a.port}/ (Ctrl+C stops)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
