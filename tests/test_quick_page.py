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
    def test_a_size_chart_is_split_in_two_scales(self):
        def part(groups, kind="size"):
            m = {"def": {"kind": kind}, "groups": groups,
                 "rows": [{"cells": [{"value": {"median": 10 * (i + 1) ** 3, "max": None}} for i, _ in enumerate(groups)]}]}
            return call("Q.chartParts(m)", m=m)
        two = part(["chat", "medium", "long", "xlong"])
        self.assertEqual([(p["title"], p["idx"]) for p in two], [("Short prompts", [0]), ("Medium and long prompts", [1, 2, 3])])
        self.assertEqual([p["max"] for p in two], [10, 640])          # each part has its own scale
        self.assertEqual(len(part(["medium", "long"])), 1)                                     # nothing on the short side: one chart as before
        self.assertEqual(len(part(["chat"])), 1)
        self.assertEqual(len(part(["clients-2", "clients-4"], "clients")), 1)                  # only size measurements are split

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

    def test_selection_order_limit_and_local_ids_stay_out_of_the_link(self):
        t = lambda sel, id_, on: call("Q.toggleSelection(sel, id, on)", sel=sel, id=id_, on=on)
        self.assertEqual(t([], "a", True), {"sel": ["a"], "refused": False})
        self.assertEqual(t(["a", "b"], "c", True)["sel"], ["a", "b", "c"])           # the order of selection is kept: the first is the baseline
        self.assertEqual(t(["a", "b", "c"], "d", True), {"sel": ["a", "b", "c"], "refused": True})
        self.assertEqual(t(["a", "b", "c"], "b", False)["sel"], ["a", "c"])
        self.assertEqual(call("Q.publishedIds(sel)", sel=[IDS[0], "local:1", IDS[1]]), IDS[:2])
        s = call("Q.buildSearch({ids: ids, base: 'local:1', metric: 'decode_tps'})", ids=IDS[:2])
        self.assertNotIn("local", s)
        self.assertNotIn("base=", s)

    def test_sidebar_search_filters_label_protocol_date_and_machine(self):
        rows = [
            {"id": IDS[0], "label": "debian-5090-iq3s", "protocol": "standard-v2", "suite": "full", "date": "2026-11-15T10:00:00", "machine_id": "i7-5090"},
            {"id": IDS[1], "label": "3xv100-q6", "protocol": "standard-v1", "date": "2026-10-21T10:00:00", "machine_id": "xeon-v100"},
        ]
        f = lambda q: call("Q.filterEntries(rows.map(Q.entryOfRow), q).map(e => e.label)", rows=rows, q=q)
        self.assertEqual(f(""), ["debian-5090-iq3s", "3xv100-q6"])
        self.assertEqual(f("5090"), ["debian-5090-iq3s"])
        self.assertEqual(f("STANDARD-V1"), ["3xv100-q6"])
        self.assertEqual(f("2026-10-21"), ["3xv100-q6"])
        self.assertEqual(f("xeon v100"), ["3xv100-q6"])
        self.assertEqual(f("nothing like this"), [])

    def test_list_is_newest_first_with_local_and_yours_on_top(self):
        rows = [
            {"id": IDS[0], "label": "old-other", "protocol": "standard-v1", "date": "2026-10-01T10:00:00", "by": "alice"},
            {"id": IDS[1], "label": "new-other", "protocol": "standard-v1", "date": "2026-11-20T10:00:00", "by": "bob"},
            {"id": IDS[2], "label": "my-old", "protocol": "standard-v1", "date": "2026-10-05T10:00:00", "by": "Breno"},
            {"id": "results/x.result.json", "label": "my-new", "protocol": "standard-v1", "date": "2026-11-02T10:00:00", "by": "breno"},
        ]
        order = lambda me: call("Q.sortEntries(rows.map(Q.entryOfRow), me).map(e => e.label)", rows=rows, me=me)
        self.assertEqual(order(""), ["new-other", "my-new", "my-old", "old-other"])
        self.assertEqual(order("BRENO"), ["my-new", "my-old", "new-other", "old-other"])
        self.assertEqual(call("Q.sortEntries([Q.entryOfRow(rows[1]), Object.assign(Q.entryOfRow(rows[0]), {local: true})], '').map(e => e.label)", rows=rows), ["old-other", "new-other"])

    def test_finder_filters_are_exact_and_combine(self):
        rows = [
            {"id": IDS[0], "label": "a", "protocol": "standard-v2", "suite": "full", "date": "2026-11-15T10:00:00", "by": "ann", "gpu": "RTX 5090", "model": "M1", "quant": "IQ3_S", "engine": "0.1.60"},
            {"id": IDS[1], "label": "b", "protocol": "standard-v1", "date": "2026-10-21T10:00:00", "by": "bob", "gpu": "RTX 4090", "model": "M1", "quant": "Q6", "engine": "0.1.48"},
            {"id": IDS[2], "label": "c", "protocol": "standard-v2", "suite": "quick", "date": "2026-10-30T10:00:00", "by": "ann", "gpu": "RTX 4090", "model": "M2", "quant": "IQ3_S", "engine": "0.1.60"},
        ]
        f = lambda flt, q="", me="": call("Q.filterEntries(rows.map(Q.entryOfRow), q, flt, me).map(e => e.label)", rows=rows, flt=flt, q=q, me=me)
        self.assertEqual(f({"by": "ANN"}), ["a", "c"])
        self.assertEqual(f({"gpu": "RTX 4090"}), ["b", "c"])
        self.assertEqual(f({"protocol": "standard-v2"}), ["a", "c"])           # the suite does not matter for the protocol filter
        self.assertEqual(f({"quant": "IQ3_S", "gpu": "RTX 4090"}), ["c"])
        self.assertEqual(f({"from": "2026-10-25", "to": "2026-11-15"}), ["a", "c"])      # both ends included
        self.assertEqual(f({"mine": True}, me="bob"), ["b"])
        self.assertEqual(f({"mine": True}), [])                                  # no name, no local file: nothing is yours
        self.assertEqual(f({"engine": "0.1.60"}, q="M2"), ["c"])
        self.assertEqual(call("Q.facet(rows.map(Q.entryOfRow), 'gpu')", rows=rows), [{"value": "RTX 4090", "count": 2}, {"value": "RTX 5090", "count": 1}])

    def test_by_name_is_part_of_the_link(self):
        s = f"?ids={IDS[0]}&by=brenoperucchi"
        self.assertEqual(call("Q.parseParams(s).by", s=s), "brenoperucchi")
        self.assertEqual(call("Q.buildSearch(Q.parseParams(s))", s=s), s)

    def test_chart_scale_is_proportional_from_zero(self):
        sc = call("(() => { const s = Q.chartScale(87, 300); return {top: s.top, ticks: s.ticks, h: [0, 25, 50, 100].map(s.height)}; })()")
        self.assertEqual(sc["ticks"][0], 0)
        self.assertEqual(sc["ticks"][-1], sc["top"])
        self.assertGreaterEqual(len(sc["ticks"]), 4)
        self.assertEqual(sc["h"][0], 0)
        self.assertAlmostEqual(sc["h"][2], 2 * sc["h"][1])
        self.assertAlmostEqual(sc["h"][3], 300 * 100 / sc["top"])

    def test_inspect_local_accepts_a_valid_file_and_names_the_first_problem_of_a_bad_one(self):
        gate = "(doc) => (doc.sizes ? [] : ['sizes is missing', 'another'])"
        run = lambda name, text, known=(): node(f"const Q = require({json.dumps(LOGIC)}); const gate = {gate}; console.log(JSON.stringify(Q.inspectLocal({json.dumps(name)}, {json.dumps(text)}, gate, null, {json.dumps(list(known))})));")
        good = run("a.result.json", json.dumps({"sizes": {}, "validity": {"status": "warnings"}}))
        self.assertEqual((good["ok"], good["status"]), (True, "warnings"))
        self.assertEqual(run("a.result.json", "{}")["problem"], "sizes is missing")
        self.assertEqual(run("a.txt", "{}")["problem"], "the name does not end in .json")
        self.assertEqual(run("a.json", "not json")["problem"], "this is not valid JSON")
        self.assertEqual(run("a.json", "[1]")["problem"], "the file is not a result object")
        same = json.dumps({"sizes": {}})
        self.assertEqual(run("b.json", same, [same])["problem"], "this file is already loaded")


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
        self.assertEqual(len(out["bars"]), 3 * sizes)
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
        self.assertGreater(len(out["bars"]), 0)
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
        toggled = self.render(files, f"?ids={IDS[0]},{IDS[1]}", steps=[["shared", False]])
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
        out = self.render({}, "?ids=" + IDS[0])                      # file missing on the site
        self.assertIn("could not be loaded", out["text"]["subtitle"])

    def test_theme_is_dark_by_default_saved_by_the_button_and_overridden_by_the_url(self):
        f = {IDS[0]: trim(real(V2))}
        self.assertEqual(self.render(f, f"?ids={IDS[0]}")["theme"], "dark")                  # nothing saved: dark
        self.assertEqual(self.render(f, f"?ids={IDS[0]}", stored="light")["theme"], "light")   # the saved choice
        out = self.render(f, f"?ids={IDS[0]}&theme=light", stored="dark")
        self.assertEqual((out["theme"], out["stored"]), ("light", "dark"))                   # the address wins and is not saved
        self.assertNotIn("theme=", self.render(f, f"?ids={IDS[0]}")["url"])
        out = self.render(f, f"?ids={IDS[0]}", toggle=True)                                  # the button saves, the address stays clean
        self.assertEqual((out["theme"], out["stored"]), ("light", "light"))
        self.assertNotIn("theme=", out["url"] or "")
        out = self.render(f, f"?ids={IDS[0]}&theme=dark", toggle=True)                       # a theme already in the address follows the button
        self.assertEqual((out["theme"], out["stored"]), ("light", "light"))
        self.assertTrue(out["url"].endswith("&theme=light"), out["url"])
        html = (ROOT / "docs" / "index.html").read_text()
        self.assertLess(html.index('src="theme.js"'), html.index('href="style.css"'))         # applied before the page paints
        for src in ("quick.js", "quick-logic.js"):
            self.assertNotIn("localStorage", (ROOT / "docs" / src).read_text())

    def test_the_saved_choice_reaches_the_next_page(self):
        f = {IDS[0]: trim(real(V2))}
        saved = self.render(f, f"?ids={IDS[0]}", toggle=True)["stored"]                      # choose light on the Quick view
        self.assertEqual(saved, "light")
        cfg = {"search": "", "files": {}, "dark": True, "toggle": False, "stored": saved}
        r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "render_decide.mjs"), str(ROOT / "docs"), json.dumps(cfg)], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout)["theme"], "light")                             # the A/B page opens in light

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

    def test_chart_bars_are_proportional_and_the_tallest_reaches_the_top_tick(self):
        out = self.render({IDS[0]: trim(real(V2)), IDS[1]: trim(real(V2B))}, f"?ids={IDS[0]},{IDS[1]}&metric=decode_tps")
        bars = out["bars"]
        self.assertTrue(bars)
        base_y = max(b["y"] + b["h"] for b in bars)                              # every bar stands on the same zero line
        for b in bars:
            self.assertAlmostEqual(b["y"] + b["h"], base_y, places=6)
        k = bars[0]["h"] / bars[0]["value"]
        for b in bars:
            self.assertAlmostEqual(b["h"] / b["value"], k, places=6)             # height is proportional to the value
        top_tick = max(out["ticks"], key=lambda t: t["value"])
        self.assertEqual(out["ticks"][0]["value"], 0)
        self.assertAlmostEqual(out["ticks"][0]["y"], base_y, places=6)
        tallest = min(bars, key=lambda b: b["y"])
        self.assertLessEqual(top_tick["y"], tallest["y"])
        self.assertLess(tallest["y"] - top_tick["y"], 0.35 * (base_y - top_tick["y"]))   # the top tick is the next round number above the tallest bar
        self.assertEqual(out["unit"], "tok/s")
        self.assertGreaterEqual(len(out["ticks"]), 4)

    def test_the_bar_class_is_not_the_dashboard_inline_bar(self):
        css = (ROOT / "docs" / "style.css").read_text()
        self.assertIn(".bar { display: inline-block; height: 8px;", css)           # the dashboard rule that flattened the old bars
        self.assertIn("qbar", (ROOT / "docs" / "quick.js").read_text())
        self.assertNotIn('"bar b', (ROOT / "docs" / "quick.js").read_text())

    def test_the_list_comes_from_data_json_and_ticking_writes_only_published_ids(self):
        index = [{"id": IDS[0], "label": "first", "protocol": "standard-v1", "date": "2026-10-12T09:00:00", "machine_id": "box-a"},
                 {"id": IDS[1], "label": "second", "protocol": "standard-v2", "suite": "full", "date": "2026-10-21T09:00:00", "machine_id": "box-b"}]
        files = {IDS[0]: trim(real(V1)), IDS[1]: trim(real(V2))}
        out = self.render(files, "", index=index)
        self.assertEqual([e["id"] for e in out["list"]], [IDS[1], IDS[0]])               # newest first, whatever the order of data.json
        self.assertIn("standard-v2 · full", out["listText"])
        self.assertIn("box-b", out["listText"])
        self.assertEqual(out["text"]["sel-count"], "0/3 selected")
        out = self.render(files, "", index=index, steps=[["tick", IDS[1], True], ["tick", IDS[0], True]])
        self.assertEqual((out["url"] or "").replace("/index.html", "").split("&")[0], f"?ids={IDS[1]},{IDS[0]}")        # the order of the clicks is the order in the link
        self.assertIn(f"base={IDS[1]}", out["url"])                                  # the first selected is the baseline
        self.assertEqual(out["text"]["sel-count"], "2/3 selected")
        out = self.render(files, "", index=index, steps=[["tick", IDS[1], True], ["tick", IDS[1], False]])
        self.assertEqual((out["url"] or "").replace("/index.html", ""), "")
        self.assertTrue(out["hidden"]["chart-panel"])

    def test_the_sidebar_is_newest_first_yours_on_top_and_ticked_ones_lead(self):
        index = [{"id": IDS[0], "label": "old", "protocol": "standard-v1", "date": "2026-10-01", "machine_id": "m", "by": "ann"},
                 {"id": IDS[1], "label": "new", "protocol": "standard-v1", "date": "2026-11-01", "machine_id": "m", "by": "bob"},
                 {"id": IDS[2], "label": "mid", "protocol": "standard-v1", "date": "2026-10-15", "machine_id": "m", "by": "carol"}]
        files = self.files3()
        out = self.render(files, "", index=index)
        self.assertEqual([e["id"] for e in out["list"]][:3], [IDS[1], IDS[2], IDS[0]])
        out = self.render(files, "?by=Ann", index=index)
        self.assertEqual([e["id"] for e in out["list"]][:3], [IDS[0], IDS[1], IDS[2]])
        self.assertIn("yours", out["listText"])
        self.assertIn("by bob", out["listText"])                                      # the contributor is named on every row
        self.assertEqual((out["url"] or "").replace("/index.html", ""), "?by=Ann")
        out = self.render(files, "", index=index, steps=[["tick", IDS[1], False], ["tick", IDS[2], False], ["tick", IDS[0], False], ["tick", IDS[0], True]])     # a ticked result never sits below the others
        self.assertEqual([e["id"] for e in out["list"]][0], IDS[0])

    def test_the_finder_filters_and_ticks_the_same_selection(self):
        index = [{"id": IDS[0], "label": "alpha", "protocol": "standard-v1", "date": "2026-10-01", "machine_id": "m", "gpu": "RTX 5090", "by": "ann"},
                 {"id": IDS[1], "label": "beta", "protocol": "standard-v2", "suite": "full", "date": "2026-11-01", "machine_id": "m", "gpu": "RTX 4090", "by": "bob"}]
        files = self.files3()
        out = self.render(files, "", index=index, steps=[["open_finder"], ["finder", "f-gpu", "RTX 4090"]])
        self.assertEqual([e["id"] for e in out["finderList"]], [IDS[1]])
        self.assertIn("1 of 2 results", out["text"]["finder-count"])
        self.assertTrue(out["finderOpen"])
        self.assertEqual([e["id"] for e in out["list"]], [IDS[1], IDS[0]])                    # the sidebar has its own search and is not narrowed by the finder
        out = self.render(files, "", index=index, steps=[["open_finder"], ["finder", "f-me", "bob"], ["finder", "f-mine", True], ["tick_finder", IDS[1], True]])
        self.assertEqual([e["id"] for e in out["finderList"]], [IDS[1]])
        self.assertIn(f"ids={IDS[1]}", out["url"])
        self.assertIn("by=bob", out["url"])
        self.assertEqual(out["text"]["sel-count"], "1/3 selected")
        out = self.render(files, "", index=index, steps=[["open_finder"], ["finder", "f-search", "zzz"]])
        self.assertEqual(out["finderList"], [])
        self.assertIn("No result matches these filters", out["text"]["finder-list"])
        out = self.render(files, "", index=index, steps=[["open_finder"], ["finder", "f-gpu", "RTX 4090"], ["reset_finder"]])
        self.assertEqual(len(out["finderList"]), 2)
        out = self.render(files, "", index=index, steps=[["open_finder"], ["close_finder"]])
        self.assertFalse(out["finderOpen"])

    def row(self, i, label, protocol, date, by="", suite=None, status="ok"):
        return {"id": IDS[i] if i < 3 else f"results/{label}.result.json", "label": label, "protocol": protocol, "suite": suite, "date": date, "machine_id": "m", "by": by or None, "status": status}

    def test_it_opens_with_the_three_newest_of_the_most_complete_protocol(self):
        index = [self.row(0, "v1-new", "standard-v1", "2026-11-30"), self.row(1, "full-a", "standard-v2", "2026-11-01", suite="full"),
                 self.row(2, "full-b", "standard-v2", "2026-10-20", suite="full"), self.row(3, "full-c", "standard-v2", "2026-10-10", suite="full"),
                 self.row(4, "full-old", "standard-v2", "2026-09-01", suite="full"), self.row(5, "quick-new", "standard-v2", "2026-11-29", suite="quick")]
        files = {r["id"]: trim(real(V2)) for r in index}
        out = self.render(files, "", index=index)
        self.assertEqual([e["id"] for e in out["list"] if e["checked"]], [IDS[1], IDS[2], "results/full-c.result.json"])
        self.assertEqual(out["text"]["sel-count"], "3/3 selected")
        self.assertIn("3 newest standard-v2 · full", out["text"]["default-note"])
        self.assertIn(out["url"], (None, "/index.html"))                       # the address is not written for a pick the page made
        self.assertFalse(out["hidden"]["chart-panel"])

    def test_it_does_not_pick_when_no_protocol_has_three_or_the_address_names_results(self):
        index = [self.row(0, "a", "standard-v1", "2026-11-01"), self.row(1, "b", "standard-v2", "2026-11-02", suite="full")]
        self.assertEqual(self.render(self.files3(), "", index=index)["text"]["sel-count"], "0/3 selected")
        index = [self.row(i, n, "standard-v2", d, suite="full") for i, n, d in ((0, "a", "2026-11-01"), (1, "b", "2026-11-02"), (2, "c", "2026-11-03"))]
        out = self.render(self.files3(), f"?ids={IDS[0]}", index=index)
        self.assertEqual([e["id"] for e in out["list"] if e["checked"]], [IDS[0]])
        self.assertEqual(out["text"]["default-note"], "")

    def test_a_failed_run_is_never_picked_and_by_name_picks_only_their_own(self):
        index = [self.row(0, "bad", "standard-v2", "2026-11-30", suite="full", status="failed"), self.row(1, "a", "standard-v2", "2026-11-03", suite="full"),
                 self.row(2, "b", "standard-v2", "2026-11-02", suite="full"), self.row(3, "c", "standard-v2", "2026-11-01", suite="full")]
        out = self.render({r["id"]: trim(real(V2)) for r in index}, "", index=index)
        self.assertNotIn(IDS[0], [e["id"] for e in out["list"] if e["checked"]])
        index = [self.row(0, "x", "standard-v1", "2026-11-30", by="Ann"), self.row(1, "y", "standard-v2", "2026-11-20", by="ann", suite="full"), self.row(2, "z", "standard-v2", "2026-11-25", by="bob", suite="full")]
        out = self.render(self.files3(), "?by=ANN", index=index)
        self.assertEqual([e["id"] for e in out["list"] if e["checked"]], [IDS[0], IDS[1]])      # only theirs, even with fewer than three
        self.assertIn("Showing your 2 newest", out["text"]["default-note"])
        self.assertEqual((out["url"] or "").replace("/index.html", ""), "?by=ANN")
        out = self.render(self.files3(), "?by=nobody", index=index)
        self.assertEqual(out["text"]["sel-count"], "0/3 selected")

    def test_changing_a_default_pick_makes_it_the_users_and_writes_the_link(self):
        index = [self.row(i, n, "standard-v2", d, suite="full") for i, n, d in ((0, "a", "2026-11-01"), (1, "b", "2026-11-02"), (2, "c", "2026-11-03"))]
        out = self.render(self.files3(), "", index=index, steps=[["metric", "decode_tps"]])
        self.assertIn("metric=decode_tps", out["url"])
        self.assertIn(f"ids={IDS[2]},{IDS[1]},{IDS[0]}", out["url"])
        self.assertEqual(out["text"]["default-note"], "")
        out = self.render(self.files3(), "", index=index, steps=[["tick", IDS[2], False]])
        self.assertIn(f"ids={IDS[1]},{IDS[0]}", out["url"])

    def test_a_fourth_selection_is_refused_with_a_note(self):
        four = [f"results/x{i}.result.json" for i in range(4)]
        index = [{"id": i, "label": f"r{n}", "protocol": "standard-v2", "date": "2026-10-12", "machine_id": "m"} for n, i in enumerate(four)]
        files = {i: trim(real(V2)) for i in four}
        out = self.render(files, "", index=index, steps=[["tick", i, True] for i in four])
        self.assertEqual(out["text"]["sel-count"], "3/3 selected")
        self.assertIn("Three results at most", out["text"]["sel-note"])
        self.assertEqual([e["id"] for e in out["list"] if e["checked"]], four[:3])
        self.assertEqual((out["url"] or "").replace("/index.html", "").split("&")[0], "?ids=" + ",".join(four[:3]))

    def test_search_box_narrows_the_list(self):
        index = [{"id": IDS[0], "label": "alpha-box", "protocol": "standard-v2", "date": "2026-10-12", "machine_id": "m"},
                 {"id": IDS[1], "label": "beta-box", "protocol": "standard-v2", "date": "2026-10-12", "machine_id": "m"}]
        out = self.render({}, "", index=index, steps=[["search", "beta"]])
        self.assertEqual([e["id"] for e in out["list"]], [IDS[1]])
        out = self.render({}, "", index=index, steps=[["search", "zzz"]])
        self.assertEqual(out["list"], [])
        self.assertIn("No result matches", out["listText"])

    def local_file(self, name="mine.result.json", label=None):
        d = real(V2B)
        if label:
            d["label"] = label
        return {"name": name, "text": json.dumps(d)}

    def test_a_valid_local_file_is_listed_marked_selectable_and_never_in_the_link(self):
        out = self.render({IDS[0]: trim(real(V2))}, f"?ids={IDS[0]}", steps=[["load", [self.local_file()]]])
        self.assertIn("mine.result.json ok", out["text"]["file-status"])
        local = [e for e in out["list"] if e["id"].startswith("local:")]
        self.assertEqual(len(local), 1)
        self.assertIn("this browser only", out["listText"])
        out = self.render({IDS[0]: trim(real(V2))}, f"?ids={IDS[0]}", steps=[["load", [self.local_file()]], ["tick", "local:1", True]])
        self.assertEqual(out["text"]["sel-count"], "2/3 selected")
        self.assertEqual((out["url"] or "").replace("/index.html", "").split("&")[0], f"?ids={IDS[0]}")                  # only the published id is written
        self.assertNotIn("local", out["url"])
        self.assertIn("Local files are not part of the link", out["text"]["local-note"])
        self.assertFalse(out["hidden"]["local-note"])
        self.assertGreater(len(out["bars"]), 0)
        self.assertIn("this browser only", out["text"]["cards"])
        out = self.render({IDS[0]: trim(real(V2))}, f"?ids={IDS[0]}", steps=[["load", [self.local_file()]], ["tick", "local:1", True], ["base", "local:1"]])
        self.assertNotIn("base=", out["url"])
        self.assertNotIn("local", out["url"])

    def test_local_file_only_selection_leaves_the_link_without_ids(self):
        out = self.render({}, "", steps=[["load", [self.local_file()]], ["tick", "local:1", True]])
        self.assertNotIn("ids=", out["url"] or "")
        self.assertGreater(len(out["bars"]), 0)
        self.assertFalse(out["hidden"]["chart-panel"])

    def test_invalid_local_files_are_refused_with_a_reason(self):
        bad = json.loads(self.local_file()["text"])
        del bad["protocol"]
        files = [{"name": "broken.result.json", "text": json.dumps(bad)}, {"name": "notes.txt", "text": "hello"}, {"name": "x.json", "text": "{oops"}]
        out = self.render({}, "", steps=[["load", files]])
        status = out["text"]["file-status"]
        self.assertEqual(status.count("failed:"), 3)
        self.assertIn("the name does not end in .json", status)
        self.assertIn("this is not valid JSON", status)
        self.assertEqual([e for e in out["list"] if e["id"].startswith("local:")], [])

    def test_the_same_local_file_twice_is_an_inline_error(self):
        f = self.local_file()
        out = self.render({}, "", steps=[["load", [f]], ["load", [f]]])
        self.assertIn("this file is already loaded", out["text"]["file-status"])
        self.assertEqual(len([e for e in out["list"] if e["id"].startswith("local:")]), 1)
        out = self.render({}, "", steps=[["drop", [f, f]]])
        self.assertIn("this file is already loaded", out["text"]["file-status"])

    def test_local_files_count_toward_the_limit_of_three(self):
        files = [self.local_file(f"f{i}.result.json", label=f"mine-{i}") for i in range(4)]
        out = self.render({}, "", steps=[["load", files]] + [["tick", f"local:{i}", True] for i in range(1, 5)])
        self.assertEqual(out["text"]["sel-count"], "3/3 selected")
        self.assertIn("Three results at most", out["text"]["sel-note"])

    def test_a_hostile_local_label_is_text_everywhere(self):
        f = self.local_file(label="<script>alert(1)</script>")
        out = self.render({}, "", steps=[["load", [f]], ["tick", "local:1", True]])
        self.assertIn("<script>alert(1)</script>", out["listText"])
        self.assertIn("<script>alert(1)</script>", out["text"]["cards"])
        self.assertIn("<script>alert(1)</script>", out["text"]["legend"])
        self.assertTrue(any("<script>" in t for t in out["titles"]))
        hostile_name = {"name": "<img src=x onerror=alert(1)>.json", "text": "nope"}
        out = self.render({}, "", steps=[["load", [hostile_name]]])
        self.assertIn("<img src=x onerror=alert(1)>.json", out["text"]["file-status"])
        for f_ in ("quick.js", "quick-logic.js"):
            src = (ROOT / "docs" / f_).read_text()
            for bad in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "localStorage", "sessionStorage"):
                self.assertNotIn(bad, src)
        self.assertNotIn("XMLHttpRequest", (ROOT / "docs" / "quick.js").read_text())

    def test_links_and_credit(self):
        html = (ROOT / "docs" / "index.html").read_text()
        self.assertIn("Idea and first version by dshein-alt (issue 32); this page is a rewrite on the site's own data.", html)
        self.assertIn('id="quick-go"', (ROOT / "docs" / "dashboard.html").read_text())
        self.assertIn("index.html?ids=", (ROOT / "docs" / "app.js").read_text())
        for page in ("compare", "decide", "result", "contributors"):
            self.assertIn('href="index.html"', (ROOT / "docs" / f"{page}.html").read_text(), page)


if __name__ == "__main__":
    unittest.main()
