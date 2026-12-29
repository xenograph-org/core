// Headless Chrome checks for the split-site trial, over the DevTools protocol (Node 22+, no packages).
//   node tools/split/browser_check.mjs <cases.json> <out.json>
// cases.json: {origin, chrome, nav: [{name, from, want, js}], search: [{name, url}]}
// For each nav case: open `from`, wait until the address is `want` (forwarding page or 404 lookup), with or without
// JavaScript. For each search case: cold cache, time to the first result and bytes fetched from */pagefind/*.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [casesPath, outPath] = process.argv.slice(2);
const cases = JSON.parse(readFileSync(casesPath, "utf8"));
const port = 9333;
const profile = mkdtempSync(join(process.env.TRIAL_TMP || tmpdir(), "chrome-"));
const chrome = spawn(cases.chrome, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  "--no-first-run", "--no-default-browser-check", "--disable-extensions", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function version() {
  for (let i = 0; i < 100; i++) {
    try { return await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); } catch { await sleep(100); }
  }
  throw new Error("chrome did not start");
}

class Cdp {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.wait = new Map(); this.handlers = []; }
  open() {
    return new Promise((res, rej) => {
      this.ws.onopen = res; this.ws.onerror = rej;
      this.ws.onmessage = (m) => {
        const d = JSON.parse(m.data);
        if (d.id && this.wait.has(d.id)) { const [ok, ko] = this.wait.get(d.id); this.wait.delete(d.id); d.error ? ko(new Error(d.error.message)) : ok(d.result); }
        else for (const h of this.handlers) h(d);
      };
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    this.ws.send(JSON.stringify({ id, method, params, sessionId }));
    return new Promise((ok, ko) => this.wait.set(id, [ok, ko]));
  }
}

async function newPage(cdp, { js = true } = {}) {
  const { browserContextId } = await cdp.send("Target.createBrowserContext");   // fresh cache and storage
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank", browserContextId });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  await cdp.send("Page.enable", {}, sessionId);
  await cdp.send("Network.enable", {}, sessionId);
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: false }, sessionId);
  if (!js) await cdp.send("Emulation.setScriptExecutionDisabled", { value: true }, sessionId);
  const ev = (expr) => cdp.send("Runtime.evaluate", { expression: expr, returnByValue: true }, sessionId).then((r) => r.result.value);
  const close = async () => { await cdp.send("Target.closeTarget", { targetId }); await cdp.send("Target.disposeBrowserContext", { browserContextId }); };
  return { sessionId, ev, close };
}

async function waitFor(fn, ms) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    try { const v = await fn(); if (v) return v; } catch { /* page navigating */ }
    await sleep(25);
  }
  return null;
}

async function main() {
  const v = await version();
  const cdp = new Cdp(v.webSocketDebuggerUrl);
  await cdp.open();
  const out = { nav: [], search: [] };
  for (const c of cases.nav) {
    const p = await newPage(cdp, { js: c.js !== false });
    const t0 = Date.now();
    await cdp.send("Page.navigate", { url: cases.origin + c.from }, p.sessionId);
    const want = cases.origin + c.want;
    // location.href needs no page script, so it works with JavaScript off too
    const got = await waitFor(async () => {
      const h = await cdp.send("Runtime.evaluate", { expression: "location.href + '|' + document.readyState + '|' + document.title", returnByValue: true }, p.sessionId);
      const [href, state, title] = String(h.result.value).split("|");
      return href.split("#")[0].split("?")[0] === want && state === "complete" ? { href, title } : null;
    }, c.timeout || 8000);
    const last = got ? null : await p.ev("location.href").catch(() => null);
    out.nav.push({ name: c.name, from: c.from, js: c.js !== false, ok: !!got && !/not found/i.test(got.title), ms: got ? Date.now() - t0 : null, landed: got ? got.href : last });
    await p.close();
  }
  for (const c of cases.search) {
    const p = await newPage(cdp);
    const bytes = {}; const reqs = {}; const urls = new Map();
    cdp.handlers.push((d) => {
      if (d.sessionId !== p.sessionId) return;
      if (d.method === "Network.responseReceived") urls.set(d.params.requestId, d.params.response.url);
      if (d.method === "Network.loadingFinished") {
        const u = urls.get(d.params.requestId) || "";
        const k = u.includes("/pagefind/") ? (u.match(/\/\/[^/]+\/([^/]*)\/?pagefind/) || [])[1] || "front" : u.includes("/api/v1/") ? "api" : null;
        if (k !== null) { bytes[k] = (bytes[k] || 0) + d.params.encodedDataLength; reqs[k] = (reqs[k] || 0) + 1; }
      }
    });
    const t0 = Date.now();
    await cdp.send("Page.navigate", { url: cases.origin + c.url }, p.sessionId);
    const first = await waitFor(() => p.ev("document.querySelectorAll('[data-search-results] li').length"), 30000);
    const firstMs = first ? Date.now() - t0 : null;
    await sleep(1500);
    const hrefs = await p.ev("[...document.querySelectorAll('[data-search-results] li a')].map(a => a.getAttribute('href'))");
    const status = await p.ev("(document.querySelector('[data-search-status]')||{}).textContent || ''");
    const byPart = {};
    for (const h of hrefs || []) { const k = (h || "").split("/")[1]; byPart[k] = (byPart[k] || 0) + 1; }
    out.search.push({ name: c.name, url: c.url, t0: t0 / 1000, t1: Date.now() / 1000, first_result_ms: firstMs, results_shown: (hrefs || []).length, by_part: byPart, status, bytes, requests: reqs });
    await p.close();
  }
  writeFileSync(outPath, JSON.stringify(out, null, 1));
}

main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  chrome.kill();
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* chrome may still hold files */ }
});
