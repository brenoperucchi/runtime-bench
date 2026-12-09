// Runs docs/result.js with a minimal DOM against one result file and prints the text the page drew: the cards and the sections (one line per table row, cells joined by " | ").
// A page that fails to draw must fail here: nothing is swallowed.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const [pagePath, resultPath] = process.argv.slice(2);
const doc = JSON.parse(readFileSync(resultPath, "utf8"));
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this._text = ""; this.className = ""; this.title = ""; this.attrs = {}; this.value = ""; }
  get textContent() { return this._text + this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this._text = String(v); this.kids = []; }
  get firstChild() { return this.kids[0]; }
  append(...n) { n.forEach((x) => this.kids.push(typeof x === "string" ? Object.assign(new Node("#text"), { _text: x }) : x)); }
  appendChild(n) { this.append(n); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener() {}
  lines() {
    if (this.tag === "tr") return [this.kids.map((c) => c.textContent).join(" | ")];
    if (this.tag === "h2" || this.tag === "h3" || (this.tag === "p" && this.className === "hint")) return [this.textContent];
    return this.kids.flatMap((k) => k.lines());
  }
}
const els = {};
const get = (id) => (els[id] ||= new Node("div"));
const document = {
  title: "", getElementById: get, querySelector: () => null,
  createElement: (t) => new Node(t), createElementNS: (_, t) => new Node(t), createTextNode: (t) => Object.assign(new Node("#text"), { _text: t }),
};
const sandbox = { document, console, location: { search: "?id=results/x.result.json" }, URLSearchParams, fetch: async (u) => ({ ok: true, json: async () => (u === "data.json" ? { results: [] } : doc) }), setTimeout, Promise };
vm.createContext(sandbox);
vm.runInContext(readFileSync(pagePath.replace(/[^\/]*$/, "engine.js"), "utf8"), sandbox);
vm.runInContext(readFileSync(pagePath, "utf8"), sandbox);
await new Promise((r) => setTimeout(r, 50));
console.log(JSON.stringify({ title: get("title").textContent, status: get("status").textContent, cards: get("cards").kids.map((c) => c.textContent + (c.title ? " [" + c.title + "]" : "")), sections: get("sections").lines() }));
