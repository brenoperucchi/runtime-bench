// Runs docs/quick.js with a minimal DOM. argv: docsDir, JSON config:
//   {"search": "?ids=..", "files": {"results/x.result.json": {...}}, "index": [data.json rows], "steps": [...], "toggle": true}
// finder steps: ["open_finder"] | ["close_finder"] | ["reset_finder"] | ["finder", id, value] (sets a field and fires input and change) | ["tick_finder", id, bool]
// steps: ["metric", v] | ["shared", bool] | ["base", v] | ["search", text] | ["tick", id, bool] | ["load", [{name, text, size?}]] | ["drop", [{...}]]
// Prints text per section, hidden flags, the last history.replaceState URL, form values, the bars of the chart with their geometry, the list and the file statuses.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { pathToFileURL } from "node:url";

const [dir, cfgJson] = process.argv.slice(2);
const cfg = JSON.parse(cfgJson);
const validator = await import(pathToFileURL(dir + "/validator.js").href);
const schema = JSON.parse(readFileSync(dir + "/schema.json", "utf8"));
class El {
  constructor(tag) { this.tag = tag; this.children = []; this._text = ""; this.className = ""; this.hidden = false; this.value = ""; this.checked = false; this.listeners = {}; this.dataset = {}; this.attrs = {}; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") this.className = v; }
  get lastChild() { return this.children[this.children.length - 1]; }
  append(...c) { this.children.push(...c.map((x) => (typeof x === "string" ? Object.assign(new El("#text"), { _text: x }) : x))); }
  addEventListener(t, f) { this.listeners[t] = f; }
  removeAttribute(k) { delete this.attrs[k]; }
  click() { if (this.listeners.click) this.listeners.click({ preventDefault() {} }); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return [this._text, ...this.children.map((c) => c.textContent)].filter(Boolean).join(" "); }
  walk(f) { f(this); this.children.forEach((c) => c.walk(f)); }
}
const els = {};
const handlers = {};                                          // document events: theme.js fires themechange, the pages listen
const store = { ...(cfg.stored ? { "runtime-bench-theme": cfg.stored } : {}) };     // a fake localStorage, so a saved choice can be given and read back
let url = null, filePicked = 0;
const nav = new El("nav"), docEl = new El("html");
const document = {
  getElementById: (id) => (els[id] ||= new El(id)), createElement: (t) => new El(t), createElementNS: (_n, t) => new El(t), createTextNode: (t) => Object.assign(new El("#text"), { _text: t }),
  title: "", documentElement: docEl, addEventListener: (t, f) => { (handlers[t] ||= []).push(f); }, dispatchEvent: (e) => { (handlers[e.type] || []).forEach((f) => f(e)); return true; }, querySelector: (q) => (q === "nav" ? nav : null),
};
const json = (o) => ({ ok: true, json: async () => o });
const sandbox = {
  document, console, URLSearchParams, CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } },
  localStorage: { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } }, Promise, setTimeout,
  location: { search: cfg.search, pathname: "/index.html" },
  history: { replaceState: (_s, _t, u) => { url = u; } },
  BenchQuickValidator: () => Promise.resolve({ gate: validator.gate, schema }),     // the real public validator, without the browser's module import
  fetch: async (id) => (id === "data.json" ? (cfg.index ? json({ results: cfg.index }) : { ok: false, status: 404 }) : id in cfg.files ? json(cfg.files[id]) : { ok: false, status: 404 }),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const f of ["theme.js", "scoreboard.js", "engine.js", "quick-logic.js", "quick.js"]) vm.runInContext(readFileSync(dir + "/" + f, "utf8"), sandbox);
const wait = () => new Promise((r) => setTimeout(r, 60));
await wait();
const fakeFile = (f) => ({ name: f.name, size: f.size ?? f.text.length, text: async () => f.text });
const box = (id, list = "result-list") => { let found = null; document.getElementById(list).walk((n) => { if (n.tag === "input" && n.attrs["data-id"] === id) found = n; }); return found; };
for (const st of cfg.steps || []) {
  const [kind, a, b] = st;
  if (kind === "metric") { document.getElementById("in-metric").value = a; document.getElementById("in-metric").listeners.change(); }
  else if (kind === "base") { document.getElementById("in-base").value = a; document.getElementById("in-base").listeners.change(); }
  else if (kind === "shared") { const e = document.getElementById("in-shared"); e.checked = !!a; e.listeners.change(); }
  else if (kind === "search") { document.getElementById("in-search").value = a; document.getElementById("in-search").listeners.input(); }
  else if (kind === "open_finder") document.getElementById("open-finder").click();
  else if (kind === "close_finder") document.getElementById("finder-close").click();
  else if (kind === "reset_finder") document.getElementById("f-reset").click();
  else if (kind === "finder") { const e = document.getElementById(a); if (typeof b === "boolean") e.checked = b; else e.value = b; if (e.listeners.input) e.listeners.input(); if (e.listeners.change) e.listeners.change(); }
  else if (kind === "tick_finder") { const e = box(a, "finder-list"); if (!e) throw new Error("no finder checkbox for " + a); e.checked = !!b; e.listeners.change(); }
  else if (kind === "tick") { const e = box(a); if (!e) throw new Error("no checkbox for " + a); e.checked = !!b; e.listeners.change(); }
  else if (kind === "load") { document.getElementById("file").files = a.map(fakeFile); document.getElementById("file").listeners.change(); }
  else if (kind === "drop") document.getElementById("drop").listeners.drop({ preventDefault() {}, dataTransfer: { files: a.map(fakeFile) } });
  await wait(); await wait();
}
if (cfg.toggle) { nav.children.find((c) => c.className === "theme-toggle").listeners.click(); await wait(); }
const ids = ["status", "subtitle", "notes", "cards", "chart-panel", "legend", "chart", "table-panel", "details", "sel-count", "sel-note", "finder-count", "finder-list", "default-note", "local-note", "file-status", "chart-sub"];
const bars = [], titles = [], ticks = [], list = [];
document.getElementById("chart").walk((n) => {
  if (n.tag === "path" && /\bqbar\b/.test(n.className)) { bars.push({ value: Number(n.attrs["data-value"]), y: Number(n.attrs["data-y"]), h: Number(n.attrs["data-h"]), result: Number(n.attrs["data-result"]), group: n.attrs["data-group"] }); titles.push(n.children[0].textContent); }
  if (n.tag === "line" && n.attrs["data-tick"] !== undefined) ticks.push({ value: Number(n.attrs["data-tick"]), y: Number(n.attrs.y1) });
});
document.getElementById("result-list").walk((n) => { if (n.tag === "input") list.push({ id: n.attrs["data-id"], checked: n.checked }); });
const finderList = [];
document.getElementById("finder-list").walk((n) => { if (n.tag === "input") finderList.push({ id: n.attrs["data-id"], checked: n.checked }); });
let svgLabel = null, unit = null;
document.getElementById("chart").walk((n) => { if (n.tag === "svg") svgLabel = [n.attrs["aria-label"], n.attrs.role, n.attrs.viewBox]; if (n.tag === "text" && /axis-unit/.test(n.className)) unit = n._text; });
const usedTags = [];
for (const k of Object.keys(els)) els[k].walk((n) => usedTags.push(n.tag));
console.log(JSON.stringify({
  theme: docEl.dataset.theme, stored: store["runtime-bench-theme"] ?? null, toggleLabel: (nav.children.find((c) => c.className === "theme-toggle") || {})._text,
  text: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).textContent])),
  hidden: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).hidden])),
  url, finderList, finderOpen: "open" in document.getElementById("finder").attrs, bars, titles, ticks, unit, svgLabel, list,
  inputs: { metric: document.getElementById("in-metric").value, base: document.getElementById("in-base").value, shared: document.getElementById("in-shared").checked },
  options: document.getElementById("in-metric").children.map((o) => o.attrs.value ?? o.value),
  listText: document.getElementById("result-list").textContent,
}));
