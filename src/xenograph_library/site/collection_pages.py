"""Pages inside a collection: one per release, magazine issue or year (whatever the files are naturally kept by), and
one per large file, so everything a collection holds can be reached by clicking through it.

Mixed into build_site.Site; build_site calls bind() first so the helpers it defines are available here. How a
collection is divided comes from site/collections.yaml (`browse`: releases, issues, years or blue-book). Nothing is
left out: files not tied to a release, pages about the collection and reports without a file get groups of their own.
"""
import re
from collections import defaultdict

plural = clip = human_date = first_sentence = safe_id = Html = SEP = None
TABLE_MAX = 250        # in a group with more witness reports than this, a file with several gets a page of its own
REPS_MIN = 5           # ... several: more than this
KIDS_MAX = 10          # a file with more parts than this gets a page of its own
ABOUT = {"web_page", "book", "encyclopedia_article", "press_release", "magazine_article", "newspaper_article",
         "newsletter", "transcription", "film"}
ISSUE = re.compile(r"\bvol\. (\d+) nos?\. (\d+(?:(?: and |-|/)\d+)?)(?:\s*\(([^()]*)\)|, ([^()]*)\))?")


def bind(**names):
    globals().update(names)


def year_of(date):
    v = date.get("value") if isinstance(date, dict) else date
    m = re.match(r"(\d{4})", str(v or ""))
    return m.group(1) if m else ""


def pages_text(pages):
    """'pages 4-9' for a plain page range; '' for a longer note (it is on the document's record page)."""
    p = str(pages or "").strip()
    if len(p) > 24 or not re.match(r"\d", p) or re.search(r"[A-Za-z]{3}", p):
        return ""
    return f"page {p}" if re.fullmatch(r"\d+", p) else f"pages {p}"


class CollectionPages:
    # ------------------------------------------------------------------ what is in it
    def col_docs(self, col):
        ids = list((col.get("members") or {}).get("documents") or [])
        for r in col.get("releases") or []:
            ids += r.get("refs") or []
        return [d for d in dict.fromkeys(ids) if self.by_id.get(d, ("",))[0] == "document"]

    def col_tree(self, col):
        """{docs, kids: file -> its part records, reps: file -> report rows, loose: rows without a file here}."""
        self.rep_index()
        docs = self.col_docs(col)
        have = set(docs)
        kids, reps, loose, child = defaultdict(list), defaultdict(list), [], set()
        for d in docs:
            up = (self.by_id[d][1].get("part_of") or {}).get("document")
            if up in have and up != d:
                kids[up].append(d)
                child.add(d)
        if not hasattr(self, "_reps_by_doc"):
            self._reps_by_doc = defaultdict(list)
            for r in self.recs["report"]:
                doc = (r.get("source_ref") or {}).get("document")
                if doc:
                    self._reps_by_doc[doc].append(self.rep_by_id[r["id"]])
        seen = set()
        for d in docs:
            for row in self._reps_by_doc.get(d, []):
                reps[d].append(row)
                seen.add(row["id"])
        for x in (col.get("members") or {}).get("reports") or []:
            if x in self.rep_by_id and x not in seen:
                loose.append(self.rep_by_id[x])
        return {"docs": docs, "kids": kids, "reps": reps, "loose": loose, "child": child}

    def tree_reps(self, tree, d):
        """The report rows of a file and of its parts, by date."""
        rows = {r["id"]: r for x in [d] + tree["kids"].get(d, []) for r in tree["reps"].get(x, [])}
        return sorted(rows.values(), key=lambda r: (r["sort"], r["place"].lower(), r["id"]))

    def issue_of(self, d, by_date):
        """(key, label) of the magazine issue an article is in, or None."""
        r = self.by_id[d][1]
        for text in ((r.get("part_of") or {}).get("title"), r.get("publication")):
            m = ISSUE.search(str(text or ""))
            if m:
                no = re.sub(r"\D+", "-", m.group(2))
                return f"vol-{int(m.group(1)):02d}-no-{no}", f"Vol. {m.group(1)} no. {m.group(2)}", (m.group(3) or m.group(4) or "").strip()
        t = (r.get("part_of") or {}).get("title")
        if t:
            pre = f"{self.col_place(by_date['col'])['name']} "
            t = re.sub(r"\s*\(.*", "", t[len(pre):] if t.startswith(pre) else t)
            return safe_id(re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-"))[:60], t, human_date(r.get("date"))
        return by_date.get(str((r.get("date") or {}).get("value") if isinstance(r.get("date"), dict) else r.get("date")))

    def col_groups(self, col):
        """The clickable groups of a collection, in order: [{slug, title, date, note, docs, extra, rows, part, rel}].
        part: the heading a group sits under on the collection's page. Cached."""
        cache = self.__dict__.setdefault("_col_groups", {})
        if col["id"] in cache:
            return cache[col["id"]]
        mode = self.col_place(col)["browse"]
        tree = self.col_tree(col)
        rels = col.get("releases") or []
        out, placed = [], set()
        top = lambda ids: [d for d in dict.fromkeys(ids) if d in self.by_id and self.by_id[d][0] == "document"
                           and not (d in tree["child"])]

        def add(slug, title, docs, part="", date="", note="", extra=(), rows=(), rel=None):
            placed.update(docs)
            out.append({"slug": slug, "title": title, "docs": docs, "part": part, "date": date, "note": note,
                        "extra": list(extra), "rows": list(rows), "rel": rel})
        if mode == "issues":
            where = {d: r for r in rels for d in r.get("refs") or []}
            known, by_date = {}, {"col": col}
            for d in where:                                  # issues named by their articles, then by date
                got = self.issue_of(d, by_date)
                if got:
                    known.setdefault(got[0], got)
                    dt = self.by_id[d][1].get("date")
                    by_date.setdefault(str(dt.get("value") if isinstance(dt, dict) else dt), got)
            for r in rels:
                iss = defaultdict(list)
                for d in top(r.get("refs") or []):
                    got = self.issue_of(d, by_date)
                    iss[got[0] if got else ""].append(d)
                num = lambda k: ([self.doc_sort_key(sorted(iss[k], key=self.doc_sort_key)[0])[0][:7].replace("None", "9999")]
                                 + [int(x) for x in re.findall(r"\d+", k)])
                for k in sorted((k for k in iss if k), key=lambda k: (num(k)[0], num(k)[1:])):
                    if k in {g["slug"] for g in out}:        # an issue across two editors' groups: one page
                        g = next(g for g in out if g["slug"] == k)
                        g["docs"] += iss[k]
                        placed.update(iss[k])
                        continue
                    add(k, known[k][1], iss[k], r.get("title") or r["id"], known[k][2])
                if iss.get(""):
                    add(safe_id(f"{r['id']}-no-issue".lower()), "Issue not recorded", iss[""], r.get("title") or r["id"])
        elif mode == "years":
            by = defaultdict(list)
            for d in top(tree["docs"]):
                by[year_of(self.by_id[d][1].get("date"))].append(d)
            for y in sorted(by, key=lambda y: (y == "", y)):
                add(y or "no-date", y or "No date", by[y])
        elif mode == "releases":
            for r in rels:
                refs = r.get("refs") or []
                docs = top(refs)
                kept = set(docs) | {k for d in docs for k in tree["kids"].get(d, [])}
                extra = [x for x in refs if x in self.by_id and x not in kept and self.by_id[x][0] != "report"]
                rows = [self.rep_by_id[x] for x in refs if x in self.rep_by_id]
                if not (docs or extra or rows):
                    continue
                add(safe_id(str(r["id"]).lower()), r.get("title") or str(r["id"]), docs, "", self.date_text(r.get("date")),
                    r.get("note") or "", extra, rows, r)
        rest = [d for d in top(tree["docs"]) if d not in placed]
        about = [d for d in rest if self.by_id[d][1].get("kind") in ABOUT and not tree["reps"].get(d) and not tree["kids"].get(d)]
        files = [d for d in rest if d not in set(about)]
        if mode != "blue-book":
            word = "an issue" if mode == "issues" else "a release"
            if files:
                add("other-files", f"Files not tied to {word}" if rels else "Files", files)
            have = {r["id"] for g in out for r in g["rows"]}
            loose = [r for r in tree["loose"] if r["id"] not in have]
            if loose:
                add("other-reports", "Witness reports without a file here", [], rows=loose)
        if about and mode != "blue-book":
            add("about", "Articles and pages about this collection", about)
        names = [g["title"] for g in out]
        for g in out:                                        # two releases with one name: the date tells them apart
            if mode == "releases" and names.count(g["title"]) > 1 and g["date"]:
                g["title"] += f" ({g['date']})"
        for g in out:
            g["all_docs"] = [x for d in g["docs"] for x in [d] + tree["kids"].get(d, [])]
            rows = {r["id"]: r for d in g["docs"] for r in self.tree_reps(tree, d)}
            rows.update({r["id"]: r for r in g["rows"]})
            g["rows"] = sorted(rows.values(), key=lambda r: (r["sort"], r["place"].lower(), r["id"]))
            big = len(g["rows"]) > TABLE_MAX and len(g["docs"]) > 1
            g["files"] = {d: safe_id(d[4:] if d.startswith("doc-") else d) for d in g["docs"]
                          if (big and len(self.tree_reps(tree, d)) > REPS_MIN) or (len(tree["kids"].get(d, [])) > KIDS_MAX and len(g["docs"]) > 1)}
        cache[col["id"]] = (tree, out)
        return cache[col["id"]]

    def col_subpaths(self, col):
        """The addresses of every page inside a collection (the front desk forwards each to the collection's room)."""
        base = self.rec_url(col["id"])
        _t, groups = self.col_groups(col)
        out = []
        for g in groups:
            out.append((f"{base}{g['slug']}/", g["title"]))
            out += [(f"{base}{g['slug']}/{s}/", self.title_of(d)) for d, s in g["files"].items()]
        return out

    # ------------------------------------------------------------------ lists
    def col_item(self, col, g, tree, d, nested=True):
        """One file or article of a group: title, byline, one line about it, where to read it, its parts."""
        r = self.by_id[d][1]
        a = r.get("author") or {}
        by = a.get("name") if isinstance(a, dict) else ""
        page = f"{self.rec_url(col['id'])}{g['slug']}/{g['files'][d]}/" if d in g["files"] else ""
        kids = tree["kids"].get(d, [])
        n = len(self.tree_reps(tree, d))
        meta = [x for x in (by or "", human_date(r.get("date")) if self.col_place(col)["browse"] != "issues" else "",
                            pages_text(r.get("pages"))) if x]
        held = [plural(n, "witness report")] if n else []
        if page and kids:
            held.append(plural(len(kids), "part"))
        links = self.doc_links(d)
        return {"href": page or self.rec_url(d), "title": r.get("title") or d, "meta": SEP.join(clip(m, 90) for m in meta),
                "text": first_sentence(r.get("summary") or "", 200), "held": ", ".join(held), "badge": Html(self.macro("ui", "badge", "Read in part", "warn") if self.pages_read(d) else self.doc_badge(d)),
                "read": links[0][0] if links else "", "record": self.rec_url(d) if page else "",
                "kids": [self.col_item(col, g, tree, k, False) for k in sorted(kids, key=self.part_key)]
                if nested and kids and not page else []}

    def part_key(self, d):
        r = self.by_id[d][1]
        m = re.search(r"\d+", str(r.get("pages") or ""))
        return (int(m.group(0)) if m else 10 ** 9, self.doc_sort_key(d))

    def cases_of(self, ids):
        evs = {e for x in ids for e in self.member_of.get(x, []) if e in self.by_id}
        return sorted((self.by_id[e][1] for e in evs), key=lambda e: (self.period_key(e), e["id"]))

    def write_group_page(self, col, path, title, crumbs, note, facts, items, rows, cases, extra, prev, nxt, what, details="",
                         record="", read="", source=""):
        pl = self.col_place(col)
        bits = ([plural(len(items), what)] if items else []) + ([plural(len(rows), "witness report")] if rows else []) \
            + ([plural(len(cases), "case")] if cases else [])
        desc = f"{title}, {pl['name']}" + (f": {', '.join(bits)}." if bits else ".")
        self.page(path, f"{title}: {pl['name']}", desc, "", crumbs=crumbs, yaml_paths=[col["_path"]],
                  ld={"@context": "https://schema.org", "@type": "CollectionPage", "name": f"{title}: {pl['name']}",
                      "description": desc, "url": self.base + path},
                  template="pages/collection_group.html",
                  page_ctx={"h1": title, "col_name": pl["name"], "col_href": self.rec_url(col["id"]), "note": note, "facts": facts,
                            "bits": bits, "items": items, "what": what, "prev": prev, "nxt": nxt, "record": record, "read": read, "source": source,
                            "table": self.table_html(rows, ["date", "place", "verdict", "case"]) if rows else "",
                            "n_rows": f"{len(rows):,}", "n_cases": f"{len(cases):,}", "details": details,
                            "cases": self.compact_list(cases) if cases else "",
                            "extra": [self.rec_link(x) for x in extra]})

    # ------------------------------------------------------------------ pages
    def build_collection_groups(self, col, up):
        """A page for every group and every large file. up: the breadcrumbs above the collection."""
        tree, groups = self.col_groups(col)
        pl, base = self.col_place(col), self.rec_url(col["id"])
        what = "article" if pl["browse"] == "issues" else "file"
        crumbs = up + [(pl["name"], base)]
        name = lambda g: g["title"] + (f" ({g['date']})" if pl["browse"] == "issues" and g["date"] else "")
        step = lambda i: {"href": f"{base}{groups[i]['slug']}/", "title": name(groups[i])} if 0 <= i < len(groups) else None
        for i, g in enumerate(groups):
            path = f"{base}{g['slug']}/"
            split_up = bool(g["files"]) and len(g["rows"]) > TABLE_MAX
            away = {r["id"] for d in g["files"] for r in self.tree_reps(tree, d)} if split_up else set()
            left = [r for r in g["rows"] if r["id"] not in away]
            rel = g["rel"] or {}
            items = [self.col_item(col, g, tree, d) for d in (
                sorted(g["docs"], key=self.part_key) if what == "article" else g["docs"] if g["rel"] else
                sorted(g["docs"], key=self.doc_sort_key))]
            cases = self.cases_of(g["all_docs"] + [r["id"] for r in g["rows"]])
            facts = [x for x in (g["part"], g["date"] if what == "file" else "", f"{plural(rel['count'], 'file')} by the publisher's count"
                                 if isinstance(rel.get("count"), int) and rel["count"] != len(g["docs"]) else "",
                                 f"{plural(len(away), 'more witness report')} on the pages of the files below" if away else "") if x]
            self.write_group_page(col, path, name(g), crumbs + [(name(g), None)], g["note"], facts, items, left, cases,
                                  g["extra"], step(i - 1), step(i + 1), what,
                                  self.release_details_html(col, g["rel"]["id"]) if rel else "", source=rel.get("url") or "")
            order = [d for d in g["docs"] if d in g["files"]]
            for j, d in enumerate(order):
                r = self.by_id[d][1]
                near = lambda k: {"href": f"{path}{g['files'][order[k]]}/", "title": clip(self.title_of(order[k]), 60)} \
                    if 0 <= k < len(order) else None
                links = self.doc_links(d)
                rows = self.tree_reps(tree, d)
                self.write_group_page(
                    col, f"{path}{g['files'][d]}/", r.get("title") or d,
                    crumbs + [(name(g), path), (r.get("title") or d, None)], r.get("summary") or "",
                    [x for x in (human_date(r.get("date")), pages_text(r.get("pages"))) if x],
                    [self.col_item(col, {**g, "files": {}}, tree, k, False) for k in sorted(tree["kids"].get(d, []), key=self.part_key)],
                    rows, self.cases_of([d] + tree["kids"].get(d, []) + [x["id"] for x in rows]), [], near(j - 1), near(j + 1), "part",
                    record=self.rec_url(d), read=links[0][0] if links else "")

    def collection_browse(self, col):
        """The first section of a collection's page: links to all its groups, under their headings where it has some."""
        pl, base = self.col_place(col), self.rec_url(col["id"])
        if pl["browse"] == "blue-book":
            _d, yrs = self.bb_official()
            tiles = [{"href": f"/blue-book/{y}/", "title": str(y), "date": "",
                      "sub": plural(self.bb_year_stats(y)["cases"], "case")} for y in yrs]
            return "Browse by year", self.render("partials/collection_browse.html", tiles=True, parts=[{"heading": "", "rows": tiles, "plain": False}])
        tree, groups = self.col_groups(col)
        if not groups:
            return "", ""
        tiles = pl["browse"] in ("issues", "years")
        what = "article" if pl["browse"] == "issues" else "file"
        parts = []
        for g in groups:
            if not parts or parts[-1]["heading"] != g["part"]:
                parts.append({"heading": g["part"], "rows": [], "plain": False})
            n = len(g["docs"])
            sub = [plural(n, what)] if n else []
            if g["rows"]:
                sub.append(plural(len(g["rows"]), "witness report"))
            parts[-1]["rows"].append({"href": f"{base}{g['slug']}/", "title": g["title"], "date": g["date"], "sub": ", ".join(sub),
                                      "note": re.sub(r"[;:,]\s*$", ".", first_sentence(g["note"], 180)), "anchor": safe_id(str(g["rel"]["id"])) if g["rel"] else ""})
        used = {str(g["rel"]["id"]) for g in groups if g["rel"]}
        plain = [] if pl["browse"] == "issues" else [
            {"href": "", "title": r.get("title") or str(r["id"]), "date": self.date_text(r.get("date")), "sub": "" if tiles else "nothing recorded from it yet",
             "note": r.get("note") or "", "anchor": safe_id(str(r["id"]))} for r in col.get("releases") or [] if str(r["id"]) not in used]
        if plain:
            parts.append({"heading": "How the files were released" if tiles else "Releases without files here", "rows": plain, "plain": True})
        return (pl["browse_heading"] or {"issues": "Browse by issue", "years": "Browse by year"}.get(pl["browse"], "Browse the releases" if col.get("releases") else "Browse the files"),
                self.render("partials/collection_browse.html", tiles=tiles, parts=parts))
