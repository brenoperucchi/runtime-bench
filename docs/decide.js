"use strict";
// A/B decision page: draws what decide-logic.js computes. The URL is the whole state (?a=&b=&floor=&x=&theme=); everything from the files goes through textContent.
(function () {
  var D = window.BenchDecide;
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, text, cls) { var e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = String(text); if (cls) e.className = cls; return e; }
  var isNum = function (v) { return typeof v === "number" && isFinite(v); };
  var num = function (v, d) { return isNum(v) ? v.toLocaleString(undefined, { maximumFractionDigits: d === undefined ? 1 : d }) : "–"; };
  var pct = function (f) { return isNum(f) ? (100 * f).toFixed(1) + "%" : "–"; };
  var txt = function (v) { return v === null || v === undefined || v === "" ? "–" : String(v); };

  var state = D.parseParams(location.search), docs = { a: null, b: null }, token = 0;

  // The theme is part of the URL (theme=light|dark); without it the page follows the system. The shared theme.js is not loaded here, so the same URL always draws the same way.
  function systemTheme() { try { return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; } catch (e) { return "light"; } }
  var effectiveTheme = function () { return state.theme || systemTheme(); };
  function applyTheme() { if (document.documentElement) document.documentElement.dataset.theme = effectiveTheme(); }
  function themeButton() {
    var nav = document.querySelector && document.querySelector("nav");
    if (!nav) return;
    var b = el("button", null, "theme-toggle"); b.type = "button";
    function paint() { var dark = effectiveTheme() === "dark"; b.textContent = dark ? "Light mode" : "Dark mode"; b.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode"); }
    b.addEventListener("click", function () { state.theme = effectiveTheme() === "dark" ? "light" : "dark"; writeUrl(); applyTheme(); paint(); });
    paint(); nav.append(b);
  }

  function writeUrl() {
    try { history.replaceState(null, "", location.pathname + D.buildSearch(state)); } catch (e) { /* file:// */ }
  }
  function panel(id, title) { var p = $(id); p.textContent = ""; p.hidden = false; p.append(el("h2", title)); return p; }
  function table(head, cls) {
    var t = el("table", null, "compare " + (cls || "")), th = el("thead"), tr = el("tr");
    head.forEach(function (h) { tr.append(el("th", h, "colhead")); });
    th.append(tr); t.append(th); t.append(el("tbody"));
    return t;
  }
  function addRow(t, cells, cls) {
    var tr = el("tr");
    cells.forEach(function (c, i) { tr.append(el(i === 0 ? "th" : "td", c, i === 0 ? "rowhead" : "")); });
    if (cls) tr.className = cls;
    t.lastChild.append(tr);
    return tr;
  }
  function wrapScroll(t) { var s = el("div", null, "scroll"); s.append(t); return s; }
  var cls = function (ok) { return ok ? "ok" : "failed"; };

  function renderInputs() {
    $("in-a").value = state.a; $("in-b").value = state.b; $("in-floor").value = state.floor; $("in-x").value = state.x;
  }
  function hideAll() { ["verdict", "identity", "speed", "needle", "quality"].forEach(function (id) { $(id).hidden = true; }); $("warnings").textContent = ""; }

  function render(res) {
    var w = $("warnings"); w.textContent = "";
    if (res.warnings.length) { var ul = el("ul", null, "warnlist"); res.warnings.forEach(function (m) { ul.append(el("li", m)); }); w.append(ul); }

    var v = panel("verdict", "Verdict for b");
    var headline = res.verdict === "pass" ? "b passes: the decode floor is met, the needle found every code, and no quality row is worse."
      : res.verdict === "inconclusive" ? "The verdict is inconclusive: the two results cannot be compared as they are, so b is not marked as passing." : "b does not pass.";
    v.append(el("p", headline, "headline " + (res.verdict === "pass" ? "ok" : res.verdict === "inconclusive" ? "warnings" : "failed")));
    if (res.fails.length) { var f = el("ul", null, "warnlist"); res.fails.forEach(function (m) { f.append(el("li", m)); }); v.append(f); }
    if (res.inconclusive.length) { v.append(el("p", "Why it is inconclusive:", "hint")); var iu = el("ul", null, "warnlist"); res.inconclusive.forEach(function (m) { iu.append(el("li", m)); }); v.append(iu); }
    if (res.notes.length) { var n = el("ul"); res.notes.forEach(function (m) { n.append(el("li", m)); }); v.append(n); }
    v.append(el("p", "Rule: b passes when its long decode median is at least the floor, the needle found every code, and no quality row is worse than a. It is inconclusive, never a pass, when the speed sources differ, the quality counts do not measure the same cases and instruments, or b is not a usable result. A tie is reported as a tie, never as a win. Quality counts come from a small set of cases (20 to 30), so the sample is small: a tie there means the data cannot tell the two apart, not that they are equal.", "hint"));

    var id = panel("identity", "The two results");
    var t = table(["", "a (reference)", "b (candidate)"]);
    [["Model", "model"], ["Quantization", "quant"], ["Engine", "engine"], ["Config id", "config_id"], ["Machine", "machine"], ["GPU", "gpus"], ["Speed source", "speed_source"]].forEach(function (r) {
      addRow(t, [r[0], txt(res.identity.a[r[1]]), txt(res.identity.b[r[1]])]);
    });
    id.append(wrapScroll(t));

    var sp = panel("speed", "Speed");
    var st = table(["Size · measure", "a", "b", "b vs a", "Verdict"]);
    res.speed.forEach(function (r) {
      var d = r.key === "decode_tps" ? 1 : 0;
      addRow(st, [r.size + " · " + r.label, num(r.a, d), num(r.b, d), r.pct === null ? "–" : (r.pct > 0 ? "+" : "") + num(r.pct, 1) + " %", r.verdict], r.verdict === "faster" ? "win" : r.verdict === "slower" ? "slow" : "");
    });
    sp.append(wrapScroll(st));
    if (res.speedMixed) sp.append(el("p", "The speed sources differ (a: " + res.identity.a.speed_source + ", b: " + res.identity.b.speed_source + "), so only the measured values are shown: no change and no faster or slower verdict is computed. The floor below is checked on b's own value.", "note"));
    sp.append(el("p", "Decode floor: b's long decode median is " + num(res.floor.value, 1) + " tok/s against a floor of " + num(res.floor.floor, 1) + " tok/s: " + (res.floor.ok ? "ok" : "not met") + ".", "headline " + cls(res.floor.ok)));
    sp.append(el("p", "Noise bands, the same as the dashboard: " + D.BAND.prompt + "% for prompt speed, " + D.BAND.decode + "% for decode and first token. A change inside the band is run-to-run noise. For first token, lower is faster.", "hint"));

    var ne = panel("needle", "Needle");
    var nt = table(["", "a", "b"]);
    var rowOf = function (label, f) { addRow(nt, [label, f(res.needle.a), f(res.needle.b)]); };
    rowOf("Codes found", function (s) { return s.skipped ? "skipped" + (s.reason ? " (" + s.reason + ")" : "") : s.found + " / " + s.codes; });
    rowOf("Passes (found = codes)", function (s) { return s.skipped ? "no (skipped)" : s.pass ? "yes" : "no"; });
    rowOf("Target tokens", function (s) { return s.skipped ? "–" : num(s.target_tokens, 0); });
    rowOf("Wall time (ms, median)", function (s) { return s.skipped ? "–" : num(s.wall_ms, 0); });
    ne.append(wrapScroll(nt));
    if (res.needle.a.skipped || res.needle.b.skipped) ne.append(el("p", "The needle block was skipped on " + (res.needle.a.skipped && res.needle.b.skipped ? "both sides" : res.needle.a.skipped ? "a" : "b") + ".", "note"));

    var q = panel("quality", "Quality (imported counts)");
    var qr = res.quality;
    if (qr.aSkipped || qr.bSkipped) {
      q.append(el("p", "Quality not measured" + (qr.aSkipped && qr.bSkipped ? " on either side." : qr.aSkipped ? " on a." : " on b."), "note"));
    } else if (qr.incompatible.length) {
      q.append(el("p", "The quality counts are inconclusive: they do not measure the same thing, so no tie, better or worse is computed.", "note"));
      var qi = el("ul", null, "warnlist"); qr.incompatible.forEach(function (m) { qi.append(el("li", m)); }); q.append(qi);
      [["a", qr.aFailed], ["b", qr.bFailed]].forEach(function (p) { q.append(el("p", "Failed cases on " + p[0] + " (opaque ids from the file): " + (p[1].length ? p[1].join(", ") : "none") + ".", "hint")); });
    } else {
      var qt = table(["Instrument", "a right/n", "a rate (95% interval)", "b right/n", "b rate (95% interval)", "Verdict"]);
      var units = function (r, side) { var c = side === "a" ? r.acases : r.bcases, u = side === "a" ? r.aunit : r.bunit; return (side === "a" ? r.aright + "/" + r.an : r.bright + "/" + r.bn) + (u ? " " + u + "s (" + c + " case" + (c === 1 ? "" : "s") + ")" : ""); };
      var span = function (r) { return r ? pct(r.rate) + " (" + pct(r.lo) + " to " + pct(r.hi) + ")" : "–"; };
      qr.rows.forEach(function (r) {
        addRow(qt, [r.label, units(r, "a"), span(r.a), units(r, "b"), span(r.b), r.verdict + (r.beyondX ? " (drop of " + num(r.dropPoints, 1) + " points, beyond " + state.x + ")" : "")], r.verdict === "worse" ? "slow" : r.verdict === "better" ? "win" : "");
      });
      if (qr.mean && qr.mean.a !== null && qr.mean.b !== null) addRow(qt, ["Mean of instruments", "", pct(qr.mean.a), "", pct(qr.mean.b), "not a verdict"], "");
      q.append(wrapScroll(qt));
      [["a", qr.aFailed], ["b", qr.bFailed]].forEach(function (p) { q.append(el("p", "Failed cases on " + p[0] + " (opaque ids from the file): " + (p[1].length ? p[1].join(", ") : "none") + ".", "hint")); });
    }
    q.append(el("p", "Each instrument counts its own unit (a case or a question), so the rows are never added into one rate; the mean of instruments is a plain average of the rates and takes no part in the verdict. With 20 to 30 cases the sample is small. The interval is a Wilson score interval at 95%. Tie: the intervals overlap. Better or worse: they do not. x is a flag, not a fail condition: a worse row is flagged when b is more than " + state.x + " percentage points below a.", "hint"));
  }

  function status(msg) { $("status").textContent = msg || ""; }
  function refresh() {
    if (!docs.a || !docs.b) return;
    var res = D.decide(docs.a, docs.b, { floor: state.floor, x: state.x });
    render(res);
    document.title = "A/B " + (docs.a.label || "a") + " vs " + (docs.b.label || "b") + " · runtime-bench";
  }
  function fetchDoc(id) { return fetch(id, { cache: "no-cache" }).then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); }); }
  function load() {
    var my = ++token;
    docs = { a: null, b: null }; hideAll(); status("");
    renderInputs();
    if (state.errors.length) { $("subtitle").textContent = "A result id is not valid."; status(state.errors.join("; ") + ". An id looks like results/<name>.result.json."); return Promise.resolve(); }
    if (!state.a || !state.b) { $("subtitle").textContent = "Pick a reference (a) and a candidate (b) result."; status("Give both a and b."); return Promise.resolve(); }
    $("subtitle").textContent = "Loading the result files.";
    return Promise.all([fetchDoc(state.a), fetchDoc(state.b)]).then(function (r) {
      if (my !== token) return;
      docs = { a: r[0], b: r[1] };
      $("subtitle").textContent = "a is the reference, b is the candidate.";
      refresh();
    }).catch(function () {
      if (my !== token) return;
      $("subtitle").textContent = "A result file could not be loaded.";
      status("One of the files may have been removed, or it is not a result of this site.");
    });
  }

  // Every visible choice goes to the URL; a change of a or b loads again, a change of floor or x only redraws.
  function onId(key, input) {
    return function () { var p = D.parseParams("?" + key + "=" + encodeURIComponent(input.value.trim())); state[key] = p[key]; state.errors = D.parseParams(D.buildSearch(state)).errors; writeUrl(); load(); };
  }
  function onNum(key, input, dflt) {
    return function () { var n = Number(input.value); state[key] = isFinite(n) && input.value !== "" && (key === "x" ? n >= 0 : n > 0) ? n : dflt; writeUrl(); refresh(); };
  }
  $("in-a").addEventListener("change", onId("a", $("in-a")));
  $("in-b").addEventListener("change", onId("b", $("in-b")));
  $("in-floor").addEventListener("change", onNum("floor", $("in-floor"), D.DEFAULT_FLOOR));
  $("in-x").addEventListener("change", onNum("x", $("in-x"), D.DEFAULT_X));
  applyTheme();
  themeButton();
  writeUrl();
  load();
})();
