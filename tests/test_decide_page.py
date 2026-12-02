"""The A/B decision page: verdict logic (docs/decide-logic.js) on synthetic v3 results, URL as state, and a rendered smoke run."""
import copy
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
LOGIC = str(ROOT / "docs" / "decide-logic.js")


def node(js: str):
    r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def call(expr: str, **data):
    """Evaluate a JS expression with D (the logic module) and each keyword as a JSON variable."""
    pre = "".join(f"const {k} = {json.dumps(v)};" for k, v in data.items())
    return node(f"const D = require({json.dumps(LOGIC)});{pre}console.log(JSON.stringify({expr}));")


def stat(m):
    return {"median": m, "min": m, "max": m}


def result(decode=120.0, found=9, mfc=(104, 120), gold=(9, 10), source="engine", machine="m1", model="Qwen3-8B"):
    d = {
        "label": "r", "model": {"family": model, "quant": "Q4"}, "engine": {"version": "0.1.70"}, "config": {"config_id": "cfg"},
        "machine": {"machine_id": machine, "gpus": [{"name": "RTX 5090"}]},
        "protocol": {"id": "standard-v3", "suite": "decide", "skipped": [], "speed_source": source},
        "sizes": {s: {"prompt_tps": stat(1000.0), "decode_tps": stat(decode), "ttft_ms": stat(200.0)} for s in ("chat", "medium", "long")},
        "needle": {"seeds": 3, "codes": 9, "found": found, "target_tokens": 100000, "prompt_tokens": stat(99000), "ttft_ms": stat(5000), "wall_ms": stat(7000)},
        "quality": {"n": gold[1] + mfc[1], "n_cases": 20, "right": gold[0] + mfc[0],
                    "instruments": {"goldset": {"n": gold[1], "right": gold[0], "cases": 10, "unit": "case"}, "mfc": {"n": mfc[1], "right": mfc[0], "cases": 10, "unit": "question"}}, "failed": ["q001", "q002"]},
    }
    return d


def skip(d, block, reason="x"):
    d = copy.deepcopy(d)
    d.pop(block, None)
    d["protocol"]["skipped"].append({"block": block, "reason": reason})
    return d


@unittest.skipUnless(NODE, "node is not installed")
class DecideLogic(unittest.TestCase):
    def decide(self, a, b, floor=100, x=5):
        return call("D.decide(a, b, {floor: floor, x: x})", a=a, b=b, floor=floor, x=x)

    def speed(self, r, size, key):
        return {(s["size"], s["key"]): s for s in r["speed"]}[(size, key)]

    def test_both_pass(self):
        r = self.decide(result(), result())
        self.assertTrue(r["pass"], r["fails"])
        self.assertEqual(r["fails"], [])
        self.assertEqual(r["warnings"], [])
        self.assertTrue(all(row["verdict"] == "within noise" for row in r["speed"]))

    def test_tie_is_reported_as_tie_never_a_win(self):
        r = self.decide(result(gold=(9, 10)), result(gold=(8, 10)))
        self.assertEqual({x["label"]: x["verdict"] for x in r["quality"]["rows"]}["goldset"], "tie")
        self.assertTrue(any("tie, not a win" in n for n in r["notes"]))
        self.assertTrue(r["pass"])

    def test_floor_fail_and_floor_edge(self):
        r = self.decide(result(), result(decode=99.9))
        self.assertFalse(r["pass"])
        self.assertTrue(any("floor" in f for f in r["fails"]))
        self.assertTrue(self.decide(result(), result(decode=100.0))["pass"])             # at the floor is ok
        self.assertTrue(self.decide(result(), result(decode=80.0), floor=50)["pass"])    # the floor comes from the parameter

    def test_needle_eight_of_nine_fails(self):
        r = self.decide(result(), result(found=8))
        self.assertFalse(r["pass"])
        self.assertTrue(any("8 of 9" in f for f in r["fails"]))
        self.assertFalse(r["needle"]["b"]["pass"])
        self.assertTrue(r["needle"]["a"]["pass"])

    def test_quality_worse_better_and_instrument_rows(self):
        r = self.decide(result(gold=(10, 10), mfc=(115, 120)), result(gold=(3, 10), mfc=(60, 120)))
        rows = {x["label"]: x for x in r["quality"]["rows"]}
        self.assertEqual(sorted(rows), ["goldset", "mfc"])                                   # per instrument only, no Total row
        self.assertEqual((rows["goldset"]["verdict"], rows["mfc"]["verdict"]), ("worse", "worse"))
        self.assertTrue(rows["mfc"]["beyondX"])
        self.assertFalse(r["pass"])
        r = self.decide(result(gold=(3, 10), mfc=(60, 120)), result(gold=(10, 10), mfc=(115, 120)))
        self.assertEqual({x["verdict"] for x in r["quality"]["rows"]}, {"better"})
        self.assertTrue(r["pass"])

    def test_wilson_uses_each_instruments_own_n(self):
        r = self.decide(result(mfc=(104, 120)), result(mfc=(104, 120)))
        row = {x["label"]: x for x in r["quality"]["rows"]}["mfc"]
        w = call("D.wilson(right, n)", right=104, n=120)
        self.assertEqual((row["an"], row["aright"], row["a"]["lo"]), (120, 104, w["lo"]))
        self.assertEqual((row["acases"], row["aunit"]), (10, "question"))
        gold = {x["label"]: x for x in r["quality"]["rows"]}["goldset"]
        self.assertEqual((gold["an"], gold["acases"], gold["aunit"]), (10, 10, "case"))

    def test_the_mean_of_instruments_is_a_plain_average_outside_every_verdict(self):
        r = self.decide(result(gold=(9, 10), mfc=(60, 120)), result(gold=(10, 10), mfc=(120, 120)))
        self.assertAlmostEqual(r["quality"]["mean"]["a"], (0.9 + 0.5) / 2)                  # not 69 / 130
        self.assertAlmostEqual(r["quality"]["mean"]["b"], 1.0)
        self.assertNotIn("mean", {x["label"].lower() for x in r["quality"]["rows"]})
        self.assertNotIn("Total", {x["label"] for x in r["quality"]["rows"]})
        # a mean that would look worse never fails b when every instrument row is a tie or better
        r = self.decide(result(gold=(10, 10), mfc=(110, 120)), result(gold=(9, 10), mfc=(114, 120)))
        self.assertTrue(r["pass"])

    def test_wilson_interval(self):
        w = call("D.wilson(right, n)", right=20, n=30)
        self.assertAlmostEqual(w["rate"], 20 / 30)
        self.assertAlmostEqual(w["lo"], 0.4878, places=3)
        self.assertAlmostEqual(w["hi"], 0.8077, places=3)
        self.assertIsNone(call("D.wilson(0, 0)"))
        self.assertEqual(call("D.wilson(n, n)", n=10)["hi"], 1)

    def test_speed_verdicts_use_the_dashboard_bands(self):
        a = result()
        r = self.decide(a, result(decode=120.0 * 1.2))                      # +20% decode: past 10%
        self.assertEqual(self.speed(r, "long", "decode_tps")["verdict"], "faster")
        self.assertEqual(self.speed(r, "long", "prompt_tps")["verdict"], "within noise")
        r = self.decide(a, result(decode=120.0 * 1.1))                      # exactly +10%: on the band, still noise
        self.assertEqual(self.speed(r, "long", "decode_tps")["verdict"], "within noise")
        b = result()
        b["sizes"]["chat"]["ttft_ms"] = stat(400.0)                         # first token twice as long: slower
        self.assertEqual(self.speed(self.decide(a, b), "chat", "ttft_ms")["verdict"], "slower")
        self.assertEqual(call("[D.BAND.prompt, D.BAND.decode]"), [5, 10])

    def test_stream_and_identity_warnings(self):
        text = " ".join(self.decide(result(source="engine"), result(source="stream"))["warnings"])
        self.assertIn("different speed sources", text)
        self.assertIn("not comparable with engine timings", text)
        self.assertIn("not comparable with engine timings", " ".join(self.decide(result(source="stream"), result(source="stream"))["warnings"]))
        text = " ".join(self.decide(result(), result(machine="m2", model="Other"))["warnings"])
        self.assertIn("model differs", text)
        self.assertIn("machine differs", text)

    def test_skipped_blocks(self):
        r = self.decide(result(), skip(result(), "needle", "context_too_small"))
        self.assertFalse(r["pass"])
        self.assertTrue(r["needle"]["b"]["skipped"])
        self.assertEqual(r["needle"]["b"]["reason"], "context_too_small")
        self.assertTrue(any("skipped" in f for f in r["fails"]))
        r = self.decide(result(), skip(result(), "quality", "quality_result_missing"))
        self.assertEqual(r["quality"]["rows"], [])
        self.assertTrue(r["quality"]["bSkipped"])
        self.assertTrue(any("Quality not measured" in n for n in r["notes"]))
        self.assertTrue(r["pass"])                                          # nothing measured is nothing worse
        self.assertTrue(self.decide(skip(result(), "quality"), result(gold=(1, 10)))["quality"]["aSkipped"])

    def test_ids_are_validated(self):
        good = "results/2026-10-11-x.result.json"
        self.assertTrue(call("D.validId(i)", i=good))
        for bad in ["../results/x.result.json", "results/../secret.result.json", "results/x.json", "http://evil/results/x.result.json",
                    "/results/x.result.json", "results/x.result.json?q=1", "", "results/a b.result.json"]:
            self.assertFalse(call("D.validId(i)", i=bad), bad)
        p = call("D.parseParams(s)", s=f"?a={good}&b=../x.result.json")
        self.assertEqual(p["a"], good)
        self.assertEqual(p["b"], "")
        self.assertEqual(len(p["errors"]), 1)

    def test_url_params_parsed_and_written_back(self):
        p = call("D.parseParams(s)", s="?a=results/a.result.json&b=results/b.result.json&floor=80&x=2.5")
        self.assertEqual((p["floor"], p["x"]), (80, 2.5))
        d = call("D.parseParams(s)", s="?a=results/a.result.json")
        self.assertEqual((d["floor"], d["x"]), (100, 5))
        self.assertEqual(call("D.parseParams(s).floor", s="?floor=abc"), 100)
        self.assertEqual(call("D.parseParams(s).floor", s="?floor=-3"), 100)
        self.assertEqual(call("D.parseParams(s).x", s="?x=0"), 0)
        url = call("D.buildSearch(p)", p=p)
        self.assertEqual(url, "?a=results/a.result.json&b=results/b.result.json&floor=80&x=2.5")
        self.assertEqual(call("D.parseParams(u)", u=url), p)                  # round trip


@unittest.skipUnless(NODE, "node is not installed")
class RenderedDecidePage(unittest.TestCase):
    A, B = "results/a.result.json", "results/b.result.json"

    def render(self, a, b, search=None, change=None):
        cfg = {"search": search if search is not None else f"?a={self.A}&b={self.B}", "files": {self.A: a, self.B: b}}
        if change:
            cfg["change"] = change
        r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "render_decide.mjs"), str(ROOT / "docs"), json.dumps(cfg)], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)
        return json.loads(r.stdout)

    def test_page_draws_verdict_and_writes_defaults_to_the_url(self):
        out = self.render(result(), result())
        self.assertIn("b passes", out["text"]["verdict"])
        self.assertEqual(out["url"], f"/decide.html?a={self.A}&b={self.B}&floor=100&x=5")
        self.assertEqual((out["inputs"]["in-floor"], out["inputs"]["in-x"]), (100, 5))
        self.assertIn("20 to 30 cases", out["text"]["quality"])
        self.assertIn("104/120 questions (10 cases)", out["text"]["quality"])
        self.assertIn("9/10 cases (10 cases)", out["text"]["quality"])
        self.assertIn("Mean of instruments", out["text"]["quality"])
        self.assertNotIn("Total", out["text"]["quality"])
        self.assertIn("9 / 9", out["text"]["needle"])

    def test_a_pasted_url_reproduces_the_screen_and_a_change_updates_it(self):
        search = f"?a={self.A}&b={self.B}&floor=80&x=2"
        out = self.render(result(decode=90.0), result(decode=90.0), search=search)
        self.assertIn("b passes", out["text"]["verdict"])
        out = self.render(result(decode=90.0), result(decode=90.0), search=search, change=["in-floor", "95"])
        self.assertIn("b does not pass", out["text"]["verdict"])
        self.assertTrue(out["url"].endswith("floor=95&x=2"), out["url"])

    def test_invalid_id_loads_nothing(self):
        out = self.render(result(), result(), search="?a=../etc/passwd&b=" + self.B)
        self.assertTrue(out["hidden"]["verdict"])
        self.assertIn("not a valid result id", out["text"]["status"])

    def test_skipped_and_stream_show_on_the_page(self):
        out = self.render(result(source="engine"), skip(skip(result(source="stream"), "needle", "context_too_small"), "quality"))
        self.assertIn("not comparable with engine timings", out["text"]["warnings"])
        self.assertIn("skipped", out["text"]["needle"])
        self.assertIn("Quality not measured", out["text"]["quality"])

    def test_text_from_a_file_is_written_as_text(self):
        b = result()
        b["model"]["family"] = "<img src=x onerror=alert(1)>"
        out = self.render(result(), b)
        self.assertIn("<img", out["text"]["identity"])                      # kept as plain text: the page only uses textContent
        src = (ROOT / "docs" / "decide.js").read_text()
        self.assertNotIn("innerHTML", src)


if __name__ == "__main__":
    unittest.main()
