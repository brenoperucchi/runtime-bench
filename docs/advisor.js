"use strict";
// Engine advisor page: draws what advisor-logic.js computes. The URL is the whole state; everything from the data goes through textContent.
(function () {
  var A = window.BenchAdvisor;
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, text, cls) { var e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = String(text); if (cls) e.className = cls; return e; }
  var isNum = function (v) { return typeof v === "number" && isFinite(v); };
  var num = function (v, d) { return isNum(v) ? v.toLocaleString(undefined, { maximumFractionDigits: d === undefined ? 0 : d }) : "–"; };

  var state = A.parseParams(location.search), rows = [];

  document.addEventListener("themechange", function (ev) { if (state.theme) { state.theme = ev.detail; writeUrl(); } });
  function writeUrl() { try { history.replaceState(null, "", location.pathname + A.buildSearch(state)); } catch (e) { /* file:// */ } }

  function fillSelect(id, anyLabel, values, current, labelOf) {
    var s = $(id); s.textContent = "";
    var any = el("option", anyLabel); any.value = ""; s.append(any);
    values.forEach(function (v) { var o = el("option", labelOf ? labelOf(v) : v); o.value = String(v); s.append(o); });
    s.value = current ? String(current) : "";
  }
  function renderControls() {
    var o = A.options(rows);
    fillSelect("in-model", "Auto (most compared model)", o.models, state.model);
    fillSelect("in-gpu", "Any GPU", o.gpus, state.gpu);
    fillSelect("in-vram", "Any VRAM", o.vram, state.vram, function (v) { return "≤ " + v + " GB VRAM"; });
    fillSelect("in-os", "Any OS", o.os, state.os);
    fillSelect("in-backend", "Any backend", o.backends, state.backend);
    var p = $("in-priority"); p.textContent = "";
    A.PRIORITIES.forEach(function (x) { var op = el("option", x.label); op.value = x.key; p.append(op); });
    p.value = state.priority;
  }

  function metricLine(label, m, fmt) {
    var d = el("div", null, "adv-metric");
    d.append(el("span", label, "adv-mlabel"));
    var v = el("span", m ? fmt(m) : "not measured", m ? "adv-mvalue" : "adv-mvalue muted");
    d.append(v);
    return d;
  }
  function card(c) {
    var s = el("section", null, "q-card adv-card");
    var head = el("div", null, "adv-head");
    head.append(el("span", "#" + c.rank, "adv-rank"));
    var h = el("h3", c.label); head.append(h);
    s.append(head);
    var chips = el("p", null, "adv-chips");
    [c.row.quant, c.row.gpu + (c.row.gpu_count > 1 ? " ×" + c.row.gpu_count : ""), c.row.model, c.row.protocol].forEach(function (t) { if (t) chips.append(el("span", t, "pill muted")); });
    if (c.row.status && c.row.status !== "ok") chips.append(el("span", c.row.status, "pill muted"));
    s.append(chips);
    var m = c.metrics;
    s.append(metricLine("Decode", m.decode, function (x) { return num(x.value, 1) + " tok/s (" + x.size + ")"; }));
    s.append(metricLine("Prompt speed", m.prefill, function (x) { return num(x.value) + " tok/s (" + x.size + ")"; }));
    s.append(metricLine("First token", m.ttft, function (x) { return num(x.value) + " ms (" + x.size + ")"; }));
    s.append(metricLine("Several clients", m.clients, function (x) { return num(x.value, 1) + " tok/s total (" + x.n + " clients)"; }));
    s.append(el("p", c.runs + (c.runs === 1 ? " run" : " runs") + " for this engine in the filter, " + c.profileRuns + " on this exact setup", "q-inline"));
    var links = el("p", null, "adv-links");
    var a = el("a", "Inspect this run →"); a.href = "result.html?id=" + encodeURIComponent(c.row.id); links.append(a);
    var b = el("a", "Open in Quick view"); b.href = "index.html?ids=" + encodeURIComponent(c.row.id).replace(/%2F/g, "/"); links.append(b);
    s.append(links);
    return s;
  }
  function render() {
    var res = A.advise(rows, state), box = $("cards"), pr = A.PRIORITIES.filter(function (x) { return x.key === res.priority; })[0];
    box.textContent = "";
    $("status").textContent = res.matched + " of " + rows.length + " results match" + (res.model ? " (model: " + res.model + (res.autoModel ? ", picked because most engines were measured on it" : "") + ")" : "") + ". Ranked for: " + pr.label + " (" + pr.hint + ").";
    res.cards.forEach(function (c) { box.append(card(c)); });
    var n = $("unmeasured"); n.textContent = ""; n.hidden = !res.unmeasured.length;
    if (res.unmeasured.length) n.textContent = "No result measured this priority for: " + res.unmeasured.map(function (u) { return u.engine + " (" + u.runs + (u.runs === 1 ? " run)" : " runs)"); }).join(", ") + ".";
    if (!res.cards.length) box.append(el("p", res.matched ? "None of the matching results measured this priority. Try another priority." : "No result matches these filters.", "note"));
    writeUrl();
  }
  function bind(id, key, conv) { $(id).addEventListener("change", function (ev) { state[key] = conv ? conv(ev.target.value) : ev.target.value; render(); }); }

  fetch("data.json", { cache: "no-cache" }).then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); }).then(function (data) {
    rows = Array.isArray(data.results) ? data.results : [];
    renderControls();
    bind("in-model", "model"); bind("in-gpu", "gpu"); bind("in-vram", "vram", Number); bind("in-os", "os"); bind("in-backend", "backend"); bind("in-priority", "priority");
    render();
  }).catch(function (e) { $("status").textContent = "Could not load data.json (" + e.message + ")."; });
})();
