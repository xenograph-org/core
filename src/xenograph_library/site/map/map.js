/* The map page. Reads /map/cases.json (site/map_page.py), groups the pins, and keeps the view and the filters in the
   address (#map=zoom/lat/lon&from=1947&to=1969&country=France&case=slug). Pins are ordinary buttons laid over the map,
   so they show whether or not the background map loads: country outlines come from this site, the detailed background
   from the service named in site_config.yaml. The list below the map works without the map. */
(function () {
  "use strict";
  var doc = document, root = doc.getElementById("case-map");
  if (!root) return;
  var $ = function (sel) { return root.querySelector(sel); };
  var form = $("form"), count = $(".map-count"), frame = $(".map-frame"), card = $(".map-card"), note = $(".map-note"),
      list = $(".map-rows"), listNote = $(".map-list-note"), more = $(".map-more");
  var PAGE = 50, NEAR = 46, MAX_ZOOM = 12, WORLD = [[-168, -52], [178, 74]];
  var cases = [], shown = [], kept = [], listed = PAGE, map = null, pins = {}, opened = null;
  var state = { from: 0, to: 0, country: "", open: "" };

  function el(tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function cases_(n) { return n.toLocaleString("en") + (n === 1 ? " case" : " cases"); }

  /* ---------- data */
  function read(d) {
    var at = {};
    d.fields.forEach(function (f, i) { at[f] = i; });
    return d.rows.map(function (r, i) {
      var lat = r[at.lat], s = Math.sin(lat * Math.PI / 180), exact = d.exact[r[at.exact]], path = r[at.path];
      return { i: i, id: path, url: path.charAt(0) === "/" ? path : "/events/" + path + "/", title: r[at.title], date: r[at.date],
               from: r[at.year], to: r[at.end_year], lat: lat, lon: r[at.lon], exact: exact[0], town: !!exact[1],
               place: d.places[r[at.place]], country: d.countries[r[at.country]],
               x: (r[at.lon] + 180) / 360, y: 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI) };
    });
  }
  function filter() {
    kept = cases.filter(function (c) {
      return (!state.country || c.country === state.country) && (!state.from || c.to >= state.from) &&
             (!state.to || (c.from && c.from <= state.to));
    });
    groups = {};
  }

  /* ---------- grouping: cases closer than NEAR pixels at a whole zoom level share a pin */
  var groups = {};
  function grouped(z) {
    if (groups[z]) return groups[z];
    var size = 512 * Math.pow(2, z), cells = {}, out = [];
    kept.forEach(function (c) {
      var px = c.x * size, py = c.y * size, cx = Math.floor(px / NEAR), cy = Math.floor(py / NEAR), best = null, bd = NEAR * NEAR;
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
      g.key = z + "|" + one.i + "|" + g.of[0].i + "|" + n;
      g.mid = one;
      g.lat = one.lat; g.lon = one.lon;
    });
    return (groups[z] = out);
  }
  function drawPins() {
    if (!map) return;
    var b = map.getBounds(), z = Math.max(0, Math.floor(map.getZoom() + 0.01)), keep = {};
    var padX = (b.getEast() - b.getWest()) * 0.1, padY = (b.getNorth() - b.getSouth()) * 0.1;
    grouped(z).forEach(function (g) {
      if (g.lon < b.getWest() - padX || g.lon > b.getEast() + padX || g.lat < b.getSouth() - padY || g.lat > b.getNorth() + padY) return;
      keep[g.key] = 1;
      if (pins[g.key]) return;
      var n = g.of.length, btn = el("button", "map-pin"), one = g.of[0];
      btn.type = "button";
      btn.appendChild(el("span", "pin-dot" + (n > 1 ? " many" + (n > 99 ? " big" : "") : one.town ? "" : " area"), n > 1 ? n : null));
      var marker = new maplibregl.Marker({ element: btn }).setLngLat([g.lon, g.lat]).addTo(map);
      btn.setAttribute("aria-label", n > 1 ? cases_(n) + " around " + g.mid.place : one.title + ", " + one.date);
      btn.addEventListener("click", function (e) { e.stopPropagation(); press(g, btn); });
      pins[g.key] = { marker: marker, btn: btn };
    });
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
    into.appendChild(el("p", "", c.date));
    into.appendChild(el("p", "", c.place));
    into.appendChild(el("p", "muted", c.exact));
  }
  function link(c, cls, text) {
    var a = el("a", cls, text);
    a.href = c.url;
    return a;
  }
  function open(of, btn, quiet) {
    close(true);
    opened = btn || null;
    if (btn) btn.setAttribute("aria-expanded", "true");
    card.textContent = "";
    var x = el("button", "map-close", "\u00d7");
    x.type = "button";
    x.setAttribute("aria-label", "Close");
    x.addEventListener("click", function () { close(); });
    card.appendChild(x);
    if (of.length === 1) {
      card.appendChild(el("h2", "", of[0].title));
      facts(of[0], card);
      card.appendChild(link(of[0], "btn", "Open the case"));
    } else {
      card.appendChild(el("h2", "", cases_(of.length) + " at this spot"));
      var ul = el("ul");
      of.forEach(function (c) { var li = el("li"); li.appendChild(link(c, "", c.title)); facts(c, li); ul.appendChild(li); });
      card.appendChild(ul);
    }
    card.hidden = false;
    card.scrollTop = 0;
    uncover(of[0]);
    if (!quiet) card.focus({ preventScroll: true });
    state.open = of.length === 1 ? of[0].id : "";
    save();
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
    state.open = "";
    if (back) back.focus({ preventScroll: true });
    if (!keepFocus) save();
  }

  /* ---------- the list */
  function drawList() {
    var b = map && map.getBounds();
    shown = !b ? kept : kept.filter(function (c) {
      return c.lon >= b.getWest() && c.lon <= b.getEast() && c.lat >= b.getSouth() && c.lat <= b.getNorth();
    });
    var set = state.from || state.to || state.country, out = kept.length - shown.length;
    count.textContent = "Showing " + shown.length.toLocaleString("en") + " of " + cases_(cases.length) + " with a pin" +
      (out ? "; " + out.toLocaleString("en") + (set ? " more that fit the filters are" : " more are") + " outside this view" : "");
    form.querySelector("button").hidden = !set && shown.length > 0;
    listNote.textContent = shown.length ? "The cases " + (map ? "in the part of the map you see" : "that match the filters") + ", oldest first." :
      "No case with a pin here. Zoom out, or choose Show all.";
    list.textContent = "";
    listed = 0;
    addRows();
  }
  function addRows() {
    var first = null;
    shown.slice(listed, listed + PAGE).forEach(function (c) {
      var li = el("li"), txt = el("span"), a = link(c, "", c.title);
      first = first || a;
      txt.appendChild(a);
      txt.appendChild(el("span", "meta", c.date + " \u00b7 " + c.place));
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
    listed += PAGE;
    more.hidden = listed >= shown.length;
    return first;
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
    ["from", "to", "country"].forEach(function (k) { if (state[k]) p.push(k + "=" + encodeURIComponent(state[k])); });
    if (state.open) p.push("case=" + encodeURIComponent(state.open));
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
    form.elements.from.value = state.from || "";
    form.elements.to.value = state.to || "";
    form.elements.country.value = state.country;
    if (form.elements.country.selectedIndex < 0) form.elements.country.value = state.country = "";
    var v = (got.map || "").split("/").map(Number);
    return v.length === 3 && v.every(isFinite) && Math.abs(v[1]) <= 85 && Math.abs(v[2]) <= 180 ? { zoom: Math.min(MAX_ZOOM, Math.max(0, v[0])), center: [v[2], v[1]] } : null;
  }
  function openFromAddress(view) {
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
      note.textContent = "The map cannot be drawn in this browser. The list below has every case with a pin.";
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
    state.from = parseInt(form.elements.from.value, 10) || 0;
    state.to = parseInt(form.elements.to.value, 10) || 0;
    var was = state.country;
    state.country = form.elements.country.value;
    close();
    filter();
    if (map && state.country !== was) {     /* a new country: bring all its pins into view */
      var b = new maplibregl.LngLatBounds();
      kept.forEach(function (c) { b.extend([c.lon, c.lat]); });
      if (state.country && kept.length) map.fitBounds(b, { padding: 50, maxZoom: 7, duration: 500 });
      else map.fitBounds(WORLD, { duration: 500 });
    }
    drawPins();
    drawList();
    save();
  }
  root.hidden = false;
  count.textContent = "Loading the cases \u2026";
  fetch(root.dataset.cases).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
    cases = read(d);
    var view = load();
    startMap(view);
    apply();
    openFromAddress(view);
    form.addEventListener("change", changed);
    form.addEventListener("submit", function (e) { e.preventDefault(); changed(); });
    form.addEventListener("reset", function () { setTimeout(function () { changed(); if (map) map.fitBounds(WORLD, { duration: 500 }); }, 0); });
    more.addEventListener("click", function () { var a = addRows(); if (a) a.focus(); });
    root.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
    window.addEventListener("hashchange", function () {
      if (location.hash === writing || location.hash.indexOf("=") < 0) return;     /* our own, or a link inside the page */
      close(true);
      var v = load();
      if (map && v) map.jumpTo(v);
      apply();
      openFromAddress(v);
    });
  }).catch(function () {
    count.textContent = "The cases could not be loaded. Try again, or use Countries and Year by year.";
  });
})();
