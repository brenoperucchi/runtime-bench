"""standard-v3, the gate: a decide-suite result (first-token, chat, needle, quality) in the strata-bench/v3 schema, with speed numbers from the engine or from the stream."""
import copy
import unittest

from runtime_bench import core, schema, validate
from tests.test_v2 import V2Run

CASES_SHA = "ab" * 32


def v3_from(quick: dict) -> dict:
    """A valid engine-source v3 result built from a v2 quick result (chat, medium and long measured): the needle runs and block, the quality block and speed_source added."""
    d = copy.deepcopy(quick)
    d["schema"] = "strata-bench/v3"
    p = d["protocol"]
    p.update(id="standard-v3", suite="decide", blocks=list(schema.SUITE_BLOCKS["decide"]), speed_source="engine",
             needle=dict(schema.NEEDLE_PROTOCOL), quality=dict(schema.QUALITY_PROTOCOL))
    for r in d["runs"]:
        r["speed_source"] = "engine"
    model = next(r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run")
    for seed in range(1, schema.NEEDLE_SEEDS + 1):
        r = copy.deepcopy(model)
        r.update(size="needle", index=seed, needle={"seed": seed, "codes": 3, "found": 3 if seed < 3 else 2, "target_tokens": 28000})
        d["runs"].append(r)
    d["needle"] = {"seeds": 3, "codes": 9, "found": 8, "target_tokens": 28000, "prompt_tokens": {"median": 28100, "min": 28000, "max": 28200},
                   "ttft_ms": {"median": 9000, "min": 8000, "max": 9500}, "wall_ms": {"median": 9100, "min": 8100, "max": 9600}}
    d["quality"] = {"cases_sha256": CASES_SHA, "n": 130, "n_cases": 20, "right": 113, "instruments": {"goldset": {"n": 10, "right": 9, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 104, "cases": 10, "unit": "question"}},
                    "failed": ["q003", "q0011", "q012"], "runner": {"name": "llm-bench", "version": "1.0", "commit": "abc1234"}}
    return d


def to_stream(d: dict) -> dict:
    """The same result as a server without `timings` reports it: speed numbers derived from the stream, no timings."""
    d = copy.deepcopy(d)
    d["protocol"]["speed_source"] = "stream"
    for r in d["runs"]:
        r.pop("timings", None)
        r["speed_source"] = "stream"
        r["stream"].update(decode_tps=50.5, prompt_tps=900.25)
    return d


def skip_needle(d: dict, n_ctx=16384) -> dict:
    d = copy.deepcopy(d)
    d.pop("needle")
    d["protocol"].pop("needle")
    d["protocol"]["skipped"] = [{"block": "needle", "reason": "context_too_small"}]
    d["runs"] = [r for r in d["runs"] if r["size"] != "needle"]
    d["n_ctx"] = n_ctx
    return d


def quality_one_case_two_questions_wrong(d: dict) -> None:
    """{n: 4, right: 2, failed: [q002]}: one instrument of one case with four questions, two of them wrong."""
    d["quality"].update(n=4, n_cases=1, right=2, instruments={"mfc": {"n": 4, "right": 2, "cases": 1, "unit": "question"}}, failed=["q002"])


def skip_quality(d: dict) -> dict:
    d = copy.deepcopy(d)
    d.pop("quality")
    d["protocol"].pop("quality")
    d["protocol"]["skipped"] = [{"block": "quality", "reason": "quality_result_missing"}]
    return d


class V3Tests(V2Run):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.go(("medium",), label="q", protocol=core.PROTOCOL_V2, suite="quick"), 0)
        self.quick = self.doc("q")
        self.v3 = v3_from(self.quick)

    def bad(self, base, fn):
        d = copy.deepcopy(base)
        fn(d)
        return validate.problems(d)

    def test_a_valid_engine_source_result_passes_the_data_rules_and_the_profile(self):
        self.assertEqual(validate.problems(self.v3), [])
        self.assertEqual(validate.gate(self.v3), [])
        self.assertEqual(sorted(self.v3["sizes"]), ["chat", "long", "medium"])          # needle is a block, not a size

    def test_a_valid_stream_source_result_has_no_timings_and_derived_speeds(self):
        d = to_stream(self.v3)
        self.assertEqual(validate.problems(d), [])
        self.assertEqual(validate.gate(d), [])
        self.assertEqual(self.bad(d, lambda x: [r.update(timings={}) for r in x["runs"]]), [])          # the runner writes an empty timings object
        self.assertIn("a result with speed_source stream carries no timings", self.bad(d, lambda x: x["runs"][0].update(timings=None)))
        self.assertIn("a result with speed_source stream carries no timings", self.bad(d, lambda x: x["runs"][0].update(timings={"prompt_n": 1})))
        self.assertIn("a result with the first-token block needs ttft_ms in a text size and its streamed runs",
                      self.bad(d, lambda x: [r["stream"].pop("decode_tps") for r in x["runs"] if r["size"] == "medium" and r["kind"] == "run"][0]))
        self.assertIn("a result with the chat block needs sizes.chat", self.bad(d, lambda x: [r["stream"].pop("prompt_tps") for r in x["runs"] if r["size"] == "chat" and r["kind"] == "run"][0]))
        self.assertIn("a result with the needle block needs needle and its three runs",
                      self.bad(d, lambda x: [r["stream"].update(decode_tps=None) for r in x["runs"] if r["size"] == "needle"]))

    def test_speed_source_must_be_declared_and_agree_with_every_run(self):
        self.assertIn("protocol.speed_source must be engine or stream", self.bad(self.v3, lambda d: d["protocol"].pop("speed_source")))
        self.assertIn("protocol.speed_source must be engine or stream", self.bad(self.v3, lambda d: d["protocol"].update(speed_source="timings")))
        self.assertIn("runs[].speed_source must be the protocol.speed_source", self.bad(self.v3, lambda d: d["runs"][0].update(speed_source="stream")))
        self.assertIn("a result with the first-token block needs ttft_ms in a text size and its streamed runs",
                      self.bad(self.v3, lambda d: [r.pop("speed_source") for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0]))
        self.assertIn("a result with the first-token block needs ttft_ms in a text size and its streamed runs",
                      self.bad(self.v3, lambda d: [r.pop("timings") for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0]))
        self.assertIn("runs[].speed_source must be the protocol.speed_source", self.bad(to_stream(self.v3), lambda d: d["runs"][0].update(speed_source="engine")))

    def test_a_skipped_needle_block_needs_the_small_context_and_carries_no_needle_data(self):
        d = skip_needle(self.v3)
        self.assertEqual(validate.problems(d), [])
        self.assertEqual(validate.gate(d), [])
        self.assertIn(f"protocol.skipped needle needs a server context under {schema.NEEDLE_MIN_CTX} tokens", self.bad(d, lambda x: x.update(n_ctx=schema.NEEDLE_MIN_CTX)))
        self.assertEqual(validate.problems(skip_needle(self.v3, schema.NEEDLE_MIN_CTX - 1)), [])
        self.assertIn("needle data is only allowed when the needle block ran", self.bad(d, lambda x: x.update(needle=copy.deepcopy(self.v3["needle"]))))
        self.assertIn("needle data is only allowed when the needle block ran", self.bad(d, lambda x: x["protocol"].update(needle=dict(schema.NEEDLE_PROTOCOL))))
        self.assertIn("needle data is only allowed when the needle block ran", self.bad(d, lambda x: x["runs"].append(copy.deepcopy([r for r in self.v3["runs"] if r["size"] == "needle"][0]))))
        self.assertIn("protocol.skipped must list blocks of this result with their reason: " + ", ".join(f"{b} {r}" for b, r in schema.SKIP_PAIRS.items()),
                      self.bad(d, lambda x: x["protocol"].update(skipped=[{"block": "needle", "reason": "quality_result_missing"}])))
        self.assertIn("a result with the needle block needs needle and its three runs", self.bad(self.v3, lambda x: x.pop("needle")))
        self.assertIn("a result with the needle block needs needle and its three runs", self.bad(self.v3, lambda x: x["runs"].pop() and None))

    def test_the_needle_block_counts_codes_seeds_and_runs(self):
        needs = "a result with the needle block needs needle and its three runs"
        for name, fn in (("found above codes", lambda d: d["needle"].update(found=10)), ("codes not nine", lambda d: d["needle"].update(codes=8)),
                         ("seeds not three", lambda d: d["needle"].update(seeds=4)), ("negative found", lambda d: d["needle"].update(found=-1)),
                         ("summary without median", lambda d: d["needle"].update(ttft_ms={})), ("target a string", lambda d: d["needle"].update(target_tokens="big")),
                         ("run found above codes", lambda d: [r for r in d["runs"] if r["size"] == "needle"][0]["needle"].update(found=4)),
                         ("run codes not three", lambda d: [r for r in d["runs"] if r["size"] == "needle"][0]["needle"].update(codes=2)),
                         ("run seed differs from index", lambda d: [r for r in d["runs"] if r["size"] == "needle"][0]["needle"].update(seed=2)),
                         ("run without needle", lambda d: [r for r in d["runs"] if r["size"] == "needle"][0].pop("needle")),
                         ("two seeds", lambda d: d.update(runs=[r for r in d["runs"] if not (r["size"] == "needle" and r["index"] == 3)])),
                         ("same seed twice", lambda d: [r for r in d["runs"] if r["size"] == "needle"][1].update(index=1)),
                         ("a needle warmup", lambda d: [r for r in d["runs"] if r["size"] == "needle"][0].update(kind="warmup")),
                         ("run without stream", lambda d: [r for r in d["runs"] if r["size"] == "needle"][0].pop("stream"))):
            self.assertIn(needs, self.bad(self.v3, fn), name)
        self.assertIn("protocol.needle is not standard-v3's", self.bad(self.v3, lambda d: d["protocol"]["needle"].update(seeds=2)))
        self.assertIn("protocol.needle is not standard-v3's", self.bad(self.v3, lambda d: d["protocol"]["needle"].update(max_tokens=64)))
        self.assertIn("protocol.needle is not standard-v3's", self.bad(self.v3, lambda d: d["protocol"].pop("needle")))
        self.assertIn("runs[].needle is only allowed on needle runs", self.bad(self.v3, lambda d: d["runs"][0].update(needle={"seed": 1})))
        self.assertTrue(any("not in the public schema" in p for p in self.bad(self.v3, lambda d: d["needle"].update(answer="x"))))
        self.assertTrue(any("not in the public schema" in p for p in self.bad(self.v3, lambda d: [r for r in d["runs"] if r["size"] == "needle"][0]["needle"].update(answer="x"))))

        def runs_found(d, values):
            for r, v in zip([r for r in d["runs"] if r["size"] == "needle"], values):
                r["needle"]["found"] = v
        self.assertEqual(self.bad(self.v3, lambda d: (d["needle"].update(found=0), runs_found(d, (0, 0, 0)))), [])      # finding nothing is a result, not an error
        self.assertEqual(self.bad(self.v3, lambda d: (d["needle"].update(found=9), runs_found(d, (3, 3, 3)))), [])
        self.assertEqual(self.bad(self.v3, lambda d: (d["needle"].update(found=8), runs_found(d, (3, 3, 2)))), [])      # the run sum is accepted

    def test_the_needle_summary_agrees_with_its_runs(self):
        needs = "a result with the needle block needs needle and its three runs"
        self.assertIn(needs, self.bad(self.v3, lambda d: d["needle"].update(found=9)))                     # runs add up to 8
        self.assertIn(needs, self.bad(self.v3, lambda d: d["needle"].update(found=7)))
        self.assertIn(needs, self.bad(self.v3, lambda d: d["needle"].update(found=8.5)))                   # a count is an integer
        self.assertIn(needs, self.bad(self.v3, lambda d: d["needle"].update(codes=9.5)))
        self.assertIn(needs, self.bad(self.v3, lambda d: d["needle"].update(seeds=3.5)))
        self.assertIn(needs, self.bad(self.v3, lambda d: [r for r in d["runs"] if r["size"] == "needle"][0]["needle"].update(found=2.5)))
        self.assertIn(needs, self.bad(self.v3, lambda d: d["needle"].update(target_tokens=30000)))         # runs say 28000
        self.assertIn(needs, self.bad(self.v3, lambda d: [r for r in d["runs"] if r["size"] == "needle"][1]["needle"].update(target_tokens=27000)))
        self.assertEqual(self.bad(self.v3, lambda d: None), [])

    def test_a_failed_list_with_a_non_string_item_is_a_problem_not_a_crash(self):
        needs = "a result with the quality block needs quality"
        for item in ({"id": "q003"}, ["q003"], None, 3, True):
            d = copy.deepcopy(self.v3)
            d["quality"]["failed"][0] = item
            self.assertIn(needs, validate.problems(d), repr(item))

    def test_a_skipped_quality_block_has_no_quality_data(self):
        d = skip_quality(self.v3)
        self.assertEqual(validate.problems(d), [])
        self.assertEqual(validate.gate(d), [])
        self.assertIn("quality data is only allowed when the quality block ran", self.bad(d, lambda x: x.update(quality=copy.deepcopy(self.v3["quality"]))))
        self.assertIn("quality data is only allowed when the quality block ran", self.bad(d, lambda x: x["protocol"].update(quality=dict(schema.QUALITY_PROTOCOL))))
        self.assertIn("a result with the quality block needs quality", self.bad(self.v3, lambda x: x.pop("quality")))
        self.assertTrue(any(p.startswith("protocol.skipped must list") for p in self.bad(d, lambda x: x["protocol"].update(skipped=[{"block": "quality", "reason": "context_too_small"}]))))

    def test_the_quality_sums_must_add_up(self):
        needs = "a result with the quality block needs quality"
        for name, fn in (("n differs from the instruments", lambda d: d["quality"].update(n=131)), ("right differs from the instruments", lambda d: d["quality"].update(right=112)),
                         ("right above n", lambda d: d["quality"].update(right=131, failed=[])), ("instrument right above its n", lambda d: d["quality"]["instruments"]["mfc"].update(right=121)),
                         ("n_cases differs from the instruments", lambda d: d["quality"].update(n_cases=21)), ("n_cases missing", lambda d: d["quality"].pop("n_cases")),
                         ("n_cases a fraction", lambda d: d["quality"].update(n_cases=20.5)),
                         ("unit missing", lambda d: d["quality"]["instruments"]["mfc"].pop("unit")), ("unit unknown", lambda d: d["quality"]["instruments"]["mfc"].update(unit="item")),
                         ("cases missing", lambda d: d["quality"]["instruments"]["mfc"].pop("cases")), ("cases zero", lambda d: d["quality"]["instruments"]["mfc"].update(cases=0, unit="question")),
                         ("cases a fraction", lambda d: d["quality"]["instruments"]["mfc"].update(cases=10.5)), ("cases a string", lambda d: d["quality"]["instruments"]["mfc"].update(cases="10")),
                         ("unit case but n is not cases", lambda d: d["quality"]["instruments"]["mfc"].update(unit="case")),
                         ("unit question but n below cases", lambda d: d["quality"]["instruments"]["goldset"].update(unit="question", cases=11)),
                         ("failed with every unit right", lambda d: (d["quality"]["instruments"]["goldset"].update(right=10), d["quality"]["instruments"]["mfc"].update(right=120), d["quality"].update(right=130))),
                         ("failed empty with units wrong", lambda d: d["quality"].update(failed=[])),
                         ("failed above n - right", lambda d: (d["quality"]["instruments"]["goldset"].update(right=10), d["quality"]["instruments"]["mfc"].update(right=119), d["quality"].update(right=129, failed=["q001", "q002"]))),
                         ("failed above n_cases", lambda d: (d["quality"]["instruments"]["mfc"].update(right=90), d["quality"].update(right=99, failed=["q%03d" % i for i in range(1, 22)]))),
                         ("failed repeats an id", lambda d: d["quality"].update(failed=["q003", "q003"])),
                         ("failed not a list", lambda d: d["quality"].update(failed="q003")), ("failed id a word", lambda d: d["quality"]["failed"].__setitem__(0, "case three")),
                         ("failed id two digits", lambda d: d["quality"]["failed"].__setitem__(0, "q03")), ("failed id five digits", lambda d: d["quality"]["failed"].__setitem__(0, "q00003")),
                         ("failed id upper case", lambda d: d["quality"]["failed"].__setitem__(0, "Q003")), ("failed id a number", lambda d: d["quality"]["failed"].__setitem__(0, 3)),
                         ("no instruments", lambda d: d["quality"].update(instruments={})), ("hash missing", lambda d: d["quality"].pop("cases_sha256")),
                         ("n a fraction", lambda d: d["quality"].update(n=20.5)), ("n negative", lambda d: d["quality"].update(n=-20, right=-17)),
                         ("instrument without right", lambda d: d["quality"]["instruments"]["mfc"].pop("right"))):
            self.assertIn(needs, self.bad(self.v3, fn), name)
        self.assertTrue(any("not a hex digest" in p for p in self.bad(self.v3, lambda d: d["quality"].update(cases_sha256="not-hex"))))
        self.assertIn(needs, self.bad(self.v3, lambda d: d["quality"].update(cases_sha256="not-hex")))
        self.assertIn("protocol.quality is not standard-v3's", self.bad(self.v3, lambda d: d["protocol"]["quality"].update(scoring="judge")))
        self.assertIn("protocol.quality is not standard-v3's", self.bad(self.v3, lambda d: d["protocol"]["quality"].update(temperature=0.7)))
        self.assertIn("protocol.quality is not standard-v3's", self.bad(self.v3, lambda d: d["protocol"].pop("quality")))
        self.assertEqual(self.bad(self.v3, lambda d: d["quality"].update(right=130, instruments={"goldset": {"n": 10, "right": 10, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 120, "cases": 10, "unit": "question"}}, failed=[])), [])
        self.assertEqual(self.bad(self.v3, lambda d: d["quality"].update(n=20, right=17, instruments={"goldset": {"n": 20, "right": 17, "cases": 20, "unit": "case"}})), [])
        self.assertEqual(self.bad(self.v3, quality_one_case_two_questions_wrong), [])          # two wrong questions in one case: one failed id, n - right is 2

    def test_a_scoring_unit_is_not_a_case(self):
        d = copy.deepcopy(self.v3)
        self.assertEqual((d["quality"]["n"], d["quality"]["n_cases"]), (130, 20))
        self.assertEqual(self.bad(self.v3, lambda x: x["quality"]["runner"].update(commit="abc1234+dirty")), [])
        self.assertIn("quality.runner.commit: not a scalar", self.bad(self.v3, lambda x: x["quality"]["runner"].update(commit=["abc"])))

    def test_an_unknown_key_under_quality_is_rejected(self):
        for name, fn in (("quality", lambda d: d["quality"].update(model={"family": "x"})), ("answer", lambda d: d["quality"].update(answers=["x"])),
                         ("instrument", lambda d: d["quality"]["instruments"]["mfc"].update(prompt="x")), ("runner", lambda d: d["quality"]["runner"].update(host="x")),
                         ("ran_at", lambda d: d["quality"].update(ran_at="2026-11-01")), ("schema", lambda d: d["quality"].update(schema="quality-mini/v1")),
                         ("instrument name", lambda d: d["quality"]["instruments"].update({"Bad Name": {"n": 0, "right": 0}}))):
            found = self.bad(self.v3, fn)
            self.assertTrue(any("not in the public schema" in p or "key not allowed" in p for p in found), name)

    def test_older_results_must_not_carry_v3_fields(self):
        self.assertEqual(self.go(("medium",), label="one"), 0)
        v1 = self.doc("one")
        v2 = self.quick
        need = self.v3["runs"][-1]
        fields = (("needle", lambda d: d.update(needle=copy.deepcopy(self.v3["needle"]))), ("quality", lambda d: d.update(quality=copy.deepcopy(self.v3["quality"]))),
                  ("protocol.needle", lambda d: d["protocol"].update(needle=dict(schema.NEEDLE_PROTOCOL))),
                  ("protocol.quality", lambda d: d["protocol"].update(quality=dict(schema.QUALITY_PROTOCOL))),
                  ("protocol.speed_source", lambda d: d["protocol"].update(speed_source="engine")),
                  ("runs[].needle", lambda d: d["runs"][0].update(needle={"seed": 1})), ("runs[].speed_source", lambda d: d["runs"][0].update(speed_source="engine")),
                  ("runs[].size needle", lambda d: d["runs"].append(copy.deepcopy(need))),
                  ("runs[].stream.decode_tps", lambda d: d["runs"][0].setdefault("stream", {}).update(decode_tps=1)),
                  ("runs[].stream.prompt_tps", lambda d: d["runs"][0].setdefault("stream", {}).update(prompt_tps=1)))
        for path, fn in fields:
            self.assertIn(f"{path} is only allowed in strata-bench/v3", self.bad(v2, fn), path)
            self.assertIn(f"{path} is only allowed in strata-bench/v3", self.bad(v1, fn), path)
        self.assertIn("protocol.suite decide is only allowed in strata-bench/v3", self.bad(v2, lambda d: d["protocol"].update(suite="decide", blocks=["first-token", "chat"])))
        self.assertIn("block needle is only allowed in strata-bench/v3", self.bad(v2, lambda d: d["protocol"].update(blocks=["first-token", "chat", "needle"])))
        self.assertIn("block quality is only allowed in strata-bench/v3", self.bad(v2, lambda d: d["protocol"].update(suite="custom", blocks=["first-token", "quality"])))
        self.assertEqual(validate.problems(v2), [])
        self.assertEqual(validate.problems(v1), [])

    def test_the_decide_suite_and_its_blocks_are_the_only_v3_profile(self):
        self.assertIn("protocol.suite must be decide for strata-bench/v3", self.bad(self.v3, lambda d: d["protocol"].update(suite="quick")))
        self.assertIn("protocol.suite must be decide for strata-bench/v3", self.bad(self.v3, lambda d: d["protocol"].update(suite="custom")))
        self.assertIn("protocol.suite must be decide for strata-bench/v3", self.bad(self.v3, lambda d: d["protocol"].pop("suite")))
        decide = ", ".join(schema.SUITE_BLOCKS["decide"])
        for blocks in (["first-token", "chat"], ["first-token", "chat", "quality", "needle"], ["first-token", "chat", "agent", "needle", "quality"], ["first-token", "chat", "needle"]):
            self.assertIn(f"protocol.suite decide lists the blocks {decide}", self.bad(self.v3, lambda d, b=blocks: d["protocol"].update(blocks=b)), blocks)
        self.assertIn("agent data is only allowed when the agent block ran", self.bad(self.v3, lambda d: d["protocol"].update(agent=dict(schema.AGENT_PROTOCOL))))
        self.assertIn("clients data is only allowed when the clients block ran", self.bad(self.v3, lambda d: d.update(clients=[])))
        self.assertIn("runner.host_relation must be one of " + ", ".join(schema.HOST_RELATIONS), self.bad(self.v3, lambda d: d["runner"].pop("host_relation")))
        self.assertIn("protocol standard-v3 is written in strata-bench/v3, not strata-bench/v2", self.bad(self.v3, lambda d: d.update(schema="strata-bench/v2")))
        self.assertIn("protocol standard-v2 is written in strata-bench/v2, not strata-bench/v3", self.bad(self.v3, lambda d: d["protocol"].update(id="standard-v2")))
        self.assertIn("sizes must be exactly chat, medium, long for the decide suite (found chat, long, medium, xlong)",
                      validate.gate(self._with(lambda d: d["sizes"].update(xlong={"decode_tps": {"median": 1}}))))
        self.assertEqual(validate.profile_problems(self._with(lambda d: d["protocol"].update(suite="quick"))), ["protocol.suite must be decide for standard-v3"])
        self.assertEqual(schema.PROFILE_SIZES["decide"], ["chat", "medium", "long"])

    def _with(self, fn):
        d = copy.deepcopy(self.v3)
        fn(d)
        return d

    def test_a_failed_v3_result_may_stop_in_the_needle_block(self):
        d = self._with(lambda x: (x.pop("needle"), x["runs"].pop(), x["validity"].update(status="failed", failure={"kind": "oom", "where": "needle run 3"})))
        self.assertEqual(validate.problems(d), [])
        for where in ("needle calibration", "needle run 1", "needle run 3"):
            self.assertNotIn("failure.where is not one of the protocol's call names",
                             validate.problems(self._with(lambda x, w=where: x["validity"].update(status="failed", failure={"kind": "crash", "where": w}))), where)
        for where in ("needle calibration 1", "needle run", "needle", "needle warmup 2"):
            self.assertIn("failure.where is not one of the protocol's call names",
                          validate.problems(self._with(lambda x, w=where: x["validity"].update(status="failed", failure={"kind": "crash", "where": w}))), where)
        self.assertIn("failure.where is not one of the protocol's call names",
                      validate.problems(self._with(lambda x: x["validity"].update(status="failed", failure={"kind": "oom", "where": "needle warmup 1"}))))


if __name__ == "__main__":
    unittest.main()
