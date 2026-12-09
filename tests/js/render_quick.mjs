// Runs docs/quick.js with a minimal DOM. argv: docsDir, JSON {"search": "?ids=..", "files": {"results/x.result.json": {...}}, "change": ["in-metric", "decode_tps"], "toggle": true}.
// Prints {"text": text per section, "hidden", "url": last history.replaceState URL, "inputs", "theme", "bars": rect.bar count, "svgLabel", "titles": bar tooltips, "options": metric options}.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const [dir, cfgJson] = process.argv.slice(2);
const cfg = JSON.parse(cfgJson);
class El {
  constructor(tag) { this.tag = tag; this.children = []; this._text = ""; this.className = ""; this.hidden = false; this.value = ""; this.checked = false; this.listeners = {}; this.dataset = {}; this.attrs = {}; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") this.className = v; }
  get lastChild() { return this.children[this.children.length - 1]; }
  append(...c) { this.children.push(...c.map((x) => (typeof x === "string" ? Object.assign(new El("#text"), { _text: x }) : x))); }
  addEventListener(t, f) { this.listeners[t] = f; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return [this._text, ...this.children.map((c) => c.textContent)].filter(Boolean).join(" "); }
  walk(f) { f(this); this.children.forEach((c) => c.walk(f)); }
}
const els = {};
let url = null;
const nav = new El("nav"), docEl = new El("html");
const document = {
  getElementById: (id) => (els[id] ||= new El(id)), createElement: (t) => new El(t), createElementNS: (_n, t) => new El(t), createTextNode: (t) => Object.assign(new El("#text"), { _text: t }),
  title: "", documentElement: docEl, querySelector: (q) => (q === "nav" ? nav : null),
};
const sandbox = {
  document, console, URLSearchParams, Promise, setTimeout,
  matchMedia: () => ({ matches: true }),                       // a dark system must not change the page
  location: { search: cfg.search, pathname: "/quick.html" },
  history: { replaceState: (_s, _t, u) => { url = u; } },
  fetch: async (id) => (id in cfg.files ? { ok: true, json: async () => cfg.files[id] } : { ok: false, status: 404 }),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const f of ["scoreboard.js", "quick-logic.js", "quick.js"]) vm.runInContext(readFileSync(dir + "/" + f, "utf8"), sandbox);
const wait = () => new Promise((r) => setTimeout(r, 50));
await wait();
for (const ch of cfg.changes || []) {
  const e = document.getElementById(ch[0]);
  if (ch[0] === "in-all") e.checked = !!ch[1]; else e.value = ch[1];
  e.listeners.change();
  await wait();
}
if (cfg.toggle) { nav.children.find((c) => c.className === "theme-toggle").listeners.click(); await wait(); }
const ids = ["status", "subtitle", "notes", "cards", "chart-panel", "legend", "chart", "table-panel", "details"];
const bars = [], titles = [];
document.getElementById("chart").walk((n) => { if (n.tag === "rect" && /\bbar\b/.test(n.className)) { bars.push(n); titles.push(n.children[0].textContent); } });
let svgLabel = null;
document.getElementById("chart").walk((n) => { if (n.tag === "svg") svgLabel = [n.attrs["aria-label"], n.attrs.role, n.attrs.viewBox]; });
const used = new Set();
const usedTags = [];
for (const k of Object.keys(els)) els[k].walk((n) => usedTags.push(n.tag));
console.log(JSON.stringify({
  theme: docEl.dataset.theme, toggleLabel: (nav.children.find((c) => c.className === "theme-toggle") || {})._text,
  text: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).textContent])),
  hidden: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).hidden])),
  url, bars: bars.length, titles, svgLabel,
  inputs: { ids: document.getElementById("in-ids").value, metric: document.getElementById("in-metric").value, base: document.getElementById("in-base").value, all: document.getElementById("in-all").checked },
  options: document.getElementById("in-metric").children.map((o) => o.attrs.value ?? o.value),
}));
