"use strict";
// A/B decision logic: pure functions over two standard-v3 result documents, no DOM, so the page and the tests run the same code.
// a is the reference, b is the candidate. Quality is imported counts only: per instrument, right out of n (a case or a question) with a Wilson interval; there is no global rate.
(function (root) {
  var ID_RX = /^results\/[A-Za-z0-9._\/-]+\.result\.json$/;
  var SIZES = ["chat", "medium", "long"];
  var DEFAULT_FLOOR = 100, DEFAULT_X = 5, Z = 1.96;
  var SB = root.StrataScoreboard || (typeof require !== "undefined" ? require("./scoreboard.js") : null);
  var BAND = SB ? SB.BAND : { prompt: 5, decode: 10, latency: 10 };      // the dashboard's own noise bands

  var isNum = function (v) { return typeof v === "number" && isFinite(v); };
  var validId = function (id) { return typeof id === "string" && ID_RX.test(id) && id.indexOf("..") < 0; };

  // URL is the state: ?a=<id>&b=<id>&floor=100&x=5. A number that is not finite and positive (x: not negative) falls back to its default.
  function posNum(v, dflt, allowZero) {
    if (v === null || v === undefined || String(v).trim() === "") return dflt;
    var n = Number(v);
    return isFinite(n) && (allowZero ? n >= 0 : n > 0) ? n : dflt;
  }
  function parseParams(search) {
    var q = new URLSearchParams(search || ""), errors = [], a = q.get("a") || "", b = q.get("b") || "";
    if (a && !validId(a)) { errors.push("a is not a valid result id"); a = ""; }
    if (b && !validId(b)) { errors.push("b is not a valid result id"); b = ""; }
    return { a: a, b: b, floor: posNum(q.get("floor"), DEFAULT_FLOOR, false), x: posNum(q.get("x"), DEFAULT_X, true), errors: errors };
  }
  function buildSearch(s) {
    var q = new URLSearchParams();
    if (s.a) q.set("a", s.a);
    if (s.b) q.set("b", s.b);
    q.set("floor", String(s.floor)); q.set("x", String(s.x));
    return "?" + q.toString().replace(/%2F/g, "/");
  }

  // Wilson score interval for right out of n, as fractions. n = 0 has no interval.
  function wilson(right, n) {
    if (!isNum(right) || !isNum(n) || n <= 0) return null;
    var p = right / n, z2 = Z * Z, den = 1 + z2 / n, c = p + z2 / (2 * n), r = Z * Math.sqrt(p * (1 - p) / n + z2 / (4 * n * n));
    return { rate: p, lo: Math.max(0, (c - r) / den), hi: Math.min(1, (c + r) / den) };
  }

  var stat = function (d, size, field) { var s = ((d && d.sizes) || {})[size]; var f = s && s[field]; return f && isNum(f.median) ? f.median : null; };
  var speedSource = function (d) { return ((d && d.protocol) || {}).speed_source || null; };
  var skippedEntry = function (d, name) { return (((d && d.protocol) || {}).skipped || []).filter(function (s) { return s && s.block === name; })[0] || null; };

  // % change of b against a, to one decimal as shown, so +5.0% is on the band and not past it.
  function change(av, bv) { return isNum(av) && isNum(bv) && av !== 0 ? Math.round(1000 * (bv - av) / av) / 10 : null; }
  function speedVerdict(pct, better, band) {
    if (pct === null) return "n/a";
    if (Math.abs(pct) <= band) return "within noise";
    return (pct > 0) === (better === "high") ? "faster" : "slower";
  }
  function speedRows(a, b) {
    var out = [];
    SIZES.forEach(function (size) {
      [["prompt_tps", "Prompt tok/s", "high", BAND.prompt], ["decode_tps", "Decode tok/s", "high", BAND.decode], ["ttft_ms", "First token (ms)", "low", BAND.latency]].forEach(function (m) {
        var av = stat(a, size, m[0]), bv = stat(b, size, m[0]), pct = change(av, bv);
        out.push({ size: size, key: m[0], label: m[1], a: av, b: bv, pct: pct, band: m[3], better: m[2], verdict: speedVerdict(pct, m[2], m[3]) });
      });
    });
    return out;
  }
  function floorCheck(b, floor) {
    var v = stat(b, "long", "decode_tps");
    return { floor: floor, value: v, ok: v !== null && v >= floor, measured: v !== null };
  }

  function needleOf(d) {
    var n = d && d.needle, sk = skippedEntry(d, "needle");
    if (!n || sk) return { skipped: true, reason: sk ? sk.reason : null, pass: false };
    var med = function (f) { return n[f] && isNum(n[f].median) ? n[f].median : null; };
    return { skipped: false, found: n.found, codes: n.codes, seeds: n.seeds, target_tokens: n.target_tokens, prompt_tokens: med("prompt_tokens"), ttft_ms: med("ttft_ms"), wall_ms: med("wall_ms"),
      pass: isNum(n.found) && isNum(n.codes) && n.codes > 0 && n.found === n.codes };
  }

  function intervalRow(label, ra, rb, x) {
    var wa = wilson(ra.right, ra.n), wb = wilson(rb.right, rb.n), base = { label: label, a: wa, b: wb, an: ra.n, bn: rb.n, aright: ra.right, bright: rb.right, acases: ra.cases, bcases: rb.cases, aunit: ra.unit, bunit: rb.unit };
    if (!wa || !wb) return Object.assign(base, { verdict: "n/a", dropPoints: null, beyondX: false });
    var overlap = wa.lo <= wb.hi && wb.lo <= wa.hi, verdict = overlap ? "tie" : (wb.lo > wa.hi ? "better" : "worse");
    var drop = Math.round(1000 * (wa.rate - wb.rate)) / 10;                 // percentage points b is below a (negative: above)
    return Object.assign(base, { verdict: verdict, dropPoints: drop, beyondX: verdict === "worse" && drop > x });
  }
  function qualityOf(a, b, x) {
    var qa = a && a.quality, qb = b && b.quality;
    var sa = !qa || !!skippedEntry(a, "quality"), sb = !qb || !!skippedEntry(b, "quality");
    if (sa || sb) return { aSkipped: sa, bSkipped: sb, rows: [], aFailed: [], bFailed: [] };
    // One row per instrument, each with the Wilson interval on that instrument's own n (n counts a case or a question, so the top-level n is never a rate base).
    var rows = [], ma = [], mb = [];
    Object.keys(qa.instruments || {}).sort().forEach(function (k) {
      if (qb.instruments && qb.instruments[k]) {
        rows.push(intervalRow(k, qa.instruments[k], qb.instruments[k], x));
        if (qa.instruments[k].n > 0 && qb.instruments[k].n > 0) { ma.push(qa.instruments[k].right / qa.instruments[k].n); mb.push(qb.instruments[k].right / qb.instruments[k].n); }
      }
    });
    var avg = function (l) { return l.length ? l.reduce(function (s, v) { return s + v; }, 0) / l.length : null; };
    // The unweighted mean of the instrument rates: shown only, no interval, never part of a verdict or of the pass rule.
    return { aSkipped: false, bSkipped: false, rows: rows, mean: { a: avg(ma), b: avg(mb) }, aFailed: (qa.failed || []).slice(), bFailed: (qb.failed || []).slice() };
  }

  function identity(d) {
    var m = d.model || {}, e = d.engine || {}, mc = d.machine || {};
    return { model: m.family || null, quant: m.quant || null, engine: e.version || null, config_id: (d.config || {}).config_id || null,
      machine: mc.machine_id || null, gpus: (mc.gpus || []).map(function (g) { return g.name; }).join(", ") || null, speed_source: speedSource(d) || "engine" };
  }
  function warnings(a, b) {
    var w = [], ia = identity(a), ib = identity(b);
    if (ia.speed_source !== ib.speed_source) w.push("The two results use different speed sources (a: " + ia.speed_source + ", b: " + ib.speed_source + "): the speeds are not comparable.");
    if (ia.speed_source === "stream" || ib.speed_source === "stream") w.push("Speeds derived from the stream are not comparable with engine timings.");
    if (ia.model !== ib.model) w.push("The model differs between the two results.");
    if (ia.machine !== ib.machine) w.push("The machine differs between the two results.");
    return w;
  }

  // The final verdict for b: floor ok AND needle passes AND no quality row is worse. A tie is a tie, never a win.
  function decide(a, b, opts) {
    var floor = opts && isNum(opts.floor) ? opts.floor : DEFAULT_FLOOR, x = opts && isNum(opts.x) ? opts.x : DEFAULT_X;
    var fl = floorCheck(b, floor), nd = { a: needleOf(a), b: needleOf(b) }, q = qualityOf(a, b, x), fails = [], notes = [];
    if (!fl.ok) fails.push(fl.measured ? "Decode on the long size is " + fl.value + " tok/s, under the floor of " + floor + " tok/s." : "Decode on the long size was not measured, so the floor of " + floor + " tok/s cannot be checked.");
    if (nd.b.skipped) fails.push("The needle block was skipped on b, so it did not pass.");
    else if (!nd.b.pass) fails.push("Needle found " + nd.b.found + " of " + nd.b.codes + " codes on b: all codes are required.");
    q.rows.forEach(function (r) {
      if (r.verdict === "worse") fails.push("Quality is worse on " + r.label + " (" + r.bright + "/" + r.bn + " against " + r.aright + "/" + r.an + ", intervals do not overlap" + (r.beyondX ? ", drop beyond " + x + " points" : "") + ").");
      if (r.verdict === "tie") notes.push("Quality on " + r.label + " is a tie, not a win.");
    });
    if (q.aSkipped || q.bSkipped) notes.push("Quality not measured" + (q.aSkipped && q.bSkipped ? " on either side" : q.aSkipped ? " on a" : " on b") + ": no quality verdict.");
    return { pass: fails.length === 0, fails: fails, notes: notes, floor: fl, needle: nd, quality: q, speed: speedRows(a, b), warnings: warnings(a, b), identity: { a: identity(a), b: identity(b) } };
  }

  var api = { ID_RX: ID_RX, SIZES: SIZES, DEFAULT_FLOOR: DEFAULT_FLOOR, DEFAULT_X: DEFAULT_X, BAND: BAND, validId: validId, parseParams: parseParams, buildSearch: buildSearch,
    wilson: wilson, change: change, speedRows: speedRows, floorCheck: floorCheck, needleOf: needleOf, qualityOf: qualityOf, warnings: warnings, identity: identity, decide: decide };
  root.StrataDecide = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : this);
