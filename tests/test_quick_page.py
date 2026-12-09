"""The quick view page: logic (docs/quick-logic.js) on small fixtures cut from real result files, URL as state, and a rendered run."""
import copy
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
LOGIC = str(ROOT / "docs" / "quick-logic.js")
V1 = "2026-10-12-ryzen9-5090-0143-1-v1-f33dcc54"
V2 = "2026-10-21-3xv100-q6-kxl-p2-01453"
V2B = "2026-10-12-ryzen9-5090-0143-1-v2-quick-8823d45f"
IDS = [f"results/{n}.result.json" for n in (V1, V2, V2B)]


def real(name):
    return json.loads((ROOT / "results" / f"{name}.result.json").read_text())


def trim(d, sizes=("chat", "medium", "long")):
    """Keep the file small: only the named sizes, the clients and the agent block as they are."""
    d = copy.deepcopy(d)
    d["runs"] = []
    d["sizes"] = {s: d["sizes"][s] for s in sizes if s in d["sizes"]}
    return d


def v3(d, source="engine"):
    d = copy.deepcopy(d)
    d["protocol"]["id"], d["protocol"]["suite"], d["protocol"]["speed_source"] = "standard-v3", "decide", source
    return d


def with_decode(d, size, median):
    d = copy.deepcopy(d)
    d["sizes"][size]["decode_tps"] = {"median": median, "min": median - 1, "max": median + 1}
    return d


def node(js):
    r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def call(expr, **data):
    pre = "".join(f"const {k} = {json.dumps(v)};" for k, v in data.items())
    return node(f"const Q = require({json.dumps(LOGIC)});{pre}console.log(JSON.stringify({expr}));")


@unittest.skipUnless(NODE, "node is not installed")
class QuickLogic(unittest.TestCase):
    def test_url_round_trip(self):
        s = f"?ids={IDS[0]},{IDS[1]}&metric=decode_tps&base={IDS[1]}&all=1&theme=dark"
        p = call("Q.parseParams(s)", s=s)
        self.assertEqual((p["ids"], p["metric"], p["base"], p["all"], p["theme"], p["errors"]), (IDS[:2], "decode_tps", IDS[1], True, "dark", []))
        self.assertEqual(call("Q.buildSearch(Q.parseParams(s))", s=s), s)
        self.assertEqual(call("Q.buildSearch(Q.parseParams(s))", s=f"?ids={IDS[0]}"), f"?ids={IDS[0]}")          # defaults are not written
        self.assertEqual(call("Q.parseParams('').theme"), "")
        self.assertEqual(call("Q.parseParams('?theme=blue').theme"), "")

    def test_invalid_id_is_kept_as_typed_and_reported(self):
        p = call("Q.parseParams(s)", s=f"?ids={IDS[0]},../etc/passwd")
        self.assertEqual(p["ids"], [IDS[0], "../etc/passwd"])
        self.assertEqual(len(p["errors"]), 1)
        self.assertIn("../etc/passwd", p["errors"][0])
        self.assertIn("../etc/passwd", call("Q.buildSearch(Q.parseParams(s))", s=f"?ids={IDS[0]},../etc/passwd"))
        p = call("Q.parseParams(s)", s="?ids=a,b,c,d")
        self.assertTrue(any("At most 3" in e for e in p["errors"]))

    def test_metric_fallback_shared_vs_all_and_base(self):
        a, b = trim(real(V2)), trim(real(V1))
        shared = call("Q.availableMetrics([a, b], false).map(m => m.key)", a=a, b=b)
        every = call("Q.availableMetrics([a, b], true).map(m => m.key)", a=a, b=b)
        self.assertIn("decode_tps", shared)
        self.assertNotIn("total_tps", shared)            # v1 has no clients block
        self.assertIn("total_tps", every)
        self.assertIn("hit_pct", every)
        self.assertEqual(call("Q.resolveMetric('nope', Q.availableMetrics([a, b], false))", a=a, b=b), "prompt_tps")
        self.assertEqual(call("Q.resolveMetric('decode_tps', Q.availableMetrics([a, b], false))", a=a, b=b), "decode_tps")
        self.assertEqual(call("Q.resolveMetric('x', [{key: 'wall_ms'}])"), "wall_ms")                 # no prompt_tps: the first available
        self.assertEqual(call("Q.resolveBase(x, ids)", x="zzz", ids=IDS[:2]), IDS[0])
        self.assertEqual(call("Q.resolveBase(x, ids)", x=IDS[1], ids=IDS[:2]), IDS[1])

    def test_delta_math_and_noise_band(self):
        d = lambda m, base, v: call("Q.delta(Q.metricDef(m), base, v, {})", m=m, base=base, v=v)
        self.assertEqual(d("decode_tps", 100, 111)["kind"], "better")
        self.assertEqual(d("decode_tps", 100, 111)["pct"], 11.0)
        self.assertEqual(d("decode_tps", 100, 110)["kind"], "noise")              # on the 10% band is noise
        self.assertEqual(d("decode_tps", 100, 95)["kind"], "noise")
        self.assertEqual(d("prompt_tps", 100, 105.04)["kind"], "noise")
        self.assertEqual(d("prompt_tps", 100, 106)["kind"], "better")
        self.assertEqual(d("ttft_ms", 100, 120)["kind"], "worse")                  # lower is better
        self.assertEqual(d("ttft_ms", 100, 80)["kind"], "better")
        self.assertEqual(d("hit_pct", 98.0, 99.5)["kind"], "noise")                # points, band 2
        self.assertEqual(d("hit_pct", 98.0, 94.0)["kind"], "worse")
        self.assertEqual(d("requests", 10, 12)["kind"], "changed")                 # no good or bad direction
        self.assertEqual(d("errors", 0, 3)["kind"], "n/a")                         # no percentage against zero
        self.assertEqual(call("Q.delta(Q.metricDef('decode_tps'), 1, 1, {isBase: true}).kind"), "baseline")

    def test_no_deltas_for_speed_when_sources_differ_but_other_measures_keep_them(self):
        e, s = v3(trim(real(V2)), "engine"), v3(trim(real(V2)), "stream")
        self.assertTrue(call("Q.mixedSources([a, b])", a=e, b=s))
        m = call("Q.model([a, b], ids, Q.metricDef('decode_tps'), ids[0])", a=e, b=s, ids=IDS[:2])
        self.assertTrue(m["mixedSource"])
        self.assertEqual({c["delta"]["kind"] for c in m["rows"][1]["cells"]}, {"not-comparable"})
        m = call("Q.model([a, b], ids, Q.metricDef('wall_ms'), ids[0])", a=e, b=s, ids=IDS[:2])
        self.assertNotIn("not-comparable", {c["delta"]["kind"] for c in m["rows"][1]["cells"]})
        self.assertEqual(call("Q.speedSource({protocol: {id: 'standard-v2'}})"), "engine")
        self.assertEqual(call("Q.speedSource({speed_source: 'stream', protocol: {speed_source: 'engine'}})"), "stream")

    def test_mixed_protocol_note(self):
        notes = call("Q.notes([a, b])", a=trim(real(V1)), b=trim(real(V2)))
        self.assertTrue(any("prompts and settings can differ" in n for n in notes))
        self.assertEqual(call("Q.notes([a, b])", a=trim(real(V2)), b=trim(real(V2B))), [])

    def test_model_groups_follow_the_measure(self):
        m = call("Q.model([a], ids, Q.metricDef('total_tps'), ids[0])", a=trim(real(V2)), ids=IDS[1:2])
        self.assertEqual(m["groups"], ["clients-2", "clients-4", "clients-8"][: len(m["groups"])])
        self.assertTrue(m["groups"])
        m = call("Q.model([a], ids, Q.metricDef('hit_pct'), ids[0])", a=trim(real(V2)), ids=IDS[1:2])
        self.assertEqual(m["groups"], ["agent"])

    def test_ticks_and_format(self):
        t = call("Q.niceTicks(87)")
        self.assertEqual(t["top"], 100)
        self.assertEqual(t["ticks"][0], 0)
        self.assertEqual(call("Q.fmt(12345.678, 1)"), "12,345.7")
        self.assertEqual(call("Q.fmt(null)"), "–")

    def test_problems_flag_failed_and_incomplete(self):
        d = trim(real(V2))
        self.assertEqual(call("Q.problems(d)", d=d), [])
        d["validity"]["status"] = "failed"
        d["protocol"]["skipped"] = [{"block": "needle", "reason": "x"}]
        out = call("Q.problems(d)", d=d)
        self.assertEqual(len(out), 2)


@unittest.skipUnless(NODE, "node is not installed")
class QuickPage(unittest.TestCase):
    def render(self, files, search, **extra):
        cfg = {"search": search, "files": files, **extra}
        r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "render_quick.mjs"), str(ROOT / "docs"), json.dumps(cfg)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def files3(self):
        return {IDS[0]: trim(real(V1)), IDS[1]: trim(real(V2)), IDS[2]: trim(real(V2B))}

    def test_three_results_draw_one_bar_each_per_size_and_the_table_matches(self):
        files = {IDS[0]: trim(real(V2)), IDS[1]: with_decode(trim(real(V2)), "chat", 1.0), IDS[2]: trim(real(V2))}
        out = self.render(files, f"?ids={','.join(IDS)}&metric=decode_tps")
        sizes = len(files[IDS[0]]["sizes"])
        self.assertEqual(out["bars"], 3 * sizes)
        self.assertEqual(out["svgLabel"][1], "img")
        self.assertIn("Decode speed", out["svgLabel"][0])
        self.assertTrue(out["svgLabel"][2].startswith("0 0 "))
        self.assertIn("decode_tps", out["url"])
        t = out["text"]["table-panel"]
        for size in files[IDS[0]]["sizes"]:
            self.assertIn(size, out["text"]["chart"])
        self.assertIn(f"{files[IDS[0]]['sizes']['chat']['decode_tps']['median']:.1f}", t)
        self.assertIn("baseline", t)
        self.assertIn("%", t)

    def test_the_delta_and_the_noise_label_reach_the_table(self):
        base = trim(real(V2))
        slow = with_decode(base, "chat", base["sizes"]["chat"]["decode_tps"]["median"] * 0.5)
        near = with_decode(base, "medium", base["sizes"]["medium"]["decode_tps"]["median"] * 1.02)
        out = self.render({IDS[0]: base, IDS[1]: slow, IDS[2]: near}, f"?ids={','.join(IDS)}&metric=decode_tps")
        self.assertIn("-50.0%", out["text"]["table-panel"])
        self.assertIn("(noise)", out["text"]["table-panel"])
        self.assertTrue(any("-50.0%" in t for t in out["titles"]))

    def test_different_speed_sources_show_a_note_and_no_deltas(self):
        a, b = v3(trim(real(V2)), "engine"), with_decode(v3(trim(real(V2)), "stream"), "chat", 5.0)
        out = self.render({IDS[0]: a, IDS[1]: b}, f"?ids={IDS[0]},{IDS[1]}&metric=decode_tps")
        self.assertIn("not comparable", out["text"]["notes"])
        self.assertNotIn("%", out["text"]["table-panel"].split("Each cell")[0])
        self.assertIn("No relative change", out["text"]["table-panel"])
        out = self.render({IDS[0]: a, IDS[1]: b}, f"?ids={IDS[0]},{IDS[1]}&metric=wall_ms")
        self.assertIn("baseline", out["text"]["table-panel"])

    def test_mixed_protocols_note_and_cards(self):
        out = self.render(self.files3(), f"?ids={','.join(IDS)}")
        self.assertIn("prompts and settings can differ", out["text"]["notes"])
        self.assertIn("standard-v1", out["text"]["cards"])
        self.assertIn("standard-v2", out["text"]["cards"])
        self.assertIn("Speed source", out["text"]["cards"])
        self.assertIn("Runner", out["text"]["details"])
        self.assertIn("Config id", out["text"]["details"])

    def test_v3_document_renders(self):
        out = self.render({IDS[0]: v3(trim(real(V2)))}, f"?ids={IDS[0]}")
        self.assertIn("standard-v3", out["text"]["cards"])
        self.assertGreater(out["bars"], 0)
        self.assertEqual(out["inputs"]["metric"], "prompt_tps")
        self.assertIn("metric=prompt_tps", out["url"])
        self.assertNotIn("base=", out["url"])                      # one result has no baseline to choose

    def test_default_metric_falls_back_and_the_address_shows_what_is_drawn(self):
        out = self.render(self.files3(), f"?ids={IDS[0]},{IDS[1]}&metric=bogus&base=nope")
        self.assertEqual(out["inputs"]["metric"], "prompt_tps")
        self.assertIn("metric=prompt_tps", out["url"])
        self.assertIn(f"base={IDS[0]}", out["url"])
        self.assertNotIn("all=", out["url"])

    def test_all_flag_adds_measurements_and_is_written_only_when_set(self):
        files = self.files3()
        shared = self.render(files, f"?ids={IDS[0]},{IDS[1]}")
        every = self.render(files, f"?ids={IDS[0]},{IDS[1]}&all=1")
        self.assertNotIn("total_tps", shared["options"])
        self.assertIn("total_tps", every["options"])
        self.assertIn("all=1", every["url"])
        toggled = self.render(files, f"?ids={IDS[0]},{IDS[1]}", changes=[["in-all", True]])
        self.assertIn("all=1", toggled["url"])

    def test_baseline_choice_lives_in_the_url(self):
        out = self.render(self.files3(), f"?ids={IDS[1]},{IDS[2]}&base={IDS[2]}&metric=decode_tps")
        self.assertEqual(out["inputs"]["base"], IDS[2])
        self.assertIn(f"base={IDS[2]}", out["url"])
        self.assertIn("(baseline)", out["text"]["legend"])

    def test_invalid_id_stays_in_the_address_and_loads_nothing(self):
        out = self.render({}, f"?ids={IDS[0]},../etc/passwd")
        self.assertIn("not a valid result id", out["text"]["status"])
        self.assertTrue(out["hidden"]["chart-panel"])
        self.assertIn("../etc/passwd", out["url"])
        self.assertEqual(out["inputs"]["ids"], f"{IDS[0]},../etc/passwd")
        out = self.render({}, "?ids=" + IDS[0])                      # file missing on the site
        self.assertIn("could not be loaded", out["text"]["subtitle"])

    def test_theme_is_light_by_default_and_follows_only_the_url(self):
        f = {IDS[0]: trim(real(V2))}
        self.assertEqual(self.render(f, f"?ids={IDS[0]}")["theme"], "light")          # the fake system is dark
        self.assertNotIn("theme=", self.render(f, f"?ids={IDS[0]}")["url"])
        self.assertEqual(self.render(f, f"?ids={IDS[0]}&theme=dark")["theme"], "dark")
        out = self.render(f, f"?ids={IDS[0]}", toggle=True)
        self.assertEqual(out["theme"], "dark")
        self.assertTrue(out["url"].endswith("&theme=dark"), out["url"])
        self.assertNotIn("theme.js", (ROOT / "docs" / "quick.html").read_text())

    def test_a_failed_result_shows_a_warning(self):
        d = trim(real(V2))
        d["validity"]["status"] = "failed"
        out = self.render({IDS[0]: d}, f"?ids={IDS[0]}")
        self.assertIn("Validity status is failed", out["text"]["cards"])

    def test_text_from_a_file_is_written_as_text(self):
        d = trim(real(V2))
        d["label"] = "<script>alert(1)</script>"
        d["model"]["family"] = "<img src=x onerror=alert(1)>"
        out = self.render({IDS[0]: d}, f"?ids={IDS[0]}")
        self.assertIn("<script>", out["text"]["cards"])             # kept as plain text
        self.assertIn("<script>", out["text"]["legend"])
        self.assertTrue(any("<script>" in t for t in out["titles"]))
        for f in ("quick.js", "quick-logic.js"):
            src = (ROOT / "docs" / f).read_text()
            self.assertNotIn("innerHTML", src)
            self.assertNotIn("insertAdjacentHTML", src)
            self.assertNotIn("outerHTML", src)

    def test_links_and_credit(self):
        html = (ROOT / "docs" / "quick.html").read_text()
        self.assertIn("Idea and first version by dshein-alt (issue 32); this page is a rewrite on the site's own data.", html)
        self.assertIn('id="quick-go"', (ROOT / "docs" / "index.html").read_text())
        self.assertIn("quick.html?ids=", (ROOT / "docs" / "app.js").read_text())
        for page in ("compare", "decide", "result", "contributors"):
            self.assertIn('href="quick.html"', (ROOT / "docs" / f"{page}.html").read_text(), page)


if __name__ == "__main__":
    unittest.main()
