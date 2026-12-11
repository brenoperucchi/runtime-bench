"use strict";
// Quick view page: draws what quick-logic.js computes. The URL is the whole state (?ids=&metric=&base=&all=&theme=); published ids only.
// Local files live in memory and are never written to the URL, to storage or to the network. Everything from a file goes through textContent or SVG attributes.
(function () {
  var Q = window.BenchQuick, EN = window.BenchEngine, SVGNS = "http://www.w3.org/2000/svg";
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, text, cls) { var e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = String(text); if (cls) e.className = cls; return e; }
  function svg(tag, attrs, text) {
    var e = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, String(attrs[k])); });
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  var txt = function (v) { return v === null || v === undefined || v === "" ? "–" : String(v); };
  var state = Q.parseParams(location.search);
  var sel = state.errors.length ? [] : state.ids.slice();      // ordered selection: published ids and local ids; the first is the default baseline
  var rows = [], cache = {}, locals = [], localSeq = 0, docs = [], token = 0, statuses = [], validator = null;

  // The theme itself belongs to theme.js (saved choice, dark by default). A ?theme= already in the address is kept in step with the button, nothing more.
  document.addEventListener("themechange", function (ev) { if (state.theme) { state.theme = ev.detail; writeUrl(); } });
  var isDefault = false;      // the page chose the selection itself: the address stays as it was, only the user's own clicks write ids
  function writeUrl() {
    var s = isDefault ? { by: state.by, theme: state.theme, all: state.all } : state;
    try { history.replaceState(null, "", location.pathname + Q.buildSearch(s)); } catch (e) { /* file:// */ }
  }
  function status(msg) { $("status").textContent = msg || ""; }
  var label = function (d, i) { return d && d.label ? String(d.label) : "result " + (i + 1); };
  var shortGpu = function (n) { var s = String(n).replace(/\s*\([^)]*\)/g, "").trim(); return s || String(n); };
  var gpuText = function (d) { return ((d.machine || {}).gpus || []).map(function (g) { return shortGpu(g.name) + (g.vram_gb ? " " + g.vram_gb + " GB" : ""); }).join(", ") || null; };
  var docOf = function (id) { return Q.isLocalId(id) ? (locals.filter(function (l) { return l.id === id; })[0] || {}).doc : cache[id]; };

  function clear() { ["chart-panel", "table-panel", "details"].forEach(function (id) { $(id).hidden = true; }); $("cards").textContent = ""; $("notes").textContent = ""; }
  function setSelect(sel_, options, value) {
    sel_.textContent = "";
    options.forEach(function (o) { var op = el("option", o[1]); op.value = o[0]; sel_.append(op); });
    sel_.value = value; sel_.disabled = !options.length;
  }

  // ---- sidebar and finder: the list of results ----
  // Who "mine" means lives in the address (?by=name), so a bookmark keeps it; nothing is stored in the browser.
  var fil = { by: "", gpu: "", model: "", quant: "", protocol: "", engine: "", from: "", to: "", mine: false, q: "" };
  function entries() {
    var list = locals.map(function (l) { return l.entry; }), seen = {};
    rows.forEach(function (r) { seen[r.id] = 1; list.push(Q.entryOfRow(r)); });
    sel.forEach(function (id) { if (!Q.isLocalId(id) && !seen[id]) list.push(Q.entryOfDoc(id, cache[id], id.replace(/^results\//, "").replace(/\.result\.json$/, ""), false)); });
    return list;
  }
  // A choice the user makes on a default pick makes it theirs: from then on the address carries it.
  function adopt() { if (isDefault) { isDefault = false; state.ids = Q.publishedIds(sel); $("default-note").textContent = ""; } }
  function listNote(msg) { $("sel-note").textContent = msg || ""; }
  function itemNode(e) {
    var on = sel.indexOf(e.id) >= 0, li = el("li", null, "q-item" + (on ? " on" : "")), lab = el("label"), cb = el("input");
    cb.type = "checkbox"; cb.checked = on; cb.setAttribute("data-id", e.id); cb.setAttribute("aria-label", "Select " + e.label);
    cb.addEventListener("change", function () { toggle(e.id, cb.checked); });
    var main = el("span", null, "q-itemmain"), top = el("span", null, "q-itemtop");
    if (on) top.append(el("i", null, "q-dot b" + sel.indexOf(e.id)));
    top.append(el("span", e.label, "q-name"));
    var meta = el("span", null, "q-meta");
    meta.append(el("span", e.protocol, "q-badge"));
    if (e.local) meta.append(el("span", "this browser only", "q-badge local"));
    else if (Q.isMine(e, state.by)) meta.append(el("span", "yours", "q-badge mine"));
    var rest = [e.date, e.machine, e.by ? "by " + e.by : ""].filter(Boolean).join(" · ");
    if (rest) meta.append(el("span", rest, "q-sub"));
    main.append(top, meta); lab.append(cb, main); li.append(lab);
    return li;
  }
  // Ticked results first (so they never sit below the fold), then yours, then the rest, newest first.
  function fillList(ul, shown, emptyMsg) {
    ul.textContent = "";
    var order = Q.sortEntries(shown, state.by), ticked = sel.map(function (id) { return order.filter(function (e) { return e.id === id; })[0]; }).filter(Boolean);
    ticked.concat(order.filter(function (e) { return sel.indexOf(e.id) < 0; })).forEach(function (e) { ul.append(itemNode(e)); });
    if (!shown.length) ul.append(el("li", emptyMsg, "q-empty"));
  }
  function renderList() {
    var all = entries(), shown = Q.filterEntries(all, $("in-search").value, null, state.by);
    $("sel-count").textContent = sel.length + "/" + Q.MAX + " selected";
    $("order-note").textContent = state.by ? "Newest first, yours (" + state.by + ") on top." : "Newest first. Open Filters to put yours on top (the link keeps your name).";
    fillList($("result-list"), shown, all.length ? "No result matches the search." : "The list of results could not be loaded.");
    var anyLocal = sel.some(Q.isLocalId);
    $("local-note").hidden = !anyLocal; $("local-note").textContent = anyLocal ? Q.LOCAL_NOTE : "";
    renderFinder();
  }
  var FACETS = [["f-by", "by", "Anyone"], ["f-gpu", "gpu", "Any GPU"], ["f-model", "model", "Any model"], ["f-quant", "quant", "Any quantisation"], ["f-engine", "engine", "Any engine"]];
  function protocolFacet(all) {
    var n = {}; all.forEach(function (e) { var k = e.protocol.split(" · ")[0]; n[k] = (n[k] || 0) + 1; });
    return Object.keys(n).map(function (v) { return { value: v, count: n[v] }; }).sort(function (a, b) { return b.count - a.count; });
  }
  function fillFacet(id, values, any, current) {
    var s = $(id), opts = [["", any]].concat(values.map(function (f) { return [f.value, f.value + " (" + f.count + ")"]; }));
    setSelect(s, opts, values.some(function (f) { return f.value === current; }) ? current : "");
    s.disabled = false;
  }
  function renderFinder() {
    var all = entries();
    FACETS.forEach(function (f) { fillFacet(f[0], Q.facet(all, f[1]), f[2], fil[f[1]]); });
    fillFacet("f-protocol", protocolFacet(all), "Any protocol", fil.protocol);
    var shown = Q.filterEntries(all, fil.q, fil, state.by);
    $("finder-count").textContent = shown.length + " of " + all.length + " results · " + sel.length + "/" + Q.MAX + " selected";
    fillList($("finder-list"), shown, all.length ? "No result matches these filters." : "The list of results could not be loaded.");
  }
  function readFinder() {
    fil.q = $("f-search").value;
    FACETS.concat([["f-protocol", "protocol"]]).forEach(function (f) { fil[f[1]] = $(f[0]).value; });
    fil.from = $("f-from").value; fil.to = $("f-to").value; fil.mine = $("f-mine").checked;
    renderFinder();
  }
  function setMe() {
    state.by = $("f-me").value.trim().slice(0, 60); writeUrl(); renderList();
  }
  function openFinder() {
    $("f-me").value = state.by || ""; renderFinder();
    var d = $("finder");
    if (typeof d.showModal === "function") { if (!d.open) d.showModal(); } else d.setAttribute("open", "");
  }
  function closeFinder() { var d = $("finder"); if (typeof d.close === "function") d.close(); else d.removeAttribute("open"); }
  function resetFilters() {
    fil = { by: "", gpu: "", model: "", quant: "", protocol: "", engine: "", from: "", to: "", mine: false, q: "" };
    ["f-search", "f-from", "f-to"].forEach(function (id) { $(id).value = ""; }); $("f-mine").checked = false; renderFinder();
  }
  function toggle(id, on) {
    var r = Q.toggleSelection(sel, id, on);
    if (r.refused) { listNote("Three results at most. Untick one first."); $("finder-note").textContent = "Three results at most. Untick one first."; renderList(); return; }
    listNote(""); $("finder-note").textContent = ""; isDefault = false; $("default-note").textContent = "";
    sel = r.sel; state.errors = []; state.ids = Q.publishedIds(sel);
    renderList(); redraw();
  }

  // ---- cards, chart, table, details ----
  function cards() {
    var box = $("cards"); box.textContent = "";
    docs.forEach(function (d, i) {
      var c = el("div", null, "q-sum b" + i), p = d.protocol || {}, st = (d.validity || {}).status, probs = Q.problems(d), head = el("div", null, "q-sumhead");
      head.append(el("b", label(d, i), "q-sumname"), el("span", txt(p.id) + (p.suite ? " · " + p.suite : ""), "q-badge"));
      c.append(head);
      if (Q.isLocalId(sel[i])) c.append(el("span", "this browser only", "q-badge local"));
      var grid = el("div", null, "q-fields");
      var model = [(d.model || {}).family, (d.model || {}).quant].filter(Boolean).join(" · ");
      [["Model", model], ["Engine", EN.ofDoc(d)], ["GPU", gpuText(d)], ["Context", typeof d.n_ctx === "number" ? Q.fmt(d.n_ctx, 0) + " tokens" : null],
        ["Contributor", (d.submission || {}).by || null], ["Status", st], ["Date", ((d.submission || {}).date || "").slice(0, 10) || null], ["Speed source", Q.speedSource(d)]].forEach(function (r) {
        var f = el("div", null, "q-f");
        f.append(el("span", r[0], "q-k"), el("span", txt(r[1]), "q-v" + (r[0] === "Status" && st ? " " + (st === "ok" ? "ok" : st === "warnings" ? "warnings" : "failed") : "")));
        grid.append(f);
      });
      c.append(grid);
      if (probs.length) { var ul = el("ul", null, "warnlist"); probs.forEach(function (m) { ul.append(el("li", m)); }); c.append(ul); }
      box.append(c);
    });
  }
  function noteList() {
    var w = $("notes"); w.textContent = "";
    var list = Q.notes(docs);
    if (list.length) { var ul = el("ul", null, "warnlist q-warn"); list.forEach(function (m) { ul.append(el("li", m)); }); w.append(ul); }
  }

  var chipClass = function (k) { return k === "better" ? "good" : k === "worse" ? "bad" : "noise"; };
  var roundedTop = function (x, y, w, h, r) {
    r = Math.max(0, Math.min(r, w / 2, h));
    return "M" + x + " " + (y + h) + "V" + (y + r) + "Q" + x + " " + y + " " + (x + r) + " " + y + "H" + (x + w - r) + "Q" + (x + w) + " " + y + " " + (x + w) + " " + (y + r) + "V" + (y + h) + "Z";
  };

  // One svg for the groups of one part of the chart, with its own scale.
  function partSvg(m, part, side) {
    var def = m.def, n = m.rows.length, g = part.idx.length, left = 70, right = 16, top = 44, plotH = 300, bottom = 40, gap = 6, barW = 44, pad = 40;
    var W = Math.max(side ? 340 : 960, left + right + g * (n * barW + (n - 1) * gap + pad)), H = top + plotH + bottom;
    var slot = (W - left - right) / g, barSize = Math.min(64, Math.max(14, Math.floor((slot - pad - (n - 1) * gap) / n)));
    var groupW = n * barSize + (n - 1) * gap, sc = Q.chartScale(part.max, plotH), y = function (v) { return top + plotH - sc.height(v); };
    var s = svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "class": "viz quick",
      "aria-label": def.label + " (" + def.unit + ") for " + n + (n === 1 ? " result" : " results") + " across " + part.idx.map(function (i) { return Q.groupLabel(m.groups[i]); }).join(", ") + ". The table below has the same numbers." });
    s.append(svg("title", {}, def.label + " (" + def.unit + ")"));
    s.append(svg("text", { x: left - 8, y: 20, "text-anchor": "end", "class": "axis-unit" }, def.unit));
    sc.ticks.forEach(function (t) {
      s.append(svg("line", { x1: left, x2: W - right, y1: y(t), y2: y(t), "class": "grid", "data-tick": t }));
      s.append(svg("text", { x: left - 8, y: y(t) + 4, "text-anchor": "end", "class": "tick" }, Q.fmt(t, sc.top < 10 ? 1 : 0)));
    });
    part.idx.forEach(function (gidx, gi) {
      var gr = m.groups[gidx];
      var x0 = left + slot * gi + (slot - groupW) / 2;
      m.rows.forEach(function (r, ri) {
        var cell = r.cells[gidx], v = cell.value;
        if (!v) return;
        var x = x0 + ri * (barSize + gap), h = sc.height(v.median), yy = y(v.median);
        if (h > 0) {
          var bar = svg("path", { d: roundedTop(x, yy, barSize, h, 8), "class": "qbar b" + ri, "data-group": gr, "data-result": ri, "data-value": v.median, "data-y": yy, "data-h": h });
          var tip = label(docs[ri], ri) + " · " + Q.groupLabel(gr) + ": " + Q.fmtValue(def, v) + " " + def.unit + (cell.delta ? " · " + (Q.fmtDelta(def, cell.delta) || "no relative change (different speed source)") : "");
          bar.append(svg("title", {}, tip));
          s.append(bar);
        }
        s.append(svg("text", { x: x + barSize / 2, y: yy - 8, "text-anchor": "middle", "class": "val" }, Q.fmt(v.median, def.digits)));
      });
      s.append(svg("text", { x: x0 + groupW / 2, y: top + plotH + 26, "text-anchor": "middle", "class": "group" }, Q.groupLabel(gr)));
    });
    s.append(svg("line", { x1: left, x2: W - right, y1: y(0), y2: y(0), "class": "axis" }));
    return s;
  }
  function chart(m) {
    var def = m.def, n = m.rows.length, host = $("chart"); host.textContent = "";
    var parts = Q.chartParts(m), side = parts.length > 1;
    host.className = "q-chart" + (side ? " q-sidebyside" : "");
    parts.forEach(function (part) {
      var box = el("div", null, "q-partbox");
      var s = partSvg(m, part, side);
      if (side) box.setAttribute("style", "flex:" + s.getAttribute("viewBox").split(" ")[2] + " 1 0");       // widths in proportion to the drawing: both charts share one pixel scale
      if (part.title) box.append(el("h3", part.title, "q-chartpart"));
      box.append(s);
      host.append(box);
    });
    var lg = $("legend"); lg.textContent = "";
    docs.forEach(function (d, i) { var it = el("span", null, "lg"); it.append(el("i", null, "sw b" + i), document.createTextNode(label(d, i) + (sel[i] === state.base && n > 1 ? " (baseline)" : ""))); lg.append(it); });
    $("chart-title").textContent = def.label;
    $("chart-sub").textContent = "Median values in " + def.unit + (def.better === "high" ? ", higher is better" : def.better === "low" ? ", lower is better" : "") + ". Hover a bar for the range.";
    $("chart-panel").hidden = false;
  }

  function table(m) {
    var def = m.def, p = $("table-panel"); p.textContent = ""; p.hidden = false;
    p.append(el("h2", "Measurements"));
    var t = el("table", null, "compare"), th = el("thead"), hr = el("tr");
    hr.append(el("th", "Result", "colhead"));
    m.groups.forEach(function (g) { hr.append(el("th", Q.groupLabel(g), "colhead")); });
    th.append(hr); t.append(th);
    var tb = el("tbody");
    m.rows.forEach(function (r) {
      var tr = el("tr"), head = el("th", null, "rowhead"), top = el("span", null, "q-rowname");
      top.append(el("i", null, "sw b" + r.index), el("span", label(docs[r.index], r.index)));
      head.append(top);
      if (r.isBase && m.rows.length > 1) head.append(el("span", "baseline", "hint q-basetag"));
      tr.append(head);
      r.cells.forEach(function (c) {
        var td = el("td", null, "num"), val = el("span", Q.fmtValue(def, c.value), "q-cell");
        td.append(val);
        var d = c.delta ? Q.fmtDelta(def, c.delta) : "";
        if (d && c.delta.kind !== "baseline") td.append(el("span", d, "q-chip " + chipClass(c.delta.kind)));
        tr.append(td);
      });
      tb.append(tr);
    });
    t.append(tb);
    var sc = el("div", null, "scroll"); sc.append(t); p.append(sc);
    p.append(el("p", "Each cell is the median, then the range from the lowest to the highest run in brackets when the file has one. The change is against the baseline; a change inside the noise band (" + Q.BAND.prompt + "% for prompt speed, " + Q.BAND.decode + "% for decode, first token and load, " + 2 + " points for the agent cache hit rate) is shown as noise, never as a win.", "hint"));
    if (m.mixedSource) p.append(el("p", "No relative change is shown for this measurement: the results measured speed differently.", "q-inline"));
  }

  function details() {
    var box = $("details"); box.textContent = ""; box.hidden = false;
    box.append(el("h2", "Report details"));
    docs.forEach(function (d, i) {
      var det = el("details", null, "more"), sm = el("summary", null), r = d.runner || {}, c = d.config || {}, mc = d.machine || {};
      sm.append(el("i", null, "sw b" + i), document.createTextNode(label(d, i))); det.append(sm);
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
    state.base = Q.resolveBase(state.base, sel);
    setSelect($("in-metric"), avail.map(function (m) { return [m.key, m.label + " (" + m.unit + ")"]; }), state.metric);
    setSelect($("in-base"), sel.map(function (id, i) { return [id, label(docs[i], i)]; }), state.base);
    $("in-base").disabled = docs.length < 2;
    $("in-shared").checked = !state.all;
    writeUrl();
    cards(); noteList(); details();
    var def = Q.metricDef(state.metric);
    if (!def) { $("chart-panel").hidden = true; $("table-panel").hidden = true; status("The selected results share no measurement. Untick \"Only measurements every result has\" to see the ones some of them have."); return; }
    status("");
    var m = Q.model(docs, sel, def, state.base);
    chart(m); table(m);
    document.title = "Quick view " + docs.map(label).join(" vs ") + " · runtime-bench";
  }

  function fetchJson(path) { return fetch(path, { cache: "no-cache" }).then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); }); }
  function redraw() {
    var my = ++token;
    docs = []; clear(); status("");
    if (!sel.length && !state.errors.length) { state.metric = ""; state.base = ""; }       // nothing is drawn, so the address carries no measurement
    setSelect($("in-metric"), [], ""); setSelect($("in-base"), [], "");
    writeUrl();
    if (state.errors.length) { $("subtitle").textContent = "A result id is not valid."; status(state.errors.join("; ") + ". An id looks like results/<name>.result.json."); return Promise.resolve(); }
    if (!sel.length) { $("subtitle").textContent = "Pick one to three results."; status("Tick one to three results in the list."); return Promise.resolve(); }
    var need = sel.filter(function (id) { return !Q.isLocalId(id) && !cache[id]; }), failed = [];
    if (need.length) $("subtitle").textContent = "Loading the result files.";
    return Promise.all(need.map(function (id) { return fetchJson(id).then(function (d) { cache[id] = d; }, function () { failed.push(id); }); })).then(function () {
      if (my !== token) return;
      if (failed.length) { $("subtitle").textContent = "A result file could not be loaded."; status("One of the files may have been removed, or it is not a result of this site."); renderList(); return; }
      docs = sel.map(docOf);
      $("subtitle").textContent = docs.length + (docs.length === 1 ? " result" : " results") + " selected.";
      renderList(); refresh();
    });
  }

  // ---- local files: checked in the browser with the public validator, kept in memory only ----
  function getValidator() {
    if (validator) return Promise.resolve(validator);
    var load = window.BenchQuickValidator ? window.BenchQuickValidator() : Promise.all([import("./validator.js"), fetchJson("schema.json")]).then(function (r) { return { gate: r[0].gate, schema: r[1] }; });
    return load.then(function (v) { validator = v; return v; });
  }
  function showStatuses() {
    var ul = $("file-status"); ul.textContent = "";
    statuses.slice(0, 8).forEach(function (s) {
      var li = el("li", null, "q-file " + (s.ok ? (s.status === "warnings" ? "warnings" : "ok") : "failed"));
      li.append(el("span", s.name, "q-fname"), el("span", s.ok ? s.status : "failed: " + s.problem, "q-fstatus"));
      ul.append(li);
    });
  }
  function readOne(file) {
    var name = file && file.name ? String(file.name) : "file";
    if (file.size > 1000000) return Promise.resolve({ ok: false, name: name, status: "failed", problem: "the file is larger than 1 MB" });
    return file.text().then(function (text) {
      return getValidator().then(function (v) {
        var res = Q.inspectLocal(name, text, v.gate, v.schema, locals.map(function (l) { return l.text; }));
        if (res.ok) {
          var id = Q.LOCAL_PREFIX + (++localSeq);
          locals.unshift({ id: id, text: text, doc: res.doc, entry: Q.entryOfDoc(id, res.doc, name.replace(/\.json$/i, ""), true) });
        }
        return res;
      });
    }).catch(function () { return { ok: false, name: name, status: "failed", problem: "the file could not be read" }; });
  }
  function loadFiles(list) {
    var files = Array.prototype.slice.call(list || []);
    if (!files.length) return Promise.resolve();
    return files.reduce(function (p, f) { return p.then(function () { return readOne(f).then(function (r) { statuses.unshift(r); }); }); }, Promise.resolve()).then(function () { showStatuses(); renderList(); });
  }

  $("in-metric").addEventListener("change", function () { adopt(); state.metric = $("in-metric").value; refresh(); });
  $("in-base").addEventListener("change", function () { adopt(); state.base = $("in-base").value; refresh(); });
  $("in-shared").addEventListener("change", function () { adopt(); state.all = !$("in-shared").checked; refresh(); });
  $("in-search").addEventListener("input", renderList);
  $("open-finder").addEventListener("click", openFinder);
  $("finder-close").addEventListener("click", closeFinder);
  $("f-reset").addEventListener("click", resetFilters);
  $("f-me").addEventListener("input", setMe);
  ["f-search", "f-from", "f-to"].forEach(function (id) { $(id).addEventListener("input", readFinder); });
  ["f-mine", "f-by", "f-gpu", "f-model", "f-quant", "f-protocol", "f-engine", "f-from", "f-to"].forEach(function (id) { $(id).addEventListener("change", readFinder); });
  $("pick").addEventListener("click", function () { $("file").click(); });
  $("file").addEventListener("change", function () { var f = $("file").files; loadFiles(f).then(function () { try { $("file").value = ""; } catch (e) { /* kept */ } }); });
  var drop = $("drop");
  ["dragenter", "dragover"].forEach(function (t) { drop.addEventListener(t, function (e) { e.preventDefault(); drop.className = "q-drop over"; }); });
  ["dragleave", "drop"].forEach(function (t) { drop.addEventListener(t, function (e) { e.preventDefault(); drop.className = "q-drop"; }); });
  drop.addEventListener("drop", function (e) { loadFiles(e.dataTransfer && e.dataTransfer.files); });
  renderList();
  fetchJson("data.json").then(function (d) { rows = Array.isArray(d.results) ? d.results : []; }, function () { rows = []; }).then(function () {
    if (!sel.length && !state.errors.length) {       // nothing asked for in the address: open with a sensible pick instead of an empty page
      var d = Q.defaultSelection(entries(), state.by);
      if (d.ids.length) { sel = d.ids; isDefault = true; state.ids = []; $("default-note").textContent = d.note; redraw(); }
    }
    renderList();
  });
  redraw();
})();
