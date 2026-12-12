"use strict";
// Engine advisor logic: pure functions over the rows of data.json, no DOM, so the page and the tests run the same code.
// Every engine card is anchored to ONE result (the best one for the chosen priority, on one machine setup); numbers are never mixed across GPUs, quants or models.
// The URL is the whole state: ?model=&gpu=&vram=&os=&backend=&priority=&theme=light|dark
(function (root) {
  var PRIORITIES = [
    { key: "balanced", label: "Balanced", hint: "decode speed and prompt speed, equally weighted" },
    { key: "interactive", label: "Interactive (1 client)", hint: "short first-token time and decode speed" },
    { key: "batch", label: "Batched serving", hint: "total tok/s with several clients at once (only results that measured clients)" },
    { key: "longprefill", label: "Long prefill", hint: "prompt speed on the longest prompt" }
  ];
  var DEFAULT_PRIORITY = "balanced";
  // Which prompt size stands in for each number, first one a result has. The size used is always shown on the card.
  var DECODE_SIZES = ["long", "medium", "xlong", "short", "chat", "probe"];
  var PREFILL_SIZES = ["xlong", "long", "medium", "short"];
  var TTFT_SIZES = ["chat", "short", "probe", "medium"];
  var MAX_ENGINES = 24;

  var isNum = function (v) { return typeof v === "number" && isFinite(v); };

  function parseParams(search) {
    var q = new URLSearchParams(search || ""), p = q.get("priority"), t = q.get("theme"), v = Number(q.get("vram"));
    var clean = function (k) { return (q.get(k) || "").trim().slice(0, 80); };
    return {
      model: clean("model"), gpu: clean("gpu"), vram: isNum(v) && v > 0 ? v : 0, os: clean("os"), backend: clean("backend"),
      priority: PRIORITIES.some(function (x) { return x.key === p; }) ? p : DEFAULT_PRIORITY,
      theme: t === "light" || t === "dark" ? t : ""
    };
  }
  function buildSearch(s) {
    var q = new URLSearchParams();
    ["model", "gpu", "os", "backend"].forEach(function (k) { if (s[k]) q.set(k, s[k]); });
    if (s.vram) q.set("vram", String(s.vram));
    if (s.priority && s.priority !== DEFAULT_PRIORITY) q.set("priority", s.priority);
    if (s.theme === "light" || s.theme === "dark") q.set("theme", s.theme);
    var out = q.toString();
    return out ? "?" + out : "";
  }

  function osFamily(os) {
    if (!os) return "";
    if (/windows/i.test(os)) return "Windows";
    if (/mac|darwin/i.test(os)) return "macOS";
    return "Linux";
  }
  function backendName(b) {
    var s = String(b || "").toLowerCase();
    if (!s) return "";
    if (s === "cuda") return "CUDA";
    if (s === "hip" || s === "rocm") return "ROCm/HIP";
    if (s === "metal") return "Metal";
    if (s === "vulkan") return "Vulkan";
    if (s === "cpu") return "CPU";
    return s;
  }
  // The same model is written many ways across results ("Qwen3.8 Flash Next", "qwen3.8-flash-next", "huihui-swift-qwen3.8-flash-next"). Known families are matched on the letters and digits alone; any other name stays as written.
  var FAMILIES = [[/qwen38flashnext/, "Qwen3.8 Flash Next"], [/qwen435ba3b/, "Qwen4 35B A3B"], [/inkling2mini/, "Inkling 2 Mini"]];
  function modelFamily(name) {
    var key = String(name || "").toLowerCase().replace(/[^a-z0-9]/g, "");
    for (var i = 0; i < FAMILIES.length; i++) if (FAMILIES[i][0].test(key)) return FAMILIES[i][1];
    return name ? String(name) : "";
  }
  var uniq = function (xs) { var seen = {}; return xs.filter(function (x) { if (!x || seen[x]) return false; seen[x] = 1; return true; }); };
  var sortText = function (xs) { return xs.slice().sort(function (a, b) { return a.localeCompare(b); }); };

  // The values each filter offers, taken from the data itself.
  function options(rows) {
    var vram = uniq(rows.map(function (r) { return isNum(r.vram_gb) ? r.vram_gb : null; })).sort(function (a, b) { return a - b; });
    return {
      models: sortText(uniq(rows.map(function (r) { return modelFamily(r.model); }))),
      gpus: sortText(uniq(rows.map(function (r) { return r.gpu; }))),
      vram: vram,
      os: sortText(uniq(rows.map(function (r) { return osFamily(r.os); }))),
      backends: sortText(uniq(rows.map(function (r) { return backendName(r.backend); })))
    };
  }
  function matches(r, f) {
    if (f.model && modelFamily(r.model) !== f.model) return false;
    if (f.gpu && r.gpu !== f.gpu) return false;
    if (f.vram && !(isNum(r.vram_gb) && r.vram_gb <= f.vram)) return false;
    if (f.os && osFamily(r.os) !== f.os) return false;
    if (f.backend && backendName(r.backend) !== f.backend) return false;
    return true;
  }

  // One measured value of a row: {value, size} from the first listed size that has it, or null.
  function pick(row, field, sizes) {
    for (var i = 0; i < sizes.length; i++) {
      var s = (row.sizes || {})[sizes[i]], v = s && s[field];
      if (isNum(v)) return { value: v, size: sizes[i] };
    }
    return null;
  }
  // Total throughput with the most clients the result ran, or null.
  function clientsPick(row) {
    var best = null;
    (Array.isArray(row.clients) ? row.clients : []).forEach(function (c) {
      if (c && isNum(c.total_tps) && isNum(c.n) && (!best || c.n > best.n)) best = { value: c.total_tps, n: c.n };
    });
    return best;
  }
  // sz (optional) fixes the one size each number is read at, so every card of a ranking is read at the same prompt size.
  function metricsOf(row, sz) {
    sz = sz || {};
    return { decode: pick(row, "decode_tps", sz.decode || DECODE_SIZES), prefill: pick(row, "prompt_tps", sz.prefill || PREFILL_SIZES), ttft: pick(row, "ttft_ms", sz.ttft || TTFT_SIZES), clients: clientsPick(row) };
  }
  // The size for one number: the first in the preference list that the most engines have it at (ties go to the earlier size).
  function commonSize(rows, field, sizes) {
    var best = null, bn = 0;
    sizes.forEach(function (size) {
      var engines = {};
      rows.forEach(function (r) { var s = (r.sizes || {})[size]; if (s && isNum(s[field])) engines[r.engine_name || "Unknown"] = 1; });
      var n = Object.keys(engines).length;
      if (n > bn) { best = size; bn = n; }
    });
    return best ? [best] : sizes;
  }
  // The parts a priority is made of: [metric, higherIsBetter].
  var PARTS = {
    balanced: [["decode", true], ["prefill", true]],
    interactive: [["ttft", false], ["decode", true]],
    batch: [["clients", true]],
    longprefill: [["prefill", true]]
  };

  var profileKey = function (r) { return [r.engine_name || "Unknown", r.gpu || "", r.gpu_count || 1, r.quant || "", r.model || ""].join("|"); };

  // With no model chosen the advisor still never compares engines on different models: it uses the model that the most engines were measured on (ties: the most results).
  function defaultModel(rows, f) {
    var by = {};
    rows.filter(function (r) { return matches(r, { gpu: f.gpu, vram: f.vram, os: f.os, backend: f.backend }); }).forEach(function (r) {
      var m = modelFamily(r.model); if (!m) return;
      var g = by[m] || (by[m] = { engines: {}, runs: 0 }); g.engines[r.engine_name || "Unknown"] = 1; g.runs++;
    });
    var best = "", bi = null;
    Object.keys(by).sort().forEach(function (m) {
      var n = Object.keys(by[m].engines).length;
      if (!bi || n > bi.n || (n === bi.n && by[m].runs > bi.runs)) { best = m; bi = { n: n, runs: by[m].runs }; }
    });
    return best;
  }
  // The ranking. Each engine is scored on its best result among the filtered rows; a score is the mean, over the priority's parts, of how close the value is to the best value in the whole filtered set (1 = the best).
  function advise(rows, f) {
    var priority = PARTS[f.priority] ? f.priority : DEFAULT_PRIORITY, parts = PARTS[priority];
    var model = f.model || defaultModel(rows, f), auto = !f.model;
    var matching = rows.filter(function (r) { return matches(r, { model: model, gpu: f.gpu, vram: f.vram, os: f.os, backend: f.backend }); });
    var sz = { decode: commonSize(matching, "decode_tps", DECODE_SIZES), prefill: commonSize(matching, "prompt_tps", PREFILL_SIZES), ttft: commonSize(matching, "ttft_ms", TTFT_SIZES) };
    var pool = matching.map(function (r) { return { row: r, m: metricsOf(r, sz) }; });
    var eligible = pool.filter(function (x) { return parts.every(function (p) { return x.m[p[0]] !== null; }); });
    var ref = {};                                                  // the best value of each part in the eligible set
    parts.forEach(function (p) {
      var vals = eligible.map(function (x) { return x.m[p[0]].value; });
      ref[p[0]] = vals.length ? (p[1] ? Math.max.apply(null, vals) : Math.min.apply(null, vals)) : null;
    });
    eligible.forEach(function (x) {
      var sum = 0;
      parts.forEach(function (p) { var v = x.m[p[0]].value; sum += p[1] ? v / ref[p[0]] : ref[p[0]] / v; });
      x.score = sum / parts.length;
    });
    var byEngine = {}, order = [];
    pool.forEach(function (x) { var e = x.row.engine_name || "Unknown"; if (!byEngine[e]) { byEngine[e] = { engine: e, runs: 0, all: [] }; order.push(e); } byEngine[e].runs++; byEngine[e].all.push(x); });
    var cards = [], unmeasured = [];
    order.forEach(function (e) {
      var g = byEngine[e], ok = g.all.filter(function (x) { return x.score !== undefined; });
      if (!ok.length) { unmeasured.push({ engine: e, runs: g.runs }); return; }
      ok.sort(function (a, b) { return b.score - a.score || String(b.row.date).localeCompare(String(a.row.date)); });
      var best = ok[0], key = profileKey(best.row);
      cards.push({
        engine: e, label: best.row.engine_label || e, score: best.score, row: best.row, metrics: best.m,
        runs: g.runs, profileRuns: g.all.filter(function (x) { return profileKey(x.row) === key; }).length
      });
    });
    cards.sort(function (a, b) { return b.score - a.score || a.engine.localeCompare(b.engine); });
    cards = cards.slice(0, MAX_ENGINES).map(function (c, i) { c.rank = i + 1; return c; });
    return { priority: priority, model: model, sizes: { decode: sz.decode[0], prefill: sz.prefill[0], ttft: sz.ttft[0] }, autoModel: auto, cards: cards, unmeasured: unmeasured, matched: pool.length };
  }

  var api = { PRIORITIES: PRIORITIES, DEFAULT_PRIORITY: DEFAULT_PRIORITY, parseParams: parseParams, buildSearch: buildSearch, options: options, modelFamily: modelFamily, matches: matches, advise: advise, metricsOf: metricsOf, osFamily: osFamily, backendName: backendName };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.BenchAdvisor = api;
})(typeof window !== "undefined" ? window : this);
