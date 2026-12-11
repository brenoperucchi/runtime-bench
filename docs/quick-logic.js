"use strict";
// Quick view logic: pure functions over one to three result documents (standard-v1, v2, v3), no DOM, so the page and the tests run the same code.
// The URL is the whole state: ?ids=a,b,c&metric=decode_tps&base=<id>&all=1&by=<contributor>&theme=light|dark
(function (root) {
  var ID_RX = /^results\/[A-Za-z0-9._\/-]+\.result\.json$/;
  var MAX = 3, DEFAULT_METRIC = "prompt_tps";
  var SIZES = ["probe", "chat", "short", "medium", "long", "xlong", "gprobe150", "gprobe300", "gprobe450"];
  var CLIENT_COUNTS = [2, 4, 8];
  var SB = root.BenchScoreboard || (typeof require !== "undefined" ? require("./scoreboard.js") : null);
  var BAND = SB ? SB.BAND : { prompt: 5, decode: 10, latency: 10, load: 10 };       // the dashboard's own noise bands
  var HIT_POINTS = 2;
  var EN = root.BenchEngine || (typeof require !== "undefined" ? require("./engine.js") : null);

  var isNum = function (v) { return typeof v === "number" && isFinite(v); };
  var validId = function (id) { return typeof id === "string" && ID_RX.test(id) && id.indexOf("..") < 0; };

  // key, label, unit, kind (size | clients | agent), better ("high" | "low" | null), band (percent; points when abs), digits, speed (depends on how speed was measured)
  var METRICS = [
    { key: "prompt_tps", label: "Prompt speed", unit: "tok/s", kind: "size", better: "high", band: BAND.prompt, digits: 0, speed: true },
    { key: "decode_tps", label: "Decode speed", unit: "tok/s", kind: "size", better: "high", band: BAND.decode, digits: 1, speed: true },
    { key: "prompt_ms", label: "Prompt time", unit: "ms", kind: "size", better: "low", band: BAND.prompt, digits: 0, speed: true },
    { key: "ttft_ms", label: "First token", unit: "ms", kind: "size", better: "low", band: BAND.latency, digits: 0, speed: true },
    { key: "wall_ms", label: "Wall time", unit: "ms", kind: "size", better: "low", band: BAND.latency, digits: 0, speed: false },
    { key: "total_tps", label: "Total throughput", unit: "tok/s", kind: "clients", better: "high", band: BAND.load, digits: 1, speed: false },
    { key: "ttft_p50_ms", label: "First token p50", unit: "ms", kind: "clients", better: "low", band: BAND.load, digits: 0, speed: false },
    { key: "ttft_p95_ms", label: "First token p95", unit: "ms", kind: "clients", better: "low", band: BAND.load, digits: 0, speed: false },
    { key: "latency_p50_ms", label: "Latency p50", unit: "ms", kind: "clients", better: "low", band: BAND.load, digits: 0, speed: false },
    { key: "latency_p95_ms", label: "Latency p95", unit: "ms", kind: "clients", better: "low", band: BAND.load, digits: 0, speed: false },
    { key: "errors", label: "Errors", unit: "requests", kind: "clients", better: "low", band: 0, digits: 0, speed: false },
    { key: "requests", label: "Requests", unit: "requests", kind: "clients", better: null, band: 0, digits: 0, speed: false },
    { key: "hit_pct", label: "Agent cache hit", unit: "%", kind: "agent", better: "high", band: HIT_POINTS, abs: true, digits: 1, speed: false },
    { key: "reread_tokens", label: "Agent tokens read again", unit: "tokens", kind: "agent", better: "low", band: BAND.load, digits: 0, speed: false }
  ];
  var metricDef = function (key) { return METRICS.filter(function (m) { return m.key === key; })[0] || null; };

  // Parse the address. An id that is not valid is kept as typed (the address bar shows what was written) and listed in errors; nothing loads while errors is not empty.
  function parseParams(search) {
    var q = new URLSearchParams(search || ""), errors = [], seen = {};
    var ids = (q.get("ids") || "").split(",").map(function (s) { return s.trim(); }).filter(function (s) { if (!s || seen[s]) return false; seen[s] = 1; return true; });
    ids.forEach(function (id) { if (!validId(id)) errors.push("\"" + id + "\" is not a valid result id"); });
    if (ids.length > MAX) errors.push("At most " + MAX + " results can be shown at once");
    var theme = q.get("theme");
    return { ids: ids, metric: q.get("metric") || "", base: q.get("base") || "", all: q.get("all") === "1", by: (q.get("by") || "").trim().slice(0, 60), theme: theme === "light" || theme === "dark" ? theme : "", errors: errors };
  }
  function buildSearch(s) {
    var q = new URLSearchParams();
    if (s.ids && s.ids.length) q.set("ids", s.ids.join(","));
    if (s.metric) q.set("metric", s.metric);
    if (s.base && s.ids && s.ids.length > 1 && validId(s.base)) q.set("base", s.base);       // a local file is never part of the link
    if (s.all) q.set("all", "1");
    if (s.by) q.set("by", s.by);
    if (s.theme === "light" || s.theme === "dark") q.set("theme", s.theme);
    var out = q.toString().replace(/%2F/g, "/").replace(/%2C/g, ",");
    return out ? "?" + out : "";
  }

  var speedSource = function (d) { return (d && d.speed_source) || ((d && d.protocol) || {}).speed_source || "engine"; };
  var protocolId = function (d) { return ((d && d.protocol) || {}).id || "unknown"; };
  var mixedSources = function (docs) { return docs.some(function (d) { return speedSource(d) !== speedSource(docs[0]); }); };
  var mixedProtocols = function (docs) { return docs.some(function (d) { return protocolId(d) !== protocolId(docs[0]); }); };

  // One value of a result: {median, min, max} (min and max are null when the file has none) or null.
  function triple(o) { return o && isNum(o.median) ? { median: o.median, min: isNum(o.min) ? o.min : null, max: isNum(o.max) ? o.max : null } : null; }
  function clientsRow(d, n) { return ((d && d.clients) || []).filter(function (c) { return c && c.n === n; })[0] || null; }
  function groupKeyCount(g) { return Number(String(g).replace("clients-", "")); }
  function valueOf(d, def, group) {
    if (!d || !def) return null;
    if (def.kind === "size") return triple((((d.sizes || {})[group]) || {})[def.key]);
    if (def.kind === "clients") { var r = clientsRow(d, groupKeyCount(group)); return r && isNum(r[def.key]) ? { median: r[def.key], min: null, max: null } : null; }
    return group === "agent" ? triple((d.agent || {})[def.key]) : null;
  }
  // The groups on the x axis for one measurement: sizes, client counts, or the single agent block; only those where some result has a value.
  function groupsOf(docs, def) {
    var all = def.kind === "size" ? SIZES : def.kind === "clients" ? CLIENT_COUNTS.map(function (n) { return "clients-" + n; }) : ["agent"];
    return all.filter(function (g) { return docs.some(function (d) { return valueOf(d, def, g) !== null; }); });
  }
  function groupLabel(g) { return g === "agent" ? "agent" : g; }

  // Measurements to offer: those every selected result has, or all of them with all=1.
  function availableMetrics(docs, all) {
    return METRICS.filter(function (m) {
      var has = function (d) { return groupsOf([d], m).length > 0; };
      return all ? docs.some(has) : docs.length > 0 && docs.every(has);
    });
  }
  function resolveMetric(requested, available) {
    var keys = available.map(function (m) { return m.key; });
    if (keys.indexOf(requested) >= 0) return requested;
    return keys.indexOf(DEFAULT_METRIC) >= 0 ? DEFAULT_METRIC : (keys[0] || "");
  }
  var resolveBase = function (requested, ids) { return ids.indexOf(requested) >= 0 ? requested : (ids[0] || ""); };

  // % change to one decimal as shown (points for a percentage measure), so +5.0% is on the band and not past it.
  function change(def, base, v) {
    if (!isNum(base) || !isNum(v)) return null;
    if (def.abs) return Math.round(10 * (v - base)) / 10;
    return base !== 0 ? Math.round(1000 * (v - base) / base) / 10 : null;
  }
  // Delta of v against the baseline value. kind: baseline | not-comparable | n/a | noise | better | worse | changed. A change inside the noise band is noise, never a win.
  function delta(def, base, v, opts) {
    var o = opts || {};
    if (o.isBase) return { kind: "baseline", pct: null };
    if (def.speed && o.mixedSource) return { kind: "not-comparable", pct: null };
    var pct = change(def, base, v);
    if (pct === null) return { kind: "n/a", pct: null };
    if (Math.abs(pct) <= def.band) return { kind: "noise", pct: pct };
    if (def.better === null) return { kind: "changed", pct: pct };
    return { kind: (pct > 0) === (def.better === "high") ? "better" : "worse", pct: pct };
  }

  // A size measurement spans prompts of very different scale (a chat prompt is a few hundred tokens, a long one tens of thousands), so one axis flattens the short ones.
  // The chart is therefore drawn in two parts, each with its own scale: chat (and the probes) apart from medium, long and xlong. One part when only one side has data.
  var SHORT_SIZES = ["probe", "chat", "short"];
  function chartParts(m) {
    var parts = [{ title: "", idx: m.groups.map(function (g, i) { return i; }) }];
    if (m.def.kind === "size") {
      var small = [], large = [];
      m.groups.forEach(function (g, i) { (SHORT_SIZES.indexOf(g) >= 0 ? small : large).push(i); });
      if (small.length && large.length) parts = [{ title: "Short prompts", idx: small }, { title: "Medium and long prompts", idx: large }];
    }
    parts.forEach(function (p) {
      p.max = 0;
      m.rows.forEach(function (r) { p.idx.forEach(function (i) { var v = r.cells[i].value; if (v) p.max = Math.max(p.max, v.median, v.max === null ? 0 : v.max); }); });
    });
    return parts;
  }
  // Everything the chart and the table show: groups, one row per result, one cell per group.
  function model(docs, ids, def, baseId) {
    var groups = groupsOf(docs, def), bi = Math.max(0, ids.indexOf(baseId)), mixed = mixedSources(docs), max = 0;
    var rows = docs.map(function (d, i) {
      var cells = groups.map(function (g) {
        var v = valueOf(d, def, g), b = valueOf(docs[bi], def, g);
        if (v) { max = Math.max(max, v.median, v.max === null ? 0 : v.max); }
        return { group: g, value: v, delta: v ? delta(def, b ? b.median : null, v.median, { isBase: i === bi, mixedSource: mixed }) : null };
      });
      return { index: i, id: ids[i], isBase: i === bi, cells: cells };
    });
    return { def: def, groups: groups, rows: rows, max: max, mixedSource: mixed && def.speed, base: bi };
  }

  // Round the top of the y axis to a readable step; ticks start at zero.
  function niceTicks(max, count) {
    var n = count || 5;
    if (!isNum(max) || max <= 0) return { top: 1, ticks: [0, 1] };
    var raw = max / n, mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10)), f = raw / mag;
    var step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag, ticks = [], top = Math.ceil(max / step - 1e-9) * step;
    for (var v = 0; v <= top + step / 1000; v += step) ticks.push(Math.round(v / step) * step);
    return { top: top, ticks: ticks };
  }

  // ---- the result list, the selection and local files ----
  var LOCAL_PREFIX = "local:", MAX_LOCAL_BYTES = 1000000;
  var isLocalId = function (id) { return typeof id === "string" && id.indexOf(LOCAL_PREFIX) === 0; };
  var publishedIds = function (sel) { return (sel || []).filter(function (id) { return !isLocalId(id); }); };
  var LOCAL_NOTE = "Local files are not part of the link: opening the link elsewhere shows only the published results.";

  // The list entry of a published row of data.json, or of a loaded document (local files and ids the index does not list).
  function entryOfRow(r) {
    return { id: r.id, label: r.label || r.id, protocol: r.protocol ? r.protocol + (r.suite ? " · " + r.suite : "") : "unknown", date: String(r.date || "").slice(0, 10), machine: r.machine_id || r.gpu_full || "", local: false,
      by: r.by ? String(r.by) : "", status: r.status ? String(r.status) : "", gpu: r.gpu ? String(r.gpu) : "", model: r.model ? String(r.model) : "", quant: r.quant ? String(r.quant) : "", engine: r.engine_label ? String(r.engine_label) : (r.engine ? String(r.engine) : "") };
  }
  function entryOfDoc(id, d, fallback, local) {
    var p = (d && d.protocol) || {}, gpus = ((d && d.machine) || {}).gpus || [], m = (d && d.model) || {};
    return { id: id, label: (d && d.label) ? String(d.label) : fallback, protocol: (p.id || "unknown") + (p.suite ? " · " + p.suite : ""),
      date: String(((d && d.submission) || {}).date || "").slice(0, 10), machine: (d && d.machine && d.machine.id) || (gpus[0] && gpus[0].name ? String(gpus[0].name) : ""), local: !!local,
      by: "", status: "", gpu: gpus[0] && gpus[0].name ? String(gpus[0].name) : "", model: m.family ? String(m.family) : "", quant: m.quant ? String(m.quant) : "", engine: EN ? EN.ofDoc(d) : "" };
  }
  // "Yours": a file you loaded in this browser, or a result submitted under the contributor name you gave (compared without case).
  function isMine(e, me) {
    if (e.local) return true;
    var m = String(me || "").trim().toLowerCase();
    return !!m && !!e.by && e.by.toLowerCase() === m;
  }
  // Newest first. Yours come before the rest, local files first of all; the order inside each group is by date, then by name.
  function sortEntries(entries, me) {
    var rank = function (e) { return e.local ? 0 : isMine(e, me) ? 1 : 2; };
    return entries.map(function (e, i) { return { e: e, i: i }; }).sort(function (a, b) {
      var ra = rank(a.e), rb = rank(b.e);
      if (ra !== rb) return ra - rb;
      if (a.e.date !== b.e.date) return a.e.date < b.e.date ? 1 : -1;
      if (a.e.label !== b.e.label) return a.e.label < b.e.label ? -1 : 1;
      return a.i - b.i;
    }).map(function (x) { return x.e; });
  }
  // What the page opens with when the address names no result: up to 3 of the newest, never a failed run.
  // With a contributor name: that person's own, however few (no padding with other people's). Without: the newest 3 of the most complete protocol that has at least 3, else nothing.
  var PREFER = ["standard-v3", "standard-v2 · full", "standard-v2", "standard-v1"];
  function defaultSelection(entries, me) {
    var ok = entries.filter(function (e) { return !e.local && e.status !== "failed"; }), pick = function (l) { return sortEntries(l, "").slice(0, MAX); };
    var note = function (txt, l) { return { ids: pick(l).map(function (e) { return e.id; }), note: txt }; };
    if (String(me || "").trim()) {
      var mine = ok.filter(function (e) { return isMine(e, me); });
      return mine.length ? note("Showing your " + Math.min(MAX, mine.length) + " newest (" + me + "). Untick to choose others.", mine) : { ids: [], note: "" };
    }
    for (var i = 0; i < PREFER.length; i++) {
      var group = ok.filter(function (e) { return e.protocol === PREFER[i] || e.protocol.indexOf(PREFER[i] + " · ") === 0; });
      if (group.length >= MAX) return note("Showing the " + MAX + " newest " + PREFER[i] + " results. Untick to choose others.", group);
    }
    return { ids: [], note: "" };
  }
  // The values of one field with how many results have each, most common first, for the filter menus.
  function facet(entries, key) {
    var n = {};
    entries.forEach(function (e) { if (e[key]) n[e[key]] = (n[e[key]] || 0) + 1; });
    return Object.keys(n).map(function (v) { return { value: v, count: n[v] }; }).sort(function (a, b) { return b.count - a.count || (a.value < b.value ? -1 : 1); });
  }
  // Every word of the query must appear in the label, protocol, date, machine, contributor, model, quantisation, engine or id. filters (all optional):
  // by, gpu, model, quant, protocol, engine are exact (protocol matches the id before " · "), from and to are dates (YYYY-MM-DD, both included), mine keeps yours (needs me).
  function filterEntries(entries, query, filters, me) {
    var words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean), f = filters || {};
    return entries.filter(function (e) {
      var hay = [e.label, e.protocol, e.date, e.machine, e.by, e.model, e.quant, e.engine, e.local ? "this browser only" : e.id].join(" ").toLowerCase();
      if (!words.every(function (w) { return hay.indexOf(w) >= 0; })) return false;
      if (f.by && String(e.by).toLowerCase() !== String(f.by).toLowerCase()) return false;
      if (f.gpu && e.gpu !== f.gpu) return false;
      if (f.model && e.model !== f.model) return false;
      if (f.quant && e.quant !== f.quant) return false;
      if (f.engine && e.engine !== f.engine) return false;
      if (f.protocol && e.protocol.split(" · ")[0] !== f.protocol) return false;
      if (f.from && (!e.date || e.date < f.from)) return false;
      if (f.to && (!e.date || e.date > f.to)) return false;
      if (f.mine && !isMine(e, me)) return false;
      return true;
    });
  }
  // Tick or untick one entry. Order is kept: the first selected is the default baseline. A fourth is refused, never silently replacing another.
  function toggleSelection(sel, id, on) {
    var i = sel.indexOf(id);
    if (!on) return i < 0 ? { sel: sel.slice(), refused: false } : { sel: sel.slice(0, i).concat(sel.slice(i + 1)), refused: false };
    if (i >= 0) return { sel: sel.slice(), refused: false };
    if (sel.length >= MAX) return { sel: sel.slice(), refused: true };
    return { sel: sel.concat([id]), refused: false };
  }
  // Check the text of one local file. gateFn(doc, schema) returns a list of problems (the public validator, docs/validator.js). knownTexts are the files already loaded.
  function inspectLocal(name, text, gateFn, schema, knownTexts) {
    var bad = function (reason) { return { ok: false, name: name, status: "failed", problem: reason, doc: null }; };
    if (!/\.json$/i.test(String(name))) return bad("the name does not end in .json");
    if (typeof text !== "string" || text.length > MAX_LOCAL_BYTES) return bad("the file is larger than 1 MB");
    if ((knownTexts || []).indexOf(text) >= 0) return bad("this file is already loaded");
    var doc;
    try { doc = JSON.parse(text); } catch (e) { return bad("this is not valid JSON"); }
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) return bad("the file is not a result object");
    var probs = gateFn(doc, schema);
    if (probs.length) return bad(probs[0]);
    var st = (doc.validity || {}).status;
    return { ok: true, name: name, status: st === "warnings" ? "warnings" : st === "failed" ? "failed run" : "ok", problem: "", doc: doc };
  }

  // Chart scale: the axis starts at zero and ends at the top tick; a bar is as tall as its share of that top.
  function chartScale(max, plotH, count) {
    var ax = niceTicks(max, count || 5);
    return { top: ax.top, ticks: ax.ticks, height: function (v) { return ax.top > 0 && isNum(v) ? Math.max(0, v) / ax.top * plotH : 0; } };
  }

  // Deterministic number text (same on every machine): thousands separated by a comma.
  function fmt(v, digits) {
    if (!isNum(v)) return "–";
    var s = v.toFixed(digits === undefined ? 1 : digits), p = s.split(".");
    p[0] = p[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return p.join(".");
  }
  function fmtDelta(def, dl) {
    if (!dl) return "";
    if (dl.kind === "baseline") return "baseline";
    if (dl.kind === "not-comparable") return "";
    if (dl.kind === "n/a") return "n/a";
    var s = (dl.pct > 0 ? "+" : "") + dl.pct.toFixed(1) + (def.abs ? " points" : "%");
    return dl.kind === "noise" ? s + " (noise)" : s;
  }
  function fmtValue(def, v) {
    if (!v) return "–";
    return fmt(v.median, def.digits) + (v.min !== null && v.max !== null ? " (" + fmt(v.min, def.digits) + " to " + fmt(v.max, def.digits) + ")" : "");
  }

  // Notes the page must show: different speed sources, different protocols.
  function notes(docs) {
    var out = [];
    if (mixedSources(docs)) out.push("These results measured speed differently (" + docs.map(speedSource).filter(function (s, i, a) { return a.indexOf(s) === i; }).join(" and ") + "): speeds are shown as values only, with no relative change, because they are not comparable.");
    if (mixedProtocols(docs)) out.push("These results come from different protocols (" + docs.map(protocolId).filter(function (s, i, a) { return a.indexOf(s) === i; }).join(", ") + "): prompts and settings can differ, so a difference may not come from the setup alone.");
    return out;
  }
  // Why a result should not be trusted at face value.
  function problems(d) {
    var out = [], st = (d.validity || {}).status, sk = (d.protocol || {}).skipped || [];
    if (st !== undefined && st !== "ok" && st !== "warnings") out.push("Validity status is " + st + ".");
    if (!d.sizes || !Object.keys(d.sizes).length) out.push("The file has no size measurements.");
    if (sk.length) out.push("Incomplete: skipped " + sk.map(function (s) { return s && s.block; }).filter(Boolean).join(", ") + ".");
    return out;
  }

  var api = { ID_RX: ID_RX, MAX: MAX, DEFAULT_METRIC: DEFAULT_METRIC, SIZES: SIZES, METRICS: METRICS, BAND: BAND, validId: validId, metricDef: metricDef, parseParams: parseParams, buildSearch: buildSearch,
    speedSource: speedSource, protocolId: protocolId, mixedSources: mixedSources, mixedProtocols: mixedProtocols, valueOf: valueOf, groupsOf: groupsOf, groupLabel: groupLabel, chartParts: chartParts,
    availableMetrics: availableMetrics, resolveMetric: resolveMetric, resolveBase: resolveBase, change: change, delta: delta, model: model, niceTicks: niceTicks,
    LOCAL_PREFIX: LOCAL_PREFIX, LOCAL_NOTE: LOCAL_NOTE, isLocalId: isLocalId, publishedIds: publishedIds, entryOfRow: entryOfRow, entryOfDoc: entryOfDoc, isMine: isMine, defaultSelection: defaultSelection, sortEntries: sortEntries, facet: facet, filterEntries: filterEntries,
    toggleSelection: toggleSelection, inspectLocal: inspectLocal, chartScale: chartScale, fmt: fmt, fmtDelta: fmtDelta, fmtValue: fmtValue, notes: notes, problems: problems };
  root.BenchQuick = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : this);
