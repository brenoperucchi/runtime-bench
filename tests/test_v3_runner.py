"""standard-v3, the runner: the decide suite, the needle block, the speed from the stream (no engine timings) and the imported quality block.
The server here is a small OpenAI-compatible fake; nothing in these tests depends on the validator accepting v3."""
import json
import re
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from strata_bench import core, schema, validate
from strata_bench.__main__ import main
from tests.test_core import CFG, MODEL

CODE = re.compile(r"Vault access code (\d) of 3: (VAULT-\d{5})")
CPT = 3.5                       # the fake's characters per token
H64 = "cd" * 32


class Fake(BaseHTTPRequestHandler):
    st = {}

    @classmethod
    def reset(cls, **o):
        cls.st = {"n_ctx": 32768, "timings": True, "usage": True, "answer": "codes", "calls": [], **o}

    def log_message(self, *a):
        pass

    def reply(self, d, code=200):
        b = json.dumps(d).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        s = self.st
        if self.path == "/props":
            return self.reply({"model_path": MODEL, "build_info": "Fake 1.0", "default_generation_settings": {"n_ctx": s["n_ctx"]}})
        if self.path == "/settings":
            return self.reply({"shared": True, "defaults": {}})
        if self.path == "/v1/models":
            return self.reply({"data": []})
        self.reply({}, 404)

    def do_POST(self):
        s = self.st
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        s["calls"].append(body)
        text = body["messages"][-1]["content"]
        pieces = ["SAFE ", "SAFE ", "SAFE"]
        if "Vault access code N of 3" in text:                      # the needle question: answer from the text, or not
            found = [c for _, c in CODE.findall(text)]
            pieces = {"codes": [c + " " for c in found], "none": ["I ", "do ", "not ", "know"],
                      "one": [found[0] + " ", "and ", "nothing ", "else"]}[s["answer"]]
        ptok = int(len(text) / CPT)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()

        def send(ev):
            self.wfile.write(("data: " + (ev if isinstance(ev, str) else json.dumps(ev)) + "\n\n").encode())
            self.wfile.flush()
        time.sleep(0.02)
        for i, piece in enumerate(pieces):
            if i:
                time.sleep(0.01)
            send({"choices": [{"delta": {"content": piece}}]})
        send({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        last = {"choices": []}
        if s["usage"]:
            last["usage"] = {"prompt_tokens": ptok, "completion_tokens": len(pieces), "total_tokens": ptok + len(pieces), "secret_extra": "x"}
        if s["timings"]:
            last["timings"] = {"prompt_n": ptok, "cache_n": 0, "prompt_ms": 50.0, "prompt_per_second": 2000.0,
                               "predicted_n": len(pieces), "predicted_ms": 5.0, "predicted_per_second": 200.0}
        send(last)
        send("[DONE]")


class Threaded(ThreadingHTTPServer):
    request_queue_size = 16
    daemon_threads = True


def cfg_for(n_ctx):
    return {**CFG, "args": [str(n_ctx) if a == "32768" else a for a in CFG["args"]]}


IDENT = {"model": {"family": "swift", "quant": "IQ3_XXS"}}


def quality_file(**o):
    d = {"schema": "quality-mini/v1", "cases_sha256": H64, "n": 130, "n_cases": 20, "right": 113,
         "instruments": {"goldset": {"n": 10, "right": 9, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 104, "cases": 10, "unit": "question"}},
         "failed": ["q003", "q011", "q0120"], "runner": {"name": "llm-bench", "version": "1.2.3", "commit": "abc1234"},
         "model": {"family": "swift", "quant": "IQ3_XXS"}, "server": {"engine": "strata", "version": "0.1.69"}, "ran_at": "2026-12-01"}
    d.update(o)
    return d


class V3Base(unittest.TestCase):
    def setUp(self):
        Fake.reset()
        self.srv = Threaded(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp)

    def v3(self, label="t", identity=IDENT, quality=None, n_ctx=None, **kw):
        qpath = None
        if quality is not None:
            qpath = self.tmp / "quality.json"
            qpath.write_text(json.dumps(quality))
        return core.run(self.base, cfg_for(n_ctx or Fake.st["n_ctx"]), "setup-default", [], label, self.tmp, identity, protocol=core.PROTOCOL_V3,
                        suite="decide", quality_result=qpath if qpath else kw.pop("quality_path", None), log=lambda *a: None, **kw)

    def doc(self, label="t"):
        return json.loads((self.tmp / f"{label}.result.json").read_text())

    def needle_calls(self):
        return [c for c in Fake.st["calls"] if "Vault access code N of 3" in c["messages"][-1]["content"]]


class Haystack(unittest.TestCase):
    def test_codes_are_deterministic_distinct_and_per_seed(self):
        for seed in (1, 2, 3):
            codes = core.needle_codes(seed)
            self.assertEqual(codes, core.needle_codes(seed))
            self.assertEqual(len(set(codes)), 3)
            self.assertTrue(all(re.fullmatch(r"VAULT-\d{5}", c) for c in codes))
        self.assertNotEqual(core.needle_codes(1), core.needle_codes(2))

    def test_the_haystack_has_the_size_the_codes_at_their_depths_and_no_code_in_the_source(self):
        chars = 700000
        body, codes = core.needle_text(1, chars)
        self.assertLess(abs(len(body) - chars), 3000)
        self.assertNotIn("VAULT-", core.needle_source())
        for (depth, code), k in zip(zip(schema.NEEDLE_DEPTHS, codes), (1, 2, 3)):
            line = f"Vault access code {k} of 3: {code}"
            self.assertEqual(body.count(line), 1)
            at = body.index(line)
            self.assertLessEqual(abs(100 * at / len(body) - depth), 1.5)           # at its depth, on a line of its own
            self.assertEqual(body[at - 1], "\n")
        self.assertEqual(body, core.needle_text(1, chars)[0])                      # the same text every time
        self.assertNotEqual(core.needle_text(2, 20000)[0], core.needle_text(1, 20000)[0])

    def test_the_source_is_the_public_prompts_without_their_task_paragraph(self):
        src = core.needle_source()
        for name in ("medium.txt", "long.txt", "xlong.txt"):
            text = (core.PROMPTS / name).read_text(encoding="utf-8")
            task, rest = text.split("\n\n", 1)
            self.assertNotIn(task, src)
            self.assertIn(rest[:200], src)


class NeedleRun(V3Base):
    def test_a_v3_run_with_timings_measures_the_decide_suite(self):
        self.assertEqual(self.v3(quality=quality_file()), 0)
        d = self.doc()
        self.assertEqual((d["schema"], d["protocol"]["id"], d["protocol"]["suite"]), ("strata-bench/v3", "standard-v3", "decide"))
        self.assertEqual(d["protocol"]["blocks"], schema.SUITE_BLOCKS["decide"])
        self.assertEqual(d["runner"]["host_relation"], "same-host")
        self.assertEqual(sorted(d["sizes"]), ["chat", "long", "medium"])            # needle is a block, not a size
        self.assertEqual(d["protocol"]["speed_source"], "engine")
        self.assertEqual(d["protocol"]["needle"], schema.NEEDLE_PROTOCOL)
        self.assertEqual(d["protocol"]["quality"], schema.QUALITY_PROTOCOL)
        self.assertNotIn("skipped", d["protocol"])
        self.assertEqual(d["protocol"]["prompt_sha256"].keys(), {**schema.STANDARD_V1_PROMPTS, **schema.STANDARD_V2_PROMPTS}.keys())
        self.assertEqual(d["sizes"]["medium"]["prompt_tps"]["median"], 2000.0)
        self.assertEqual(d["sizes"]["medium"]["decode_tps"]["median"], 200.0)
        self.assertIn("ttft_ms", d["sizes"]["long"])
        for r in d["runs"]:
            self.assertEqual(r["speed_source"], "engine")
            self.assertTrue(r["timings"])
        self.assertEqual([x["size"] for x in d["runs"]].count("chat"), 10)
        self.assertEqual(d["validity"]["status"], "ok")

    def test_the_needle_block_runs_three_seeds_and_counts_the_codes_found(self):
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        runs = [r for r in d["runs"] if r["size"] == "needle"]
        self.assertEqual([(r["kind"], r["index"]) for r in runs], [("run", 1), ("run", 2), ("run", 3)])
        target = int(32768 * 0.9)
        for r in runs:
            self.assertEqual(r["needle"], {"seed": r["index"], "codes": 3, "found": 3, "target_tokens": target})
            self.assertLess(abs(r["usage"]["prompt_tokens"] - target), 0.05 * target)
            self.assertIn("ttft_ms", r["stream"])
            self.assertIn("wall_ms", r)
            self.assertEqual(r["tokens"]["generated"], 3)
        n = d["needle"]
        self.assertEqual((n["seeds"], n["codes"], n["found"], n["target_tokens"]), (3, 9, 9, target))
        for k in ("prompt_tokens", "ttft_ms", "wall_ms"):
            self.assertEqual(set(n[k]), {"median", "min", "max"})
        self.assertEqual(d["validity"]["status"], "ok")                              # a skipped quality block is not a warning
        self.assertEqual([w for w in d["validity"]["warnings"] if "needle" in w], [])

    def test_the_needle_request_body(self):
        self.v3()
        calls = self.needle_calls()
        self.assertEqual(len(calls), 3)
        for c in calls:
            self.assertEqual((c["max_tokens"], c["cache_prompt"], c["temperature"], c["seed"]), (32, False, 0, 42))
            self.assertEqual((c["reasoning_effort"], c["chat_template_kwargs"], c["stream"]), ("none", {"enable_thinking": False}, True))
            self.assertEqual(len(c["messages"]), 1)
        texts = [c["messages"][0]["content"] for c in calls]
        self.assertEqual(len(set(texts)), 3)
        for seed, text in enumerate(texts, 1):
            self.assertIn(f"[strata-bench needle run {seed}]", text.split("\n", 1)[0])
            for code in core.needle_codes(seed):
                self.assertEqual(text.count(code), 1)

    def test_the_answer_text_and_the_codes_are_never_stored(self):
        self.assertEqual(self.v3(), 0)
        raw = (self.tmp / "t.result.json").read_text()
        self.assertNotIn("VAULT-", raw)
        for r in self.doc()["runs"]:
            self.assertIn("output_sha256", r)
            self.assertNotIn("content", r)

    def test_none_found_and_one_found(self):
        Fake.reset(answer="none")
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        self.assertEqual([r["needle"]["found"] for r in d["runs"] if r["size"] == "needle"], [0, 0, 0])
        self.assertEqual((d["needle"]["found"], d["needle"]["codes"]), (0, 9))
        Fake.reset(answer="one")
        self.assertEqual(self.v3(label="u"), 0)
        d = self.doc("u")
        self.assertEqual((d["needle"]["found"], d["needle"]["codes"]), (3, 9))

    def test_a_context_under_the_minimum_skips_the_needle_block(self):
        Fake.reset(n_ctx=schema.NEEDLE_MIN_CTX - 1)
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        self.assertIn({"block": "needle", "reason": "context_too_small"}, d["protocol"]["skipped"])
        self.assertIn({"block": "quality", "reason": "quality_result_missing"}, d["protocol"]["skipped"])
        self.assertNotIn("needle", d)
        self.assertNotIn("needle", d["protocol"])
        self.assertEqual(d["protocol"]["blocks"], schema.SUITE_BLOCKS["decide"])
        self.assertFalse(self.needle_calls())
        self.assertFalse([r for r in d["runs"] if r["size"] == "needle"])

    def test_a_big_context_asks_for_200k_tokens(self):
        Fake.reset(n_ctx=262144)
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        self.assertEqual(d["needle"]["target_tokens"], schema.NEEDLE_TARGET_TOKENS)
        self.assertLess(abs(d["needle"]["prompt_tokens"]["median"] - 200000), 8000)
        self.assertTrue(all(len(c["messages"][0]["content"]) > 600000 for c in self.needle_calls()))

    def test_a_server_that_counts_fewer_characters_per_token_still_fits(self):
        global CPT
        old, CPT = CPT, 2.0                                                      # a denser tokenizer: the calibration request corrects the size
        try:
            self.assertEqual(self.v3(), 0)
        finally:
            CPT = old
        d = self.doc()
        self.assertLess(abs(d["needle"]["prompt_tokens"]["median"] - int(32768 * 0.9)), 0.05 * 32768)
        self.assertEqual([w for w in d["validity"]["warnings"] if "needle" in w], [])


class StreamMode(V3Base):
    """A Basalt-like server: usage in the stream, no timings."""

    def setUp(self):
        super().setUp()
        Fake.reset(timings=False)

    def test_a_server_without_timings_is_measured_from_the_stream(self):
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        self.assertEqual(d["protocol"]["speed_source"], "stream")
        for r in d["runs"]:
            self.assertEqual(r["speed_source"], "stream")
            self.assertEqual(r["timings"], {})
            s = r["stream"]
            self.assertGreater(s["decode_tps"], 0)
            self.assertGreater(s["prompt_tps"], 0)
            self.assertEqual(r["tokens"]["generated"], r["usage"]["completion_tokens"])
            self.assertEqual(r["tokens"]["prompt"], r["usage"]["prompt_tokens"])
        self.assertTrue(any("not comparable" in w for w in d["validity"]["warnings"]))

    def test_the_stream_formulas(self):
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        for r in [x for x in d["runs"] if x["size"] == "medium"]:
            s, u = r["stream"], r["usage"]
            self.assertAlmostEqual(s["prompt_tps"], u["prompt_tokens"] / (s["ttft_ms"] / 1000), delta=0.01 * s["prompt_tps"] + 0.2)
            span = (s["total_ms"] - s["ttft_ms"]) / 1000                           # the last text chunk is about when the stream ended
            self.assertAlmostEqual(s["decode_tps"], u["completion_tokens"] / span, delta=0.5 * s["decode_tps"])
        m = d["sizes"]["medium"]
        runs = [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"]
        self.assertEqual(m["prompt_tps"]["median"], sorted(r["stream"]["prompt_tps"] for r in runs)[len(runs) // 2])
        self.assertEqual(m["decode_tps"]["max"], max(r["stream"]["decode_tps"] for r in runs))
        self.assertEqual(m["prompt_ms"], m["ttft_ms"])                            # prompt_ms is the time prompt_tps divides by

    def test_derive_stream_speed_numbers(self):
        s = {}
        tokens = core.derive_stream_speed(s, {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 4}}, 0.5, 2.0)
        self.assertEqual((s["prompt_tps"], s["decode_tps"]), (2000.0, 25.0))
        self.assertEqual(tokens, {"prompt": 1000, "reused": 4, "generated": 50})
        s = {}
        core.derive_stream_speed(s, {"prompt_tokens": 10, "completion_tokens": 1}, 0.1, 0)
        self.assertIsNone(s["decode_tps"])                                          # one piece: no interval
        with self.assertRaises(core.MeasureError):
            core.derive_stream_speed({}, {"completion_tokens": 3}, 0.1, 1.0)

    def test_the_needle_block_works_in_stream_mode(self):
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        self.assertEqual((d["needle"]["found"], d["needle"]["codes"]), (9, 9))
        self.assertTrue(all(r["speed_source"] == "stream" for r in d["runs"] if r["size"] == "needle"))

    def test_no_usage_and_no_timings_is_a_measure_error(self):
        Fake.reset(timings=False, usage=False)
        self.assertEqual(self.v3(), 3)
        d = self.doc()
        self.assertEqual(d["validity"]["status"], "incomplete")
        self.assertIn("no_stream_usage", d["validity"]["error"])
        self.assertNotIn("failure", d["validity"])

    def test_a_run_is_never_both_engine_and_stream(self):
        flip = {"n": 0}
        orig = Fake.do_POST

        def post(handler):
            flip["n"] += 1
            Fake.st["timings"] = flip["n"] < 5                                      # the first requests have timings, then the server stops sending them
            orig(handler)
        Fake.do_POST = post
        try:
            self.assertEqual(self.v3(), 3)
        finally:
            Fake.do_POST = orig
        d = self.doc()
        self.assertEqual(d["protocol"]["speed_source"], "engine")
        self.assertEqual(d["validity"]["status"], "incomplete")
        self.assertIn("not both", d["validity"]["error"])


class QualityImport(V3Base):
    def test_a_valid_file_is_imported_with_only_the_allowed_fields(self):
        q = quality_file(extra="free text", prompt="secret prompt")
        q["instruments"]["goldset"]["note"] = "x"
        q["runner"]["host"] = "my-box"
        self.assertEqual(self.v3(quality=q), 0)
        d = self.doc()
        self.assertEqual(d["quality"], {"cases_sha256": H64, "n": 130, "n_cases": 20, "right": 113,
                                        "instruments": {"goldset": {"n": 10, "right": 9, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 104, "cases": 10, "unit": "question"}},
                                        "failed": ["q003", "q011", "q0120"],
                                        "runner": {"name": "llm-bench", "version": "1.2.3", "commit": "abc1234"}})
        self.assertEqual(d["protocol"]["quality"], schema.QUALITY_PROTOCOL)
        self.assertNotIn("skipped", d["protocol"])
        raw = (self.tmp / "t.result.json").read_text()
        for leaked in ("free text", "secret prompt", "my-box", "2026-12-01", "quality-mini", "0.1.69"):
            self.assertNotIn(leaked, raw)
        self.assertEqual(set(d["quality"]) - set(schema.QUALITY), set())

    def test_no_file_skips_the_block(self):
        self.assertEqual(self.v3(), 0)
        d = self.doc()
        self.assertEqual(d["protocol"]["skipped"], [{"block": "quality", "reason": "quality_result_missing"}])
        self.assertNotIn("quality", d)
        self.assertNotIn("quality", d["protocol"])

    def test_a_path_that_does_not_exist_skips_the_block_with_a_warning(self):
        self.assertEqual(self.v3(quality_path=self.tmp / "nope.json"), 0)
        d = self.doc()
        self.assertIn({"block": "quality", "reason": "quality_result_missing"}, d["protocol"]["skipped"])
        self.assertTrue(any("quality result file not found" in w for w in d["validity"]["warnings"]))

    def refused(self, q, identity=IDENT, text=None):
        with self.assertRaises(SystemExit) as cm:
            self.v3(quality=q, identity=identity)
        self.assertEqual(Fake.st["calls"], [])                                       # refused before anything was measured
        self.assertFalse((self.tmp / "t.result.json").exists())
        return str(cm.exception)

    def test_sums_that_do_not_add_up_are_refused(self):
        self.assertIn("do not add up", self.refused(quality_file(n=131)))
        self.assertIn("do not add up", self.refused(quality_file(right=112)))
        self.assertIn("do not add up", self.refused(quality_file(n_cases=21)))
        self.assertIn("right is more than n", self.refused(quality_file(right=135)))
        self.assertIn("instruments.mfc: right is more than n", self.refused(quality_file(instruments={"goldset": {"n": 10, "right": 9, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 121, "cases": 10, "unit": "question"}})))

    def test_the_unit_rules_are_checked_per_instrument(self):
        def with_mfc(**o):
            return quality_file(instruments={"goldset": {"n": 10, "right": 9, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 104, "cases": 10, "unit": "question", **o}})
        self.assertIn("unit must be", self.refused(with_mfc(unit="item")))
        self.assertIn("unit must be", self.refused(with_mfc(unit=None)))
        self.assertIn("cases must be at least 1", self.refused(with_mfc(cases=0)))
        self.assertIn("cases is not a count", self.refused(with_mfc(cases=10.5)))
        self.assertIn("cases is not a count", self.refused(with_mfc(cases=None)))
        self.assertIn("does not fit", self.refused(with_mfc(unit="case")))                 # unit case: n must equal cases
        self.assertIn("does not fit", self.refused(with_mfc(cases=121)))                    # unit question: n must be at least cases
        self.assertIn("n_cases is not a count", self.refused(quality_file(n_cases=None)))

    def test_failed_lists_cases_not_units(self):
        self.assertIn("case ids", self.refused(quality_file(failed=["q003", "case-one", "q0120"])))
        self.assertIn("twice", self.refused(quality_file(failed=["q003", "q003", "q011"])))
        self.assertIn("empty exactly when", self.refused(quality_file(failed=[])))           # units were wrong but no case is listed
        allright = {"goldset": {"n": 10, "right": 10, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 120, "cases": 10, "unit": "question"}}
        self.assertIn("empty exactly when", self.refused(quality_file(right=130, instruments=allright)))     # everything right but a case is listed
        wrong2 = {"goldset": {"n": 10, "right": 10, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 118, "cases": 10, "unit": "question"}}
        self.assertIn("more cases than", self.refused(quality_file(right=128, instruments=wrong2, failed=["q001", "q002", "q003"])))   # more ids than wrong units
        many = {"goldset": {"n": 10, "right": 9, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 80, "cases": 10, "unit": "question"}}
        self.assertIn("more cases than", self.refused(quality_file(right=89, instruments=many, failed=["q%03d" % i for i in range(1, 22)])))   # more ids than n_cases

    def test_two_wrong_questions_in_one_case_are_one_failed_id(self):
        q = quality_file(n=4, n_cases=1, right=2, instruments={"mfc": {"n": 4, "right": 2, "cases": 1, "unit": "question"}}, failed=["q002"])
        self.assertEqual(self.v3(quality=q), 0)
        d = self.doc()
        self.assertEqual((d["quality"]["n"], d["quality"]["n_cases"], d["quality"]["right"], d["quality"]["failed"]), (4, 1, 2, ["q002"]))
        self.assertEqual(validate.problems(d), [])

    def test_the_runner_commit_is_a_scalar_string(self):
        q = quality_file(runner={"name": "llm-bench", "version": "1.2.3", "commit": "abc1234+dirty"})
        self.assertEqual(self.v3(quality=q), 0)
        self.assertEqual(self.doc()["quality"]["runner"]["commit"], "abc1234+dirty")

    def test_a_runner_commit_over_200_chars_is_refused(self):
        self.assertIn("runner.commit", self.refused(quality_file(runner={"name": "llm-bench", "version": "1", "commit": "x" * 201})))

    def test_a_model_that_is_not_the_speed_runs_is_refused(self):
        self.assertIn("model.family", self.refused(quality_file(model={"family": "other", "quant": "IQ3_XXS"})))
        self.assertIn("model.quant", self.refused(quality_file(model={"family": "swift", "quant": "Q8_0"})))
        self.assertIn("model.family", self.refused(quality_file(), identity={}))      # a run that does not declare its model cannot be matched

    def test_a_wrong_schema_or_hash_is_refused(self):
        self.assertIn("quality-mini/v1", self.refused(quality_file(schema="quality-mini/v2")))
        self.assertIn("cases_sha256", self.refused(quality_file(cases_sha256="not-hex")))

    def test_a_file_that_is_not_json_is_refused(self):
        (self.tmp / "bad.json").write_text("{nope")
        with self.assertRaises(SystemExit):
            self.v3(quality_path=self.tmp / "bad.json")


class Cli(V3Base):
    def args(self, *extra, protocol="standard-v3"):
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps(cfg_for(32768)))
        ident = self.tmp / "ident.json"
        ident.write_text(json.dumps(IDENT))
        return ["run", "--base", self.base, "--config", str(cfg), "--origin", "setup-default", "--label", "c", "--out", str(self.tmp),
                "--identity", str(ident), "--protocol", protocol, *extra]

    def test_the_command_line_runs_the_decide_suite_and_imports_the_quality_file(self):
        q = self.tmp / "q.json"
        q.write_text(json.dumps(quality_file()))
        self.assertEqual(main(self.args("--suite", "decide", "--quality-result", str(q))), 0)
        d = self.doc("c")
        self.assertEqual((d["schema"], d["protocol"]["suite"], d["quality"]["right"]), ("strata-bench/v3", "decide", 113))

    def test_the_suite_defaults_to_decide_with_v3(self):
        self.assertEqual(main(self.args()), 0)
        self.assertEqual(self.doc("c")["protocol"]["suite"], "decide")

    def test_suite_and_protocol_must_agree(self):
        for extra, protocol in ((("--suite", "quick"), "standard-v3"), (("--suite", "decide"), "standard-v2"), (("--suite", "decide"), "standard-v1"),
                                (("--quality-result", "x.json"), "standard-v2")):
            with self.assertRaises(SystemExit, msg=(extra, protocol)):
                main(self.args(*extra, protocol=protocol))
        self.assertEqual(Fake.st["calls"], [])


if __name__ == "__main__":
    unittest.main()
