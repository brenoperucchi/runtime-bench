"""The engine advisor page: ranking logic (docs/advisor-logic.js) on small synthetic rows, URL as state, and a rendered run."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
LOGIC = str(ROOT / "docs" / "advisor-logic.js")
HARNESS = str(ROOT / "tests" / "js" / "render_advisor.mjs")


def row(engine, gpu, decode, prefill, ttft=50.0, quant="Q4", model="m", vram=32, os="Linux (Debian 13)", backend="cuda", clients=None, rid=None):
    return {
        "id": rid or f"results/{engine}-{gpu}-{decode}.result.json", "engine_name": engine, "engine_label": f"{engine} 1.0", "gpu": gpu, "gpu_count": 1,
        "quant": quant, "model": model, "vram_gb": vram, "os": os, "backend": backend, "protocol": "standard-v2", "status": "ok", "date": "2026-12-01",
        "sizes": {"long": {"decode_tps": decode, "prompt_tps": prefill, "ttft_ms": ttft}, "chat": {"ttft_ms": ttft, "decode_tps": decode}}, "clients": clients,
    }


def call(expr, **data):
    pre = "".join(f"const {k} = {json.dumps(v)};" for k, v in data.items())
    r = subprocess.run([NODE, "-e", f"const A = require({json.dumps(LOGIC)});{pre}console.log(JSON.stringify({expr}));"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def render(data, search="", change=None):
    cfg = {"search": search, "data": data}
    if change:
        cfg["change"] = change
    r = subprocess.run([NODE, HARNESS, str(ROOT / "docs"), json.dumps(cfg)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


ROWS = [
    row("Alpha", "RTX 5090", 300, 9000, 40),
    row("Alpha", "RTX 5090", 250, 8000, 60),
    row("Beta", "RTX 5090", 200, 12000, 90),
    row("Beta", "RTX 4090", 150, 5000, 70, vram=24),
    row("Gamma", "RTX 4090", 100, 2000, 30, vram=24, os="Windows 11 Pro", backend="CUDA", clients=[{"n": 2, "total_tps": 100.0}, {"n": 8, "total_tps": 260.0}]),
]


@unittest.skipUnless(NODE, "node not installed")
class AdvisorLogic(unittest.TestCase):
    def test_each_engine_once_anchored_to_its_best_result(self):
        r = call("A.advise(rows, A.parseParams('?gpu=RTX 5090'))", rows=ROWS)
        self.assertEqual([c["engine"] for c in r["cards"]], ["Alpha", "Beta"])
        self.assertEqual(r["cards"][0]["row"]["sizes"]["long"]["decode_tps"], 300)       # Alpha's best, not its second run
        self.assertEqual(r["cards"][0]["runs"], 2)
        self.assertEqual(r["matched"], 3)

    def test_priority_changes_the_order(self):
        long = call("A.advise(rows, A.parseParams('?gpu=RTX 5090&priority=longprefill'))", rows=ROWS)
        self.assertEqual(long["cards"][0]["engine"], "Beta")                              # 12000 tok/s beats 9000
        inter = call("A.advise(rows, A.parseParams('?gpu=RTX 5090&priority=interactive'))", rows=ROWS)
        self.assertEqual(inter["cards"][0]["engine"], "Alpha")                            # first token 40 ms beats 90 ms

    def test_numbers_are_never_mixed_across_gpus(self):
        r = call("A.advise(rows, A.parseParams(''))", rows=ROWS)
        beta = [c for c in r["cards"] if c["engine"] == "Beta"][0]
        self.assertEqual(beta["row"]["gpu"], "RTX 5090")                                  # one row, so one GPU, whole
        self.assertEqual(beta["metrics"]["prefill"]["value"], 12000)

    def test_batch_needs_clients_and_lists_the_rest_as_not_measured(self):
        r = call("A.advise(rows, A.parseParams('?priority=batch'))", rows=ROWS)
        self.assertEqual([c["engine"] for c in r["cards"]], ["Gamma"])
        self.assertEqual(r["cards"][0]["metrics"]["clients"], {"value": 260.0, "n": 8})
        self.assertEqual(sorted(u["engine"] for u in r["unmeasured"]), ["Alpha", "Beta"])

    def test_model_spellings_are_one_family_and_engines_never_cross_models(self):
        self.assertEqual(call("[A.modelFamily('huihui-swift-qwen3.8-flash-next'), A.modelFamily('Qwen3.8 Flash Next'), A.modelFamily('qwen4-35b-a3b'), A.modelFamily('Coder'), A.modelFamily('')]"),
                         ["Qwen3.8 Flash Next", "Qwen3.8 Flash Next", "Qwen4 35B A3B", "Coder", ""])
        rows = [row("Alpha", "RTX 5090", 300, 9000, model="qwen3.8-flash-next"), row("Beta", "RTX 5090", 200, 8000, model="Qwen3.8 Flash Next"), row("Gamma", "RTX 5090", 900, 90000, model="Solo Model")]
        r = call("A.advise(rows, A.parseParams(''))", rows=rows)
        self.assertEqual((r["model"], r["autoModel"]), ("Qwen3.8 Flash Next", True))      # two engines beat Gamma's higher numbers on another model
        self.assertEqual([c["engine"] for c in r["cards"]], ["Alpha", "Beta"])
        chosen = call("A.advise(rows, A.parseParams('?model=Solo Model'))", rows=rows)
        self.assertEqual(([c["engine"] for c in chosen["cards"]], chosen["autoModel"]), (["Gamma"], False))

    def test_every_card_is_read_at_the_same_prompt_size(self):
        a = row("Alpha", "RTX 5090", 300, 9000); a["sizes"] = {"long": {"decode_tps": 300, "prompt_tps": 9000, "ttft_ms": 40}, "xlong": {"prompt_tps": 8000}}
        b = row("Beta", "RTX 5090", 200, 7000); b["sizes"] = {"long": {"decode_tps": 200, "prompt_tps": 7000, "ttft_ms": 50}}
        r = call("A.advise(rows, A.parseParams('?priority=longprefill'))", rows=[a, b])
        self.assertEqual(r["sizes"]["prefill"], "long")                                   # both engines have long; only Alpha has xlong
        self.assertEqual([c["metrics"]["prefill"]["size"] for c in r["cards"]], ["long", "long"])

    def test_filters(self):
        o = call("A.options(rows)", rows=ROWS)
        self.assertEqual(o["gpus"], ["RTX 4090", "RTX 5090"])
        self.assertEqual(o["os"], ["Linux", "Windows"])
        self.assertEqual(o["backends"], ["CUDA"])
        vr = call("A.advise(rows, A.parseParams('?vram=24'))", rows=ROWS)
        self.assertEqual(sorted(c["engine"] for c in vr["cards"]), ["Beta", "Gamma"])
        win = call("A.advise(rows, A.parseParams('?os=Windows'))", rows=ROWS)
        self.assertEqual([c["engine"] for c in win["cards"]], ["Gamma"])

    def test_url_state_round_trip_and_bad_values(self):
        s = call("A.parseParams('?gpu=RTX 5090&vram=24&priority=batch&theme=dark')")
        self.assertEqual((s["gpu"], s["vram"], s["priority"], s["theme"]), ("RTX 5090", 24, "batch", "dark"))
        self.assertEqual(call("A.buildSearch(A.parseParams('?gpu=RTX 5090&vram=24&priority=batch'))"), "?gpu=RTX+5090&vram=24&priority=batch")
        bad = call("A.parseParams('?priority=nope&vram=-3&theme=pink')")
        self.assertEqual((bad["priority"], bad["vram"], bad["theme"]), ("balanced", 0, ""))
        self.assertEqual(call("A.buildSearch(A.parseParams(''))"), "")

    def test_empty_and_unknown_data_do_not_crash(self):
        self.assertEqual(call("A.advise([], A.parseParams(''))")["cards"], [])
        r = call("A.advise(rows, A.parseParams(''))", rows=[{"id": "results/x.result.json", "sizes": {}}])
        self.assertEqual(r["cards"], [])


@unittest.skipUnless(NODE, "node not installed")
class AdvisorPage(unittest.TestCase):
    def test_cards_filters_and_url(self):
        out = render({"results": ROWS}, "?priority=longprefill")
        self.assertEqual(len(out["cards"]), 3)
        self.assertIn("#1", out["cards"][0])
        self.assertIn("Beta 1.0", out["cards"][0])
        self.assertIn("not measured", out["cards"][0])                                    # no several-clients number for Beta
        self.assertIn("Inspect this run", out["cards"][0])
        self.assertIn("RTX 4090", out["selects"]["in-gpu"])
        self.assertEqual(out["values"]["in-priority"], "longprefill")
        self.assertEqual(out["url"], "/advisor.html?priority=longprefill")

    def test_changing_a_filter_redraws_and_updates_the_address(self):
        out = render({"results": ROWS}, "", ["in-gpu", "RTX 4090"])
        self.assertEqual(len(out["cards"]), 2)
        self.assertEqual(out["url"], "/advisor.html?gpu=RTX+4090")
        self.assertIn("2 of 5", out["status"])

    def test_no_match_says_so(self):
        out = render({"results": ROWS}, "?gpu=none")
        self.assertEqual(out["cards"], ["No result matches these filters."])
        self.assertIn("0 of 5", out["status"])

    def test_page_only_uses_text_content(self):
        for f in ("advisor.js", "advisor-logic.js"):
            src = (ROOT / "docs" / f).read_text()
            for bad in ("innerHTML", "localStorage", "sessionStorage", "eval("):
                self.assertNotIn(bad, src, f)


class AdvisorSite(unittest.TestCase):
    def test_every_page_links_the_advisor(self):
        for f in ("index", "dashboard", "compare", "result", "decide", "contributors", "submit", "advisor"):
            self.assertIn('<a href="advisor.html">Advisor</a>', (ROOT / "docs" / f"{f}.html").read_text(), f)


if __name__ == "__main__":
    unittest.main()
