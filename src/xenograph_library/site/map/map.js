/* The map page. Reads /map/cases.json (site/map_page.py) and shows the full cases; then reads /map/reports/index.json and
   adds the witness reports. The index holds what pins, filters and counts need; titles come in files of a few hundred
   nearby reports, when a pin or a part of the list needs them. The view and the filters are kept in the address
   (#map=zoom/lat/lon&from=1947&to=1969&country=France&collection=...&show=reports&case=slug, or &report=id&at=lat/lon).
   Cases and reports are grouped apart: cases are round, reports square. Pins are ordinary buttons laid over the map,
   so they show whether or not the background map loads: country outlines come from this site, the detailed background
   from the service named in site_config.yaml. The list below the map works without the map. */
(function () {
  "use strict";
  var doc = document, root = doc.getElementById("case-map");
  if (!root) return;
  var $ = function (sel) { return root.querySelector(sel); };
  var form = $("form"), count = $(".map-count"), frame = $(".map-frame"), card = $(".map-card"), note = $(".map-note"),
      list = $(".map-rows"), listNote = $(".map-list-note"), more = $(".map-more");
  var PAGE = 25, NEAR = { c: 46, r: 58 }, MAX_ZOOM = 12, WORLD = [[-168, -52], [178, 74]];
  var cases = [], reports = [], shown = [], kept = { c: [], r: [] }, listed = 0, map = null, pins = {}, opened = null;
  var files = [], total = parseInt(root.dataset.reportTotal, 10) || 0, loading = "";    /* loading: "", "now", "done", "failed" */
  var state = { from: 0, to: 0, country: "", collection: "", show: "", open: "", report: "", at: "" };

  function el(tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function num(n) { return n.toLocaleString("en"); }
  function cases_(n) { return num(n) + (n === 1 ? " case" : " cases"); }
  function reports_(n) { return num(n) + (n === 1 ? " report" : " reports"); }
  function place(c) {
    var s = Math.sin(c.lat * Math.PI / 180);
    c.x = (c.lon + 180) / 360;
    c.y = 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI);
    return c;
  }

  /* ---------- data */
  function read(d) {
    var at = {};
    d.fields.forEach(function (f, i) { at[f] = i; });
    return d.rows.map(function (r, i) {
      var exact = d.exact[r[at.exact]], path = r[at.path];
      return place({ i: i, id: path, url: path.charAt(0) === "/" ? path : "/events/" + path + "/", title: r[at.title], date: r[at.date],
               from: r[at.year], to: r[at.end_year], lat: r[at.lat], lon: r[at.lon], exact: exact[0], town: !!exact[1],
               place: d.places[r[at.place]], country: d.countries[r[at.country]], ready: true });
    });
  }
  function readReports(d) {
    files = d.files.map(function (f, i) { return { name: f[0], first: f[1], end: i + 1 < d.files.length ? d.files[i + 1][1] : d.lat.length, got: null }; });
    var f = 0, out = d.lat.map(function (lat, i) {
      while (i >= files[f].end) f++;
      var y = Math.floor(d.when[i] / 10000);
      return place({ i: i, r: true, file: files[f], from: y, to: y, when: d.when[i] || 99999999, lat: lat / 100, lon: d.lon[i] / 100,
                     town: !!(d.flags[i] & 1), member: !!(d.flags[i] & 2), country: d.countries[d.country[i]],
                     collection: d.collections[d.collection[i]], ready: false });
    });
    byRow = out.slice();
    return out.sort(function (a, b) { return a.when - b.when || a.i - b.i; });      /* oldest first, as the cases are */
  }
  var byRow = [];
  /* the titles of these reports: loads the files they are in, once each */
  function fill(items) {
    var need = [];
    items.forEach(function (c) { if (!c.ready && need.indexOf(c.file) < 0) need.push(c.file); });
    return Promise.all(need.map(function (f) {
      if (!f.got) {
        f.got = fetch(root.dataset.reports + f.name + ".json").then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
          d.rows.forEach(function (r, k) {
            var c = byRow[f.first + k], path = r[0];
            c.id = path; c.url = path.charAt(0) === "/" ? path : "/records/" + path + "/";
            c.title = r[1]; c.date = r[2]; c.exact = d.exact[r[3]]; c.place = d.places[r[4]];
            c.cases = r[5].map(function (n) { return d.cases[n]; });
            c.ready = true;
          });
        });
        f.got.catch(function () { f.got = null; });       /* a later try may succeed */
      }
      return f.got;
    }));
  }
  function filter() {
    function fits(c) {
      return (!state.country || c.country === state.country) && (!state.from || c.to >= state.from) &&
             (!state.to || (c.from && c.from <= state.to)) && (!state.collection || c.collection === state.collection);
    }
    kept = { c: state.show === "reports" ? [] : cases.filter(fits), r: state.show === "cases" ? [] : reports.filter(fits) };
    groups = {};
  }

  /* ---------- grouping: pins of a kind closer than NEAR pixels at a whole zoom level are one */
  var groups = {};
  function grouped(kind, z) {
    if (groups[kind + z]) return groups[kind + z];
    var size = 512 * Math.pow(2, z), cells = {}, out = [], near = NEAR[kind];
    kept[kind].forEach(function (c) {
      var px = c.x * size, py = c.y * size, cx = Math.floor(px / near), cy = Math.floor(py / near), best = null, bd = near * near;
      for (var dx = -1; dx < 2; dx++) for (var dy = -1; dy < 2; dy++) (cells[(cx + dx) + "," + (cy + dy)] || []).forEach(function (g) {
        var d = (g.px - px) * (g.px - px) + (g.py - py) * (g.py - py);
        if (d < bd) { bd = d; best = g; }
      });
      if (best) { best.of.push(c); return; }
      best = { px: px, py: py, of: [c] };
      (cells[cx + "," + cy] = cells[cx + "," + cy] || []).push(best);
      out.push(best);
    });
    out.forEach(function (g) {             /* the pin sits on the case nearest the middle of its group */
      var n = g.of.length, mx = 0, my = 0, one = g.of[0], bd = Infinity;
      g.of.forEach(function (c) { mx += c.x / n; my += c.y / n; });
      g.of.forEach(function (c) { var d = (c.x - mx) * (c.x - mx) + (c.y - my) * (c.y - my); if (d < bd - 1e-15) { bd = d; one = c; } });
      g.key = kind + z + "|" + one.i + "|" + g.of[0].i + "|" + n;
      g.mid = one;
      g.px = one.x * size; g.py = one.y * size; g.off = [0, 0];
      g.lat = one.lat; g.lon = one.lon;
    });
    if (kind === "r" && kept.c.length) aside(out, grouped("c", z));
    return (groups[kind + z] = out);
  }
  function half(g) { var n = g.of.length; return n > 999 ? 25 : n > 99 ? 21 : n > 1 ? 17 : 11; }
  /* a pin of reports that would lie under a pin of cases steps aside, to the nearest free place round it, so that both
     can be seen and pressed; with no free place near, to where the least is covered */
  function aside(reps, round) {
    var cells = {}, CELL = 60;
    function near(x, y, each) {
      var cx = Math.floor(x / CELL), cy = Math.floor(y / CELL);
      for (var dx = -1; dx < 2; dx++) for (var dy = -1; dy < 2; dy++) (cells[(cx + dx) + "," + (cy + dy)] || []).forEach(each);
    }
    function put(x, y, h, main) { var k = Math.floor(x / CELL) + "," + Math.floor(y / CELL); (cells[k] = cells[k] || []).push({ x: x, y: y, h: h, main: main }); }
    function covered(x, y, h) {              /* under a case weighs more than beside another pin of reports */
      var sum = 0;
      near(x, y, function (o) {
        var d = Math.sqrt((o.x - x) * (o.x - x) + (o.y - y) * (o.y - y)), over = o.h + h + 1 - d;
        if (over > 0) sum += over * (o.main ? 3 : 1);
      });
      return sum;
    }
    round.forEach(function (g) { put(g.px, g.py, half(g), true); });
    var move = reps.filter(function (g) {
      var h = half(g), hit = false;
      near(g.px, g.py, function (o) { if (o.main && Math.abs(o.x - g.px) < o.h + h && Math.abs(o.y - g.py) < o.h + h) hit = true; });
      if (!hit) put(g.px, g.py, h);
      return hit;
    });
    move.forEach(function (g) {
      var h = half(g), best = covered(g.px, g.py, h);
      for (var far = 14; far <= 56 && best > 0; far += 7) for (var turn = 0; turn < 16 && best > 0; turn++) {
        var ox = Math.round(far * Math.cos((turn + 1) * Math.PI / 8)), oy = Math.round(far * Math.sin((turn + 1) * Math.PI / 8));
        var c = covered(g.px + ox, g.py + oy, h);
        if (c < best) { best = c; g.off = [ox, oy]; }
      }
      put(g.px + g.off[0], g.py + g.off[1], h);
    });
  }
  function drawPins() {
    if (!map) return;
    var b = map.getBounds(), z = Math.max(0, Math.floor(map.getZoom() + 0.01)), keep = {};
    var padX = (b.getEast() - b.getWest()) * 0.1, padY = (b.getNorth() - b.getSouth()) * 0.1;
    ["r", "c"].forEach(function (kind) { grouped(kind, z).forEach(function (g) {
      if (g.lon < b.getWest() - padX || g.lon > b.getEast() + padX || g.lat < b.getSouth() - padY || g.lat > b.getNorth() + padY) return;
      keep[g.key] = 1;
      if (pins[g.key]) return;
      var n = g.of.length, one = g.of[0], rep = kind === "r", btn = el("button", rep ? "map-pin of-reports" : "map-pin");
      btn.type = "button";
      btn.appendChild(el("span", (rep ? "pin-rep" : "pin-dot") + (n > 1 ? " many" + (n > 99 ? " big" : "") : one.town ? "" : " area"), n > 1 ? num(n) : null));
      var marker = new maplibregl.Marker({ element: btn, offset: g.off }).setLngLat([g.lon, g.lat]).addTo(map);
      btn.setAttribute("aria-label", rep ? (n > 1 ? reports_(n) + ", " : "Witness report, ") + (n > 1 ? "" : one.from ? one.from + ", " : "") + g.mid.country :
        n > 1 ? cases_(n) + " around " + g.mid.place : one.title + ", " + one.date);
      btn.addEventListener("click", function (e) { e.stopPropagation(); press(g, btn); });
      pins[g.key] = { marker: marker, btn: btn };
    }); });
    Object.keys(pins).forEach(function (k) { if (!keep[k]) { pins[k].marker.remove(); delete pins[k]; } });
  }
  function press(g, btn) {
    if (g.of.length > 1 && map.getZoom() < MAX_ZOOM - 0.5) {
      var lats = g.of.map(function (c) { return c.lat; }), lons = g.of.map(function (c) { return c.lon; });
      var w = Math.min.apply(null, lons), e = Math.max.apply(null, lons), s = Math.min.apply(null, lats), n = Math.max.apply(null, lats);
      if (e - w > 0.005 || n - s > 0.005) {
        close();
        var cam = map.cameraForBounds([[w, s], [e, n]], { padding: 50, maxZoom: MAX_ZOOM });
        map.easeTo({ center: cam ? cam.center : [(w + e) / 2, (s + n) / 2], zoom: Math.min(MAX_ZOOM, Math.max(map.getZoom() + 1, cam ? cam.zoom : 0)) });
        return;
      }
    }
    open(g.of, btn);
  }

  /* ---------- the opened pin */
  function facts(c, into) {
    (c.cases || []).forEach(function (k) {        /* first: this is the same event as the case, not another one */
      var p = el("p", "map-member", "Part of the full case "), a = el("a", "", k[1]);
      a.href = k[0];
      p.appendChild(a);
      into.appendChild(p);
    });
    into.appendChild(el("p", "", c.date));
    into.appendChild(el("p", "", c.place));
    into.appendChild(el("p", "muted", c.exact));
    if (c.r) into.appendChild(el("p", "", "Witness report from: " + c.collection));
  }
  function link(c, cls, text) {
    var a = el("a", cls, text);
    a.href = c.url;
    return a;
  }
  function open(of, btn, quiet) {
    close(true);
    card_++;
    card.onscroll = null;
    opened = btn || null;
    if (btn) btn.setAttribute("aria-expanded", "true");
    card.textContent = "";
    var x = el("button", "map-close", "\u00d7");
    x.type = "button";
    x.setAttribute("aria-label", "Close");
    x.addEventListener("click", function () { close(); });
    card.appendChild(x);
    var one = of.length === 1, body = el("div");
    card.appendChild(el("h2", "", one ? of[0].title || "Loading the report \u2026" : (of[0].r ? reports_ : cases_)(of.length) + " at this spot"));
    card.appendChild(body);
    if (one) {
      whenFilled(of, body, function () {
        card.querySelector("h2").textContent = of[0].title;
        facts(of[0], body);
        body.appendChild(link(of[0], "btn", of[0].r ? "Open the report" : "Open the case"));
        if (of[0].r) { state.report = of[0].id; state.at = of[0].lat + "/" + of[0].lon; save(); }
        uncover(of[0]);
      });
    } else rows(of, body);
    card.hidden = false;
    card.scrollTop = 0;
    uncover(of[0]);
    if (!quiet) card.focus({ preventScroll: true });
    state.open = one && !of[0].r ? of[0].id : "";
    save();
  }
  var card_ = 0;               /* counts the cards: an answer that comes late must not fill the next one */
  function whenFilled(items, into, done) {
    var mine = card_, wait = items.some(function (c) { return !c.ready; }) ? el("p", "muted", "Loading \u2026") : null;
    if (!wait) { done(); return; }
    into.appendChild(wait);
    fill(items).then(function () { if (mine !== card_) return; wait.remove(); done(); }).catch(function () {
      if (mine === card_) wait.textContent = "This could not be loaded. Close it and try again.";
    });
  }
  /* a spot can hold hundreds: its list grows as it is scrolled */
  function rows(of, body) {
    var ul = el("ul"), more = el("button", "btn btn-ghost", "Show more"), at = 0, busy = false;
    more.type = "button";
    function next(focus) {
      if (busy || at >= of.length) return;
      busy = true;
      var part = of.slice(at, at + PAGE);
      more.hidden = true;
      whenFilled(part, body, function () {
        part.forEach(function (c, i) {
          var li = el("li"), a = link(c, "", c.title);
          li.appendChild(a); facts(c, li); ul.appendChild(li);
          if (focus && !i) a.focus({ preventScroll: false });
        });
        at += part.length;
        busy = false;
        more.hidden = at >= of.length;
        more.textContent = "Show more (" + num(of.length - at) + " left)";
      });
    }
    body.appendChild(ul);
    body.appendChild(more);
    more.addEventListener("click", function () { next(true); });
    card.onscroll = function () { if (card.scrollTop + card.clientHeight > card.scrollHeight - 200) next(); };
    next();
  }
  function uncover(c) {        /* move the map when the card would lie over the pin it belongs to */
    if (!map) return;
    var at = map.project([c.lon, c.lat]), f = frame.getBoundingClientRect(), k = card.getBoundingClientRect(), room = 40;
    var left = k.left - f.left, top = k.top - f.top;
    if (at.x < left - room || at.y < top - room || at.y > top + k.height + room) return;
    map.panBy(left > 100 ? [at.x - left + room, 0] : [0, at.y - Math.max(room, top / 2)], { duration: 300 });
  }
  function close(keepFocus) {
    if (card.hidden) return;
    var back = !keepFocus && card.contains(doc.activeElement) && opened && opened.isConnected ? opened : null;
    card.hidden = true;
    if (opened) opened.removeAttribute("aria-expanded");
    opened = null;
    card_++;
    state.open = state.report = state.at = "";
    if (back) back.focus({ preventScroll: true });
    if (!keepFocus) save();
  }

  /* ---------- the list */
  function isSet() { return !!(state.from || state.to || state.country || state.collection || state.show); }
  var listTurn = 0;
  function drawList(grown) {          /* grown: the reports have just come in below the cases, keep what is listed */
    var b = map && map.getBounds(), inView = function (c) {
      return c.lon >= b.getWest() && c.lon <= b.getEast() && c.lat >= b.getSouth() && c.lat <= b.getNorth();
    };
    var c = b ? kept.c.filter(inView) : kept.c, r = b ? kept.r.filter(inView) : kept.r, set = isSet(), said = [];
    shown = c.concat(r);
    if (state.show !== "reports" && !state.collection) said.push(num(c.length) + " of " + cases_(cases.length));
    if (total && state.show !== "cases" && loading === "done") said.push(num(r.length) + " of " + reports_(total));
    var out = kept.c.length + kept.r.length - shown.length, both = r.filter(function (x) { return x.member; }).length;
    count.textContent = (said.length ? "Showing " + said.join(" and ") + " with a pin" : "") +
      (out ? "; " + num(out) + (set ? " more that fit the filters are" : " more are") + " outside this view" : "") + (said.length ? "." : "") +
      (both ? " " + (both === 1 ? "1 of these reports belongs" : num(both) + " of these reports belong") + " to a full case." : "") +
      (state.collection && state.show !== "reports" ? " Full cases are not filed by collection, so only reports are shown." : "") +
      (total && state.show !== "cases" && loading === "now" ? " The reports are loading \u2026" : "") +
      (total && state.show !== "cases" && loading === "failed" ? " The reports could not be loaded; reload the page to try again." : "");
    form.querySelector("button").hidden = !set && shown.length > 0;
    listNote.textContent = shown.length ? (c.length && r.length ? "The cases and then the reports " : r.length ? "The reports " : "The cases ") +
      (map ? "in the part of the map you see" : "that match the filters") + ", oldest first." :
      loading === "now" && state.show !== "cases" ? "" : "Nothing with a pin here. Zoom out, or choose Show all.";
    if (grown && listed >= PAGE) { more.hidden = listed >= shown.length; return; }
    listTurn++;
    list.textContent = "";
    listed = 0;
    addRows();
  }
  function addRows(focus) {
    var part = shown.slice(listed, listed + PAGE), mine = listTurn;
    if (part.every(function (c) { return c.ready; })) { put(part, focus); return; }
    more.disabled = true;
    more.hidden = false;
    more.textContent = "Loading \u2026";
    clearTimeout(listWait);
    listWait = setTimeout(function () {                    /* the map may still be moving */
      if (mine !== listTurn) return;
      fill(part).then(function () { if (mine === listTurn) put(part, focus); }).catch(function () {
        if (mine === listTurn) { more.disabled = false; more.textContent = "Could not be loaded: try again"; }
      });
    }, focus ? 0 : 250);
  }
  var listWait = 0;
  function put(part, focus) {
    var first = null;
    part.forEach(function (c) {
      var li = el("li", c.r ? "is-report" : ""), txt = el("span"), a = link(c, "", c.title);
      first = first || a;
      txt.appendChild(a);
      txt.appendChild(el("span", "meta", (c.r ? "Report \u00b7 " : total ? "Full case \u00b7 " : "") + c.date + " \u00b7 " + c.place +
        (c.r && c.cases.length ? " \u00b7 part of the full case " + c.cases[0][1] : "")));
      li.appendChild(txt);
      if (map) {
        var b = el("button", "map-show", "On the map");
        b.type = "button";
        b.setAttribute("aria-label", "Show on the map: " + c.title);
        b.addEventListener("click", function () { goTo(c); });
        li.appendChild(b);
      }
      list.appendChild(li);
    });
    listed += part.length;
    more.disabled = false;
    more.textContent = "Show more";
    more.hidden = listed >= shown.length;
    if (focus && first) first.focus();
  }
  function goTo(c) {
    var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    frame.scrollIntoView({ block: "center", behavior: still ? "auto" : "smooth" });
    map.jumpTo({ center: [c.lon, c.lat], zoom: Math.max(map.getZoom(), c.town ? 7 : 5) });
    open([c]);
  }

  /* ---------- the address */
  var writing = "";
  function save() {
    var p = [];
    if (map) { var m = map.getCenter(); p.push("map=" + [map.getZoom().toFixed(2), m.lat.toFixed(2), m.lng.toFixed(2)].join("/")); }
    ["from", "to", "country", "collection", "show"].forEach(function (k) { if (state[k]) p.push(k + "=" + encodeURIComponent(state[k])); });
    if (state.open) p.push("case=" + encodeURIComponent(state.open));
    if (state.report) p.push("report=" + encodeURIComponent(state.report), "at=" + state.at);
    writing = "#" + p.join("&");
    history.replaceState(null, "", writing);
  }
  function load() {
    var got = {};
    location.hash.slice(1).split("&").forEach(function (s) {
      var i = s.indexOf("=");
      if (i > 0) try { got[s.slice(0, i)] = decodeURIComponent(s.slice(i + 1)); } catch (e) { /* a broken address: ignore that bit */ }
    });
    state.from = parseInt(got.from, 10) || 0;
    state.to = parseInt(got.to, 10) || 0;
    state.country = got.country || "";
    state.open = got["case"] || "";
    state.report = got.report || "";
    state.at = got.at || "";
    state.show = total && (got.show === "cases" || got.show === "reports") ? got.show : "";
    state.collection = total && got.collection || "";
    if (total) {
      form.elements.show.value = state.show;
      form.elements.collection.value = state.collection;
      if (form.elements.collection.selectedIndex < 0) form.elements.collection.value = state.collection = "";
    }
    form.elements.from.value = state.from || "";
    form.elements.to.value = state.to || "";
    form.elements.country.value = state.country;
    if (form.elements.country.selectedIndex < 0) form.elements.country.value = state.country = "";
    var v = (got.map || "").split("/").map(Number);
    return v.length === 3 && v.every(isFinite) && Math.abs(v[1]) <= 85 && Math.abs(v[2]) <= 180 ? { zoom: Math.min(MAX_ZOOM, Math.max(0, v[0])), center: [v[2], v[1]] } : null;
  }
  function openReport(view) {              /* the address names the report and its spot: the spot tells the file */
    var id = state.report, at = state.at.split("/").map(Number);
    if (!id || loading !== "done") return;
    var near = reports.filter(function (c) { return Math.abs(c.lat - at[0]) < 0.006 && Math.abs(c.lon - at[1]) < 0.006; });
    fill(near).then(function () {
      var c = near.filter(function (x) { return x.id === id; })[0];
      if (!c || state.report !== id || !card.hidden) return;
      if (map && !view) map.jumpTo({ center: [c.lon, c.lat], zoom: c.town ? 7 : 5 });
      open([c], null, true);
    }).catch(function () { /* the pin is still there to press */ });
  }
  function openFromAddress(view) {
    openReport(view);
    var c = cases.filter(function (x) { return x.id === state.open; })[0];
    if (!c) return;
    if (map && !view) map.jumpTo({ center: [c.lon, c.lat], zoom: c.town ? 7 : 5 });
    open([c], null, true);
  }

  /* ---------- the background */
  function outlines() {
    var css = getComputedStyle(doc.documentElement), v = function (n) { return css.getPropertyValue(n).trim(); };
    return { version: 8, sources: { land: { type: "geojson", data: new URL(root.dataset.outlines, location.href).href, attribution: "Natural Earth" } },
             layers: [{ id: "sea", type: "background", paint: { "background-color": v("--sea") } },
                      { id: "land", type: "fill", source: "land", paint: { "fill-color": v("--land") } },
                      { id: "borders", type: "line", source: "land", paint: { "line-color": v("--muted"), "line-width": 0.7 } }] };
  }
  function getJson(url) {
    var stop = new AbortController(), t = setTimeout(function () { stop.abort(); }, 8000);
    return fetch(url, { signal: stop.signal }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .finally(function () { clearTimeout(t); });
  }
  var turn = 0, tileOk = false, tileBad = 0;
  function plain() {
    note.textContent = "The detailed background could not be loaded, so the pins are shown on simple country outlines.";
    note.hidden = false;
  }
  function background() {
    var mine = ++turn, url = root.dataset.style;
    map.setStyle(outlines(), { diff: false });
    note.hidden = true;
    if (!url) return;
    /* the style alone proves little: ask for its tile list too before leaving the outlines */
    getJson(url).then(function (style) {
      var lists = Object.keys(style.sources).map(function (k) { return style.sources[k].url; }).filter(Boolean);
      return Promise.all(lists.map(getJson)).then(function () { return style; });
    }).then(function (style) {
      if (mine !== turn) return;
      tileOk = false; tileBad = 0;
      map.setStyle(style, { diff: false });
    }).catch(function () { if (mine === turn) plain(); });
  }

  function startMap(view) {
    try {
      if (!window.maplibregl) throw new Error("no map software");
      map = new maplibregl.Map({ container: $(".map-view"), style: outlines(), maxZoom: MAX_ZOOM, minZoom: 0, renderWorldCopies: false,
        dragRotate: false, pitchWithRotate: false, touchPitch: false, attributionControl: { compact: true },
        bounds: view ? undefined : WORLD, center: view ? view.center : undefined, zoom: view ? view.zoom : undefined });
    } catch (e) {
      map = null;
      frame.classList.add("no-map");
      note.textContent = "The map cannot be drawn in this browser. The list below has " + (total ? "everything" : "every case") + " with a pin.";
      note.hidden = false;
      return;
    }
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
    map.on("moveend", function () { drawPins(); drawList(); save(); });
    map.on("click", function () { close(); });
    map.on("data", function (e) { if (e.tile && e.sourceId !== "land" && e.tile.state === "loaded") tileOk = true; });
    map.on("error", function (e) {
      if (e.sourceId && e.sourceId !== "land" && !tileOk && ++tileBad === 3) { turn++; map.setStyle(outlines(), { diff: false }); plain(); }
    });
    background();
  }

  /* ---------- start */
  function apply() { filter(); drawPins(); drawList(); }
  function changed() {
    if (total) {
      state.show = form.elements.show.value;
      state.collection = form.elements.collection.value;
      if (state.show !== "cases") loadReports();
    }
    state.from = parseInt(form.elements.from.value, 10) || 0;
    state.to = parseInt(form.elements.to.value, 10) || 0;
    var was = state.country;
    state.country = form.elements.country.value;
    close();
    filter();
    if (map && state.country !== was) {     /* a new country: bring all its pins into view */
      var b = new maplibregl.LngLatBounds();
      kept.c.concat(kept.r).forEach(function (c) { b.extend([c.lon, c.lat]); });
      if (state.country && !b.isEmpty()) map.fitBounds(b, { padding: 50, maxZoom: 7, duration: 500 });
      else map.fitBounds(WORLD, { duration: 500 });
    }
    drawPins();
    drawList();
    save();
  }
  function loadReports() {                 /* after the cases, and not at all while only cases are asked for */
    if (!total || (loading && loading !== "failed")) return;
    loading = "now";
    fetch(root.dataset.reports + "index.json", { priority: "low" }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
      reports = readReports(d);
      loading = "done";
      filter();
      drawPins();
      drawList(true);
      root.dataset.ready = "reports";
      openReport(viewGiven);
    }).catch(function () { loading = "failed"; drawList(true); });
  }
  var viewGiven = null;
  [].forEach.call(doc.querySelectorAll(".map-none[data-src]"), function (box) {     /* the reports without a pin, on request */
    var got = false;
    box.addEventListener("toggle", function () {
      if (!box.open || got) return;
      got = true;
      var wait = box.querySelector("p");
      fetch(box.dataset.src).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (all) {
        var ul = el("ul"), b = el("button", "btn btn-ghost", "Show more"), at = 0;
        b.type = "button";
        function next(focus) {
          all.slice(at, at + 50).forEach(function (r, i) {
            var li = el("li"), a = el("a", "", r[1]);
            a.href = r[0]; li.appendChild(a); ul.appendChild(li);
            if (focus && !i) a.focus();
          });
          at += 50;
          b.hidden = at >= all.length;
          b.textContent = "Show more (" + num(Math.max(0, all.length - at)) + " left)";
        }
        b.addEventListener("click", function () { next(true); });
        wait.remove();
        box.appendChild(ul); box.appendChild(b);
        next();
      }).catch(function () { got = false; wait.textContent = "The list could not be loaded. Close and open it to try again."; });
    });
  });
  root.hidden = false;
  count.textContent = "Loading the cases \u2026";
  fetch(root.dataset.cases).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
    cases = read(d);
    var view = load();
    startMap(view);
    viewGiven = view;
    if (total && state.show !== "cases") loading = "soon";
    apply();
    root.dataset.ready = "cases";
    openFromAddress(view);
    if (loading === "soon") { loading = ""; setTimeout(function () { loadReports(); drawList(true); }, 0); }
    form.addEventListener("change", changed);
    form.addEventListener("submit", function (e) { e.preventDefault(); changed(); });
    form.addEventListener("reset", function () { setTimeout(function () { changed(); if (map) map.fitBounds(WORLD, { duration: 500 }); }, 0); });
    more.addEventListener("click", function () { addRows(true); });
    root.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
    window.addEventListener("hashchange", function () {
      if (location.hash === writing || location.hash.indexOf("=") < 0) return;     /* our own, or a link inside the page */
      close(true);
      var v = load();
      viewGiven = v;
      if (map && v) map.jumpTo(v);
      if (state.show !== "cases") loadReports();
      apply();
      openFromAddress(v);
    });
  }).catch(function () {
    count.textContent = "The cases could not be loaded. Try again, or use Countries and Year by year.";
  });
})();
