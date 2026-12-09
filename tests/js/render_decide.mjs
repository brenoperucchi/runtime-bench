// Runs docs/decide.js with a minimal DOM. argv: docsDir, JSON {"search": "?a=..", "files": {"results/x.result.json": {...}}, "change": ["in-floor", "95"], "dark": false, "toggle": true}. toggle clicks the theme button last.
// Prints {"text": all text the page wrote per section, "hidden": per section, "url": last history.replaceState URL, "inputs": {id: value}}.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const [dir, cfgJson] = process.argv.slice(2);
const cfg = JSON.parse(cfgJson);
class El {
  constructor(tag) { this.tag = tag; this.children = []; this._text = ""; this.className = ""; this.hidden = false; this.value = ""; this.listeners = {}; this.dataset = {}; this.attrs = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  get lastChild() { return this.children[this.children.length - 1]; }
  append(...c) { this.children.push(...c); }
  addEventListener(t, f) { this.listeners[t] = f; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return [this._text, ...this.children.map((c) => c.textContent)].filter(Boolean).join(" "); }
}
const els = {};
const handlers = {};                                          // document events: theme.js fires themechange, the pages listen
const store = { ...(cfg.stored ? { "runtime-bench-theme": cfg.stored } : {}) };     // a fake localStorage, so a saved choice can be given and read back
let url = null;
const nav = new El("nav"), docEl = new El("html");
const document = { getElementById: (id) => (els[id] ||= new El(id)), createElement: (t) => new El(t), title: "", documentElement: docEl, addEventListener: (t, f) => { (handlers[t] ||= []).push(f); }, dispatchEvent: (e) => { (handlers[e.type] || []).forEach((f) => f(e)); return true; }, querySelector: (q) => (q === "nav" ? nav : null) };
const sandbox = {
  document, console, URLSearchParams, CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } },
  localStorage: { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } }, Promise, setTimeout,
  matchMedia: () => ({ matches: !!cfg.dark }),                 // the system preference is ignored
  location: { search: cfg.search, pathname: "/decide.html" },
  history: { replaceState: (_s, _t, u) => { url = u; } },
  fetch: async (id) => (id in cfg.files ? { ok: true, json: async () => cfg.files[id] } : { ok: false, status: 404 }),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const f of ["theme.js", "scoreboard.js", "engine.js", "decide-logic.js", "decide.js"]) vm.runInContext(readFileSync(dir + "/" + f, "utf8"), sandbox);
const wait = () => new Promise((r) => setTimeout(r, 50));
await wait();
const ids = ["status", "subtitle", "warnings", "verdict", "identity", "speed", "needle", "quality"];
const inputs = Object.fromEntries(["in-a", "in-b", "in-floor", "in-x"].map((i) => [i, document.getElementById(i).value]));
if (cfg.change) {
  const [id, v] = cfg.change;
  const e = document.getElementById(id);
  e.value = v;
  e.listeners.change();
  await wait();
}
if (cfg.toggle) {
  nav.children.find((c) => c.className === "theme-toggle").listeners.click();
  await wait();
}
console.log(JSON.stringify({
  theme: docEl.dataset.theme, stored: store["runtime-bench-theme"] ?? null, toggleLabel: (nav.children.find((c) => c.className === "theme-toggle") || {})._text,
  text: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).textContent])),
  hidden: Object.fromEntries(ids.map((i) => [i, document.getElementById(i).hidden])),
  url, inputs,
}));
