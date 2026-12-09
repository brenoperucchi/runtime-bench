"use strict";
// The name of the engine behind a result ("Strata", "DACAN", "llama.cpp", ...). The schema has no field for it yet, so it is read from the first word of
// engine.build_info ("Strata 0.1.44"); tools/build_site.py applies the same rule, and a test keeps the two in step. An unreadable build_info gives "Unknown".
(function (root) {
  var NOT_A_NAME = { version: 1, build: 1, b: 1 };
  function nameOf(buildInfo) {
    var first = String(buildInfo == null ? "" : buildInfo).trim().split(/\s+/)[0] || "";
    return /^[A-Za-z][A-Za-z0-9._+-]*$/.test(first) && !NOT_A_NAME[first.toLowerCase()] ? first : "Unknown";
  }
  function label(name, version) { return version ? name + " " + version : name; }
  // From a result document: the declared name wins when a future schema carries one, then the first word of build_info.
  function ofDoc(d) {
    var e = (d && d.engine) || {};
    var info = e.build_info || (d && d.build_info) || "";
    var name = typeof e.name === "string" && e.name ? e.name : nameOf(info);
    return e.version ? label(name, e.version) : String(info || name);
  }
  var api = { nameOf: nameOf, label: label, ofDoc: ofDoc };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.BenchEngine = api;
})(typeof self !== "undefined" ? self : this);
