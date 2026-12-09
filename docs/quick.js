"use strict";
// Quick view page: draws what quick-logic.js computes. The URL is the whole state (?ids=&metric=&base=&all=&theme=); everything from the files goes through textContent or SVG attributes.
(function () {
  var Q = window.StrataQuick, SVGNS = "http://www.w3.org/2000/svg";
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, text, cls) { var e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = String(text); if (cls) e.className = cls; return e; }
  function svg(tag, attrs, text) {
    var e = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, String(attrs[k])); });
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  var txt = function (v) { return v === null || v === undefined || v === "" ? "–" : String(v); };
  var state = Q.parseParams(location.search), docs = [], token = 0;

  // The theme is part of the URL (theme=light|dark) and light is the default, so one URL draws the same on every machine. The shared theme.js is not loaded here.
  var effectiveTheme = function () { return state.theme || "light"; };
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
    try { history.replaceState(null, "", location.pathname + Q.buildSearch(state)); } catch (e) { /* file:// */ }
  }
  function status(msg) { $("status").textContent = msg || ""; }
  var label = function (d, i) { return d && d.label ? String(d.label) : "result " + (i + 1); };
  var shortGpu = function (n) { var s = String(n).replace(/\s*\([^)]*\)/g, "").trim(); return s || String(n); };
  var gpuText = function (d) { return ((d.machine || {}).gpus || []).map(function (g) { return shortGpu(g.name) + (g.vram_gb ? " " + g.vram_gb + " GB" : ""); }).join(", ") || null; };

  function clear() { ["chart-panel", "table-panel", "details"].forEach(function (id) { $(id).hidden = true; }); $("cards").textContent = ""; $("notes").textContent = ""; }
  function setSelect(sel, options, value) {
    sel.textContent = "";
    options.forEach(function (o) { var op = el("option", o[1]); op.value = o[0]; sel.append(op); });
    sel.value = value; sel.disabled = !options.length;
  }

  function cards() {
    var box = $("cards"); box.textContent = "";
    docs.forEach(function (d, i) {
      var c = el("div", null, "card"), p = d.protocol || {}, st = (d.validity || {}).status, probs = Q.problems(d);
      var b = el("b", label(d, i), "long"); c.append(b);
      c.append(el("span", txt(p.id) + (p.suite ? " · " + p.suite : ""), "pill muted"), el("br"));
      [["Model", (d.model || {}).family], ["Quantization", (d.model || {}).quant], ["Engine", (d.engine || {}).version || d.build_info], ["GPU", gpuText(d)],
        ["Context", typeof d.n_ctx === "number" ? Q.fmt(d.n_ctx, 0) : null], ["Status", st], ["Date", ((d.submission || {}).date || "").slice(0, 10) || null], ["Speed source", Q.speedSource(d)]].forEach(function (r) {
        var line = el("div", null, "kv"); line.append(el("span", r[0] + ": "), el("span", txt(r[1]), r[0] === "Status" && st ? (st === "ok" ? "ok" : st === "warnings" ? "warnings" : "failed") : ""));
        c.append(line);
      });
      if (probs.length) { var ul = el("ul", null, "warnlist"); probs.forEach(function (m) { ul.append(el("li", m)); }); c.append(ul); }
      box.append(c);
    });
  }
  function noteList() {
    var w = $("notes"); w.textContent = "";
    var list = Q.notes(docs);
    if (list.length) { var ul = el("ul", null, "warnlist"); list.forEach(function (m) { ul.append(el("li", m)); }); w.append(ul); }
  }

  var deltaClass = function (k) { return k === "better" ? "ok" : k === "worse" ? "failed" : "muted"; };

  function chart(m) {
    var def = m.def, n = m.rows.length, ids = state.ids;
    var barW = 30, gap = 6, groupW = n * barW + (n - 1) * gap, pad = 28, left = 64, top = 34, bottom = 44, plotH = 240;
    var W = left + m.groups.length * (groupW + pad) + 8, H = top + plotH + bottom;
    var ax = Q.niceTicks(m.max), y = function (v) { return top + plotH - (ax.top > 0 ? v / ax.top : 0) * plotH; };
    var s = svg("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, role: "img", "class": "viz quick",
      "aria-label": def.label + " (" + def.unit + ") for " + n + (n === 1 ? " result" : " results") + " across " + m.groups.map(Q.groupLabel).join(", ") + ". The table below has the same numbers." });
    s.append(svg("title", {}, def.label + " (" + def.unit + ")"));
    s.append(svg("text", { x: 4, y: 16, "class": "axis-unit" }, def.label + " (" + def.unit + ")" + (def.better === "high" ? ", higher is better" : def.better === "low" ? ", lower is better" : "")));
    ax.ticks.forEach(function (t) {
      s.append(svg("line", { x1: left, x2: W - 4, y1: y(t), y2: y(t), "class": "grid" }));
      s.append(svg("text", { x: left - 6, y: y(t) + 4, "text-anchor": "end", "class": "tick" }, Q.fmt(t, ax.top < 10 ? 1 : 0)));
    });
    m.groups.forEach(function (g, gi) {
      var x0 = left + pad / 2 + gi * (groupW + pad);
      m.rows.forEach(function (r, ri) {
        var cell = r.cells[gi], v = cell.value;
        if (!v) return;
        var x = x0 + ri * (barW + gap), h = Math.max(1, y(0) - y(v.median));
        var rect = svg("rect", { x: x, y: y(v.median), width: barW, height: h, "class": "bar b" + ri, "data-group": g, "data-result": ri });
        var tip = label(docs[ri], ri) + " · " + Q.groupLabel(g) + ": " + Q.fmtValue(def, v) + " " + def.unit + (cell.delta ? " · " + (Q.fmtDelta(def, cell.delta) || "no relative change (different speed source)") : "");
        rect.append(svg("title", {}, tip));
        s.append(rect);
        s.append(svg("text", { x: x + barW / 2, y: y(v.median) - 4, "text-anchor": "middle", "class": "val" }, Q.fmt(v.median, def.digits)));
      });
      s.append(svg("text", { x: x0 + groupW / 2, y: top + plotH + 18, "text-anchor": "middle", "class": "tick" }, Q.groupLabel(g)));
    });
    s.append(svg("line", { x1: left, x2: left, y1: top, y2: top + plotH, "class": "axis" }), svg("line", { x1: left, x2: W - 4, y1: y(0), y2: y(0), "class": "axis" }));
    var host = $("chart"); host.textContent = ""; host.append(s);
    var lg = $("legend"); lg.textContent = "";
    docs.forEach(function (d, i) { var it = el("span", null, "lg"); it.append(el("i", null, "sw b" + i), document.createTextNode(label(d, i) + (ids[i] === state.base && n > 1 ? " (baseline)" : ""))); lg.append(it); });
    $("chart-title").textContent = def.label + " (" + def.unit + ")";
    $("chart-panel").hidden = false;
  }

  function table(m) {
    var def = m.def, p = $("table-panel"); p.textContent = ""; p.hidden = false;
    p.append(el("h2", "Medians"));
    var t = el("table", null, "compare"), th = el("thead"), hr = el("tr");
    hr.append(el("th", "Result", "colhead"));
    m.groups.forEach(function (g) { hr.append(el("th", Q.groupLabel(g), "colhead")); });
    th.append(hr); t.append(th);
    var tb = el("tbody");
    m.rows.forEach(function (r) {
      var tr = el("tr"), head = el("th", null, "rowhead");
      head.append(el("span", label(docs[r.index], r.index)));
      if (r.isBase && m.rows.length > 1) head.append(el("br"), el("span", "baseline", "hint"));
      tr.append(head);
      r.cells.forEach(function (c) {
        var td = el("td", Q.fmtValue(def, c.value), "num");
        var d = c.delta ? Q.fmtDelta(def, c.delta) : "";
        if (d && c.delta.kind !== "baseline") td.append(el("br"), el("span", d, "delta " + deltaClass(c.delta.kind)));
        tr.append(td);
      });
      tb.append(tr);
    });
    t.append(tb);
    var sc = el("div", null, "scroll"); sc.append(t); p.append(sc);
    p.append(el("p", "Each cell is the median, then the range from the lowest to the highest run in brackets when the file has one. The change is against the baseline; a change inside the noise band (" + Q.BAND.prompt + "% for prompt speed, " + Q.BAND.decode + "% for decode, first token and load, " + 2 + " points for the agent cache hit rate) is shown as noise, never as a win.", "hint"));
    if (m.mixedSource) p.append(el("p", "No relative change is shown for this measurement: the results measured speed differently.", "note"));
  }

  function details() {
    var box = $("details"); box.textContent = ""; box.hidden = false;
    box.append(el("h2", "Details"));
    docs.forEach(function (d, i) {
      var det = el("details", null, "more"), sm = el("summary", label(d, i)), r = d.runner || {}, c = d.config || {}, mc = d.machine || {};
      det.append(sm);
      var tb = el("table", null, "compare"), body = el("tbody");
      [["Runner", r.name ? r.name + " " + txt(r.version) + (r.commit ? " (" + r.commit + ")" : "") : null], ["CPU", mc.cpu],
        ["RAM", mc.ram_gb ? mc.ram_gb + " GB" + (mc.ram_type ? " " + mc.ram_type : "") + (mc.ram_speed_mts ? " " + mc.ram_speed_mts + " MT/s" : "") : null],
        ["Config origin", c.config_origin ? c.config_origin + (c.config_origin_verified ? " (verified)" : "") : null], ["Config id", c.config_id]].forEach(function (kv) {
        var tr = el("tr"); tr.append(el("th", kv[0], "rowhead"), el("td", txt(kv[1]))); body.append(tr);
      });
      tb.append(body); det.append(tb);
      if ((c.args || []).length) { det.append(el("h3", "Server arguments")); det.append(el("pre", c.args.join(" "))); }
      box.append(det);
    });
  }

  // Draw with the current state: pick the measurement and the baseline that exist, write them into the address, then draw.
  function refresh() {
    if (!docs.length) return;
    var avail = Q.availableMetrics(docs, state.all);
    state.metric = Q.resolveMetric(state.metric, avail);
    state.base = Q.resolveBase(state.base, state.ids);
    setSelect($("in-metric"), avail.map(function (m) { return [m.key, m.label + " (" + m.unit + ")"]; }), state.metric);
    setSelect($("in-base"), state.ids.map(function (id, i) { return [id, label(docs[i], i)]; }), state.base);
    $("in-base").disabled = docs.length < 2;
    $("in-all").checked = state.all;
    writeUrl();
    cards(); noteList(); details();
    var def = Q.metricDef(state.metric);
    if (!def) { $("chart-panel").hidden = true; $("table-panel").hidden = true; status("The selected results share no measurement. Tick \"Show every measurement\" to see the ones some of them have."); return; }
    status("");
    var m = Q.model(docs, state.ids, def, state.base);
    chart(m); table(m);
    document.title = "Quick view " + docs.map(label).join(" vs ") + " · strata-bench";
  }

  function fetchDoc(id) { return fetch(id, { cache: "no-cache" }).then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); }); }
  function load() {
    var my = ++token;
    docs = []; clear(); status("");
    $("in-ids").value = state.ids.join(",");
    if (state.errors.length) { $("subtitle").textContent = "A result id is not valid."; status(state.errors.join("; ") + ". An id looks like results/<name>.result.json."); return Promise.resolve(); }
    if (!state.ids.length) { $("subtitle").textContent = "Pick one to three results on the dashboard."; status("Give at least one result id."); return Promise.resolve(); }
    $("subtitle").textContent = "Loading the result files.";
    return Promise.all(state.ids.map(fetchDoc)).then(function (r) {
      if (my !== token) return;
      docs = r;
      $("subtitle").textContent = docs.length + (docs.length === 1 ? " result" : " results") + ", one bar each.";
      refresh();
    }).catch(function () {
      if (my !== token) return;
      $("subtitle").textContent = "A result file could not be loaded.";
      status("One of the files may have been removed, or it is not a result of this site.");
    });
  }

  $("in-ids").addEventListener("change", function () {
    var p = Q.parseParams("?ids=" + encodeURIComponent($("in-ids").value));
    state.ids = p.ids; state.errors = p.errors; state.base = Q.resolveBase(state.base, state.ids);
    writeUrl(); load();
  });
  $("in-metric").addEventListener("change", function () { state.metric = $("in-metric").value; refresh(); });
  $("in-base").addEventListener("change", function () { state.base = $("in-base").value; refresh(); });
  $("in-all").addEventListener("change", function () { state.all = $("in-all").checked; refresh(); });
  applyTheme();
  themeButton();
  writeUrl();
  load();
})();
