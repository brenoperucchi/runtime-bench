// One theme for every page. A valid ?theme=light|dark in the address wins and is never saved; otherwise the viewer's saved choice; otherwise dark.
// The button saves the choice in this browser only (localStorage), so it holds on the next page and the next visit. Loaded in <head>, so the page paints once.
(function () {
  var KEY = "runtime-bench-theme", root = document.documentElement;
  function fromUrl() { try { var v = new URLSearchParams(location.search).get("theme"); return v === "light" || v === "dark" ? v : ""; } catch (e) { return ""; } }
  function read() { var u = fromUrl(); if (u) return u; try { return localStorage.getItem(KEY) === "light" ? "light" : "dark"; } catch (e) { return "dark"; } }
  function save(v) { try { localStorage.setItem(KEY, v); } catch (e) { /* storage blocked: the choice lasts for this page view */ } }
  root.dataset.theme = read();
  function addButton() {
    var nav = document.querySelector("nav");
    if (!nav) return;
    var b = document.createElement("button");
    b.type = "button"; b.className = "theme-toggle";
    function paint() { var dark = root.dataset.theme === "dark"; b.textContent = dark ? "Light mode" : "Dark mode"; b.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode"); }
    b.addEventListener("click", function () { var next = root.dataset.theme === "dark" ? "light" : "dark"; root.dataset.theme = next; save(next); paint(); document.dispatchEvent(new CustomEvent("themechange", { detail: next })); });
    paint(); nav.append(b);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", addButton); else addButton();
})();
