// Runs docs/advisor.js with a minimal DOM. argv: docsDir, JSON {"search": "?gpu=..", "data": {...data.json}, "change": ["in-gpu", "RTX 5090"]}.
// Prints {"status", "unmeasured", "cards": [text of each card], "url", "selects": {id: [option values]}, "values": {id: value}}.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const [dir, cfgJson] = process.argv.slice(2);
const cfg = JSON.parse(cfgJson);
class El {
  constructor(tag) { this.tag = tag; this.children = []; this._text = ""; this.className = ""; this.hidden = false; this.value = ""; this.listeners = {}; this.attrs = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  append(...c) { this.children.push(...c); }
  addEventListener(t, f) { this.listeners[t] = f; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return [this._text, ...this.children.map((c) => c.textContent)].filter(Boolean).join(" "); }
}
const els = {};
let url = null;
const nav = new El("nav"), docEl = new El("html"); docEl.dataset = {};
const document = { getElementById: (id) => (els[id] ||= new El(id)), createElement: (t) => new El(t), title: "", documentElement: docEl, addEventListener() {}, dispatchEvent: () => true, querySelector: (q) => (q === "nav" ? nav : null) };
const sandbox = {
  document, console, URLSearchParams, CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } }, Promise, setTimeout,
  localStorage: { getItem: () => null, setItem() {} }, matchMedia: () => ({ matches: true }),
  location: { search: cfg.search, pathname: "/advisor.html" },
  history: { replaceState: (_s, _t, u) => { url = u; } },
  fetch: async () => ({ ok: true, json: async () => cfg.data }),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const f of ["theme.js", "advisor-logic.js", "advisor.js"]) vm.runInContext(readFileSync(dir + "/" + f, "utf8"), sandbox);
const wait = () => new Promise((r) => setTimeout(r, 50));
await wait();
if (cfg.change) {
  const [id, v] = cfg.change;
  const e = document.getElementById(id);
  e.value = v;
  e.listeners.change({ target: e });
  await wait();
}
const ids = ["in-model", "in-gpu", "in-vram", "in-os", "in-backend", "in-priority"];
console.log(JSON.stringify({
  status: document.getElementById("status").textContent, unmeasured: document.getElementById("unmeasured").textContent,
  cards: document.getElementById("cards").children.map((c) => c.textContent), url,
  selects: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).children.map((o) => o.value)])),
  values: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).value])),
}));
