"""docs/validator.js (browser + upload worker) must return EXACTLY the problems runtime_bench.validate returns, on real results and on every kind of tampering."""
import copy
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from runtime_bench import core, schema, validate
from tests import test_core as TC
from tests.test_v3 import skip_needle, skip_quality, to_stream, v3_from

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
IDENT = {"machine": {"gpus": [{"name": "RTX 5090", "vram_gb": 32}], "cpu": "Ryzen 9 5950X", "ram_gb": 96, "os": "Windows 11"},
         "engine": {"version": "0.1.40.2", "commit": "abc1234"}, "model": {"family": "Swift", "quant": "IQ3_XXS"}}


def real(tmp, label, mode=None, sizes=("medium", "probe", "gprobe"), run_kw=None, **kw):
    TC.Fake.reset()
    TC.Fake.st["mode"], TC.Fake.st["mode_after"] = mode, 1
    TC.Fake.st.update(kw)
    srv = TC.Threaded(("127.0.0.1", 0), TC.Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        core.run(f"http://127.0.0.1:{srv.server_port}", TC.CFG, "setup-default", list(sizes), label, tmp, IDENT, log=lambda *a: None, **(run_kw or {}))
    finally:
        srv.shutdown()
        srv.server_close()
    return json.loads((tmp / f"{label}.result.json").read_text())


@unittest.skipUnless(NODE, "node is not installed")
class JsParity(unittest.TestCase):
    def cases(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        ok = real(tmp, "ok")
        failed = real(tmp, "failed", mode="crash")
        warn = real(tmp, "warn", sizes=("medium",), reused=500)
        TC.Fake.reset()
        inc = real(tmp, "inc", mode="bad_request")
        v2 = real(tmp, "v2", sizes=("medium", "probe"), run_kw={"protocol": core.PROTOCOL_V2})
        v2_failed = real(tmp, "v2failed", mode="crash", sizes=("medium",), run_kw={"protocol": core.PROTOCOL_V2})
        agent = real(tmp, "agent", sizes=("agent",), run_kw={"protocol": core.PROTOCOL_V2})
        agent_failed = real(tmp, "agentfail", mode="oom", sizes=("agent",), run_kw={"protocol": core.PROTOCOL_V2})
        chat = real(tmp, "chat", sizes=("chat",), run_kw={"protocol": core.PROTOCOL_V2})
        clients = real(tmp, "clients", sizes=("clients",), run_kw={"protocol": core.PROTOCOL_V2})
        busy = real(tmp, "busy", sizes=("clients",), run_kw={"protocol": core.PROTOCOL_V2}, busy_client="2", busy_status=429)
        clients_failed = real(tmp, "clientsfail", mode="oom", sizes=("clients",), run_kw={"protocol": core.PROTOCOL_V2})
        quick = real(tmp, "quick", sizes=("medium",), run_kw={"protocol": core.PROTOCOL_V2, "suite": "quick"})
        full = real(tmp, "full", sizes=("medium",), run_kw={"protocol": core.PROTOCOL_V2, "suite": "full"})
        out = {"ok": ok, "failed": failed, "warnings": warn, "v2 ok": v2, "v2 failed": v2_failed, "v2 agent ok": agent,
               "v2 agent failed": agent_failed, "v2 chat ok": chat, "v2 clients ok": clients, "v2 clients busy": busy,
               "v2 clients failed": clients_failed, "v2 quick": quick, "v2 full": full, "incomplete": inc, "empty": {}}
        v3 = v3_from(quick)
        v3s = to_stream(v3)
        out["v3 engine"], out["v3 stream"] = v3, v3s

        def replace_doc(d, new):
            d.clear()
            d.update(new)

        def mut(name, fn, base=ok):
            d = copy.deepcopy(base)
            fn(d)
            out[name] = d
        mut("by set", lambda d: d["submission"].update(by="breno-p"))
        mut("by with space", lambda d: d["submission"].update(by="two words"))
        mut("by a number", lambda d: d["submission"].update(by=5))
        mut("by a list", lambda d: d["submission"].update(by=["x"]))
        mut("by too long", lambda d: d["submission"].update(by="a" * 40))
        mut("by 39 chars", lambda d: d["submission"].update(by="a" * 39))
        mut("by an email", lambda d: d["submission"].update(by="me@example.com"))
        mut("machine id set", lambda d: d["machine"].update(machine_id="rig-1"))
        mut("machine id bad", lambda d: d["machine"].update(machine_id="my rig"))
        mut("unknown top key", lambda d: d.update(hostname="my-box"))
        mut("unknown nested key", lambda d: d["machine"].update(serial="123"))
        mut("scalar where object", lambda d: d.update(machine="x"))
        mut("object where scalar", lambda d: d.update(label={"a": 1}))
        mut("list not list", lambda d: d.update(runs={"a": 1}))
        mut("bad hex", lambda d: d["runs"][0].update(request_sha256="not-hex"))
        mut("bad hex upper", lambda d: d["runs"][0].update(output_sha256="ABCDEF12"))
        mut("size key not allowed", lambda d: d["sizes"].update(giant={"prompt_tps": {"median": 1}}))
        mut("windows path", lambda d: d["config"].update(args=["--pack", "E:\\private\\pack"]))
        mut("absolute path", lambda d: d.update(label="/home/someone/run"))
        mut("private ip 192", lambda d: d.update(label="host 192.168.1.5"))
        mut("private ip 10", lambda d: d.update(label="host 10.0.0.1"))
        mut("private ip 172", lambda d: d.update(label="host 172.16.4.2"))
        mut("loopback", lambda d: d.update(label="127.0.0.1"))
        mut("token sk", lambda d: d["config"]["env"].update(X="sk-abcdefgh12345"))
        mut("token gh", lambda d: d.update(label="ghp_abcdefgh12345"))
        mut("network share", lambda d: d.update(label="\\\\server\\share\\x"))
        mut("two leaks", lambda d: d.update(label="E:\\a 10.1.2.3"))
        mut("schema id", lambda d: d.update(schema="strata-bench/v2"))
        mut("schema id missing", lambda d: d.pop("schema"))
        mut("protocol id", lambda d: d["protocol"].update(id="custom"))
        mut("protocol missing", lambda d: d.pop("protocol"))
        mut("prompt hash", lambda d: d["protocol"]["prompt_sha256"].update({"medium.txt": "0" * 64}))
        mut("prompt unknown", lambda d: d["protocol"]["prompt_sha256"].update({"extra.txt": "0" * 64}))
        mut("probe system", lambda d: d["protocol"].update(probe_system_sha256="0" * 64))
        mut("gprobe system", lambda d: d["protocol"]["gprobe"].update(system_sha256="0" * 64))
        mut("gprobe chars", lambda d: d["protocol"]["gprobe"]["chars"].update({"150": 1}))
        for st in ("running", "incomplete", None, 5, True, "OK"):
            mut(f"status {st!r}", lambda d, st=st: d["validity"].update(status=st))
        mut("status removed", lambda d: d["validity"].pop("status"))
        mut("failure bad kind", lambda d: d["validity"]["failure"].update(kind="meltdown"), failed)
        mut("failure kind missing", lambda d: d["validity"]["failure"].pop("kind"), failed)
        mut("failure removed", lambda d: d["validity"].pop("failure"), failed)
        mut("failure where path", lambda d: d["validity"]["failure"].update(where="E:\\x"), failed)
        mut("failure where free text", lambda d: d["validity"]["failure"].update(where="medium run 1; rm"), failed)
        mut("failure where missing", lambda d: d["validity"]["failure"].pop("where"), failed)
        mut("failure on ok", lambda d: d["validity"].update(failure={"kind": "crash", "where": "medium run 1"}))
        mut("failure not object", lambda d: d["validity"].update(failure="crash"), failed)
        mut("failure extra key", lambda d: d["validity"]["failure"].update(note="x"), failed)
        mut("errors with leak", lambda d: d["validity"].update(error="boom at E:\\x\\y.cu"), failed)
        # standard-v2 (additive): the new fields are closed, paired with the v2 schema, and absent from v1
        mut("v2 schema on v1 protocol", lambda d: d.update(schema="strata-bench/v2"), ok)
        mut("v1 schema on v2 protocol", lambda d: d.update(schema="strata-bench/v1"), v2)
        mut("schema v3", lambda d: d.update(schema="strata-bench/v9"), v2)
        mut("protocol v3", lambda d: d["protocol"].update(id="standard-v9"), v2)
        mut("protocol id a list", lambda d: d["protocol"].update(id=["standard-v2"]), v2)
        mut("protocol id an object", lambda d: d["protocol"].update(id={"a": 1}), v2)
        mut("host relation cloud", lambda d: d["runner"].update(host_relation="cloud"), v2)
        mut("host relation lan", lambda d: d["runner"].update(host_relation="lan"), v2)
        mut("host relation missing", lambda d: d["runner"].pop("host_relation"), v2)
        mut("host relation a list", lambda d: d["runner"].update(host_relation=["lan"]), v2)
        mut("suite bad", lambda d: d["protocol"].update(suite="everything"), v2)
        mut("suite missing", lambda d: d["protocol"].pop("suite"), v2)
        mut("blocks empty", lambda d: d["protocol"].update(blocks=[]), v2)
        mut("blocks bad", lambda d: d["protocol"].update(blocks=["first-token", "free-text"]), v2)
        mut("blocks a string", lambda d: d["protocol"].update(blocks="first-token"), v2)
        mut("blocks nested", lambda d: d["protocol"].update(blocks=[["first-token"]]), v2)
        mut("blocks several", lambda d: d["protocol"].update(blocks=["first-token", "decode-curve"]), v2)
        mut("stream extra key", lambda d: d["runs"][0]["stream"].update(note="x"), v2)
        mut("stream gap extra key", lambda d: d["runs"][0]["stream"].update(gap_ms={"p50": 1, "p99": 2}), v2)
        mut("stream ttft a list", lambda d: d["runs"][0]["stream"].update(ttft_ms=[1]), v2)
        mut("size ttft extra key", lambda d: d["sizes"]["medium"].update(ttft_ms={"mean": 1}), v2)
        mut("stream with a leak", lambda d: d["runs"][0]["stream"].update(ttft_ms="E:\\x"), v2)
        mut("v1 with host relation", lambda d: d["runner"].update(host_relation="lan"))
        mut("v1 with suite", lambda d: d["protocol"].update(suite="custom"))
        mut("v1 with blocks", lambda d: d["protocol"].update(blocks=["first-token"]))
        mut("v1 with stream", lambda d: d["runs"][0].update(stream={"ttft_ms": 1}))
        mut("v1 with size ttft", lambda d: d["sizes"]["medium"].update(ttft_ms={"median": 1}))
        def skip_agent(d):
            d.pop("agent")
            d["protocol"].pop("agent")
            d["protocol"]["skipped"] = [{"block": "agent", "reason": "context_too_small"}]
            d["n_ctx"] = 8192
            d["runs"] = []
        mut("agent skipped", skip_agent, agent)
        mut("agent skipped with data", lambda d: (skip_agent(d), d.update(agent={"sessions": [{"index": 1}]}))[0], agent)
        mut("agent data missing", lambda d: d.pop("agent"), agent)
        mut("agent sessions empty", lambda d: d["agent"].update(sessions=[]), agent)
        mut("agent sessions a string", lambda d: d["agent"].update(sessions="x"), agent)
        mut("agent not in blocks", lambda d: d["protocol"].update(blocks=["first-token"]), agent)
        mut("agent run in a first-token result", lambda d: d["runs"][0].update(size="agent"), v2)
        mut("agent data in a first-token result", lambda d: d.update(agent=copy.deepcopy(agent["agent"])), v2)
        mut("protocol agent turns", lambda d: d["protocol"]["agent"].update(turns=4), agent)
        mut("protocol agent warmup true", lambda d: d["protocol"]["agent"].update(warmup=True), agent)
        mut("protocol agent missing", lambda d: d["protocol"].pop("agent"), agent)
        mut("protocol agent extra", lambda d: d["protocol"]["agent"].update(x=1), agent)
        mut("protocol agent a string", lambda d: d["protocol"].update(agent="x"), agent)
        mut("skipped bad reason", lambda d: d["protocol"].update(skipped=[{"block": "agent", "reason": "slow"}]), agent)
        mut("skipped bad block", lambda d: d["protocol"].update(skipped=[{"block": "chat", "reason": "context_too_small"}]), agent)
        mut("skipped not a list", lambda d: d["protocol"].update(skipped="agent"), agent)
        mut("skipped entry a string", lambda d: d["protocol"].update(skipped=["agent"]), agent)
        mut("skipped free text", lambda d: d["protocol"].update(skipped=[{"block": "agent", "reason": "context_too_small", "note": "x"}]), agent)
        mut("agent extra key", lambda d: d["agent"].update(note="x"), agent)
        mut("agent session extra key", lambda d: d["agent"]["sessions"][0].update(text="x"), agent)
        mut("agent turn six", lambda d: d["agent"]["turns"].update({"6": {}}), agent)
        mut("agent hit pct a list", lambda d: d["agent"]["sessions"][0].update(hit_pct=[1]), agent)
        mut("agent run turn extra", lambda d: d["runs"][0].update(turn=[1]), agent)
        mut("agent prompt hash", lambda d: d["protocol"]["prompt_sha256"].update({"agent_doc_1.txt": "0" * 64}), agent)
        mut("agent prompt unknown", lambda d: d["protocol"]["prompt_sha256"].update({"agent_doc_9.txt": "0" * 64}), agent)
        mut("agent prompt in v1", lambda d: (d.update(schema="strata-bench/v1"), d["protocol"].update(id="standard-v1")), agent)
        mut("v1 with agent", lambda d: d.update(agent={"sessions": [{"index": 1}]}))
        mut("v1 with skipped", lambda d: d["protocol"].update(skipped=[]))
        mut("v1 with protocol agent", lambda d: d["protocol"].update(agent={"turns": 5}))
        mut("v1 with turn", lambda d: d["runs"][0].update(turn=1))
        for where in ("agent run 2 turn 3", "agent warmup 1 turn 5", "agent run 2 turn 6", "agent run 2", "agent run x turn 1", "agent run 1 turn 1; rm"):
            mut(f"where {where}", lambda d, w=where: d["validity"].update(status="failed", failure={"kind": "crash", "where": w}), agent)
        def skip_clients(d):
            d.pop("clients")
            d["protocol"].pop("clients")
            d["protocol"]["skipped"] = [{"block": "clients", "reason": "no_parallel_slots"}]
            d["runs"] = []
        mut("clients skipped", skip_clients, clients)
        mut("clients skipped with data", lambda d: (skip_clients(d), d.update(clients=[{"n": 2}]))[0], clients)
        mut("clients data missing", lambda d: d.pop("clients"), clients)
        mut("clients empty", lambda d: d.update(clients=[]), clients)
        mut("clients not a list", lambda d: d.update(clients={"n": 2}), clients)
        mut("clients row extra key", lambda d: d["clients"][0].update(note="x"), clients)
        mut("clients row a list", lambda d: d["clients"][0].update(errors=[1]), clients)
        mut("clients protocol counts", lambda d: d["protocol"]["clients"].update(counts="2,4"), clients)
        mut("clients protocol rounds true", lambda d: d["protocol"]["clients"].update(rounds=True), clients)
        mut("clients protocol warmup true", lambda d: d["protocol"]["clients"].update(warmup=True), clients)
        mut("clients protocol missing", lambda d: d["protocol"].pop("clients"), clients)
        mut("clients not in blocks", lambda d: d["protocol"].update(blocks=["first-token"]), clients)
        mut("clients skipped bad reason", lambda d: d["protocol"].update(skipped=[{"block": "clients", "reason": "busy"}]), clients)
        mut("clients data in a chat result", lambda d: d.update(clients=copy.deepcopy(clients["clients"])), chat)
        mut("chat data missing", lambda d: d["sizes"].pop("chat"), chat)
        mut("chat data not an object", lambda d: d["sizes"].update(chat=[1]), chat)
        mut("chat protocol tokens", lambda d: d["protocol"]["chat"].update(max_tokens=256), chat)
        mut("chat protocol runs true", lambda d: d["protocol"]["chat"].update(runs=True), chat)
        mut("chat protocol missing", lambda d: d["protocol"].pop("chat"), chat)
        mut("chat not in blocks", lambda d: d["protocol"].update(blocks=["first-token"]), chat)
        mut("chat data in a first-token result", lambda d: d["sizes"].update(chat={"decode_tps": {"median": 1}}), v2)
        mut("chat protocol in a first-token result", lambda d: d["protocol"].update(chat=dict(chat["protocol"]["chat"])), v2)
        mut("client run key a list", lambda d: d["runs"][0].update(client=[1]), clients)
        mut("busy run extra key", lambda d: [r for r in d["runs"] if "error_status" in r][0].update(note="x"), busy)
        mut("v1 with clients", lambda d: d.update(clients=[]))
        mut("v1 with chat size", lambda d: d["sizes"].update(chat={"decode_tps": {"median": 1}}))
        mut("v1 with protocol chat", lambda d: d["protocol"].update(chat={"runs": 9}))
        mut("v1 with protocol clients", lambda d: d["protocol"].update(clients={"n": 1}))
        mut("v1 with run clients", lambda d: d["runs"][0].update(clients=2))
        mut("v1 with run client", lambda d: d["runs"][0].update(client=1))
        mut("v1 with run error status", lambda d: d["runs"][0].update(error_status=503))
        for where in ("clients 4 round 2", "clients 8 warmup 1", "chat run 9", "chat warmup 1", "clients round 2", "clients 4 round", "chat run", "clients 4 turn 2", "clients 1000 round 1"):
            mut(f"where {where}", lambda d, w=where: d["validity"].update(status="failed", failure={"kind": "crash", "where": w}), clients)
        mut("quick with the standard blocks", lambda d: d["protocol"].update(blocks=["first-token", "chat", "agent"]), quick)
        mut("quick with the blocks reordered", lambda d: d["protocol"].update(blocks=["chat", "first-token"]), quick)
        mut("full with the quick blocks", lambda d: d["protocol"].update(blocks=["first-token", "chat"]), full)
        mut("custom with the quick blocks", lambda d: d["protocol"].update(suite="custom"), quick)
        mut("suite a list", lambda d: d["protocol"].update(suite=["quick"]), quick)
        mut("suite an object", lambda d: d["protocol"].update(suite={"quick": 1}), quick)
        mut("suite unknown", lambda d: d["protocol"].update(suite="huge"), quick)
        # numbers are numbers: a string or a boolean in a metric is refused (and cannot reach the dashboard as markup)
        html = "<img src=x onerror=alert(1)>"
        for label, path, base in (("summary median", ("sizes", "medium", "prompt_tps", "median"), ok), ("run timing", ("runs", 0, "timings", "prompt_n"), ok),
                                  ("run tokens", ("runs", 0, "tokens", "prompt"), ok), ("run wall", ("runs", 0, "wall_ms"), ok),
                                  ("run index", ("runs", 0, "index"), ok), ("run usage", ("runs", 0, "usage", "completion_tokens"), ok),
                                  ("stream ttft", ("runs", 0, "stream", "ttft_ms"), v2), ("size ttft", ("sizes", "medium", "ttft_ms", "median"), v2),
                                  ("agent hit", ("agent", "sessions", 0, "hit_pct"), agent), ("agent turn", ("agent", "turns", "1", "ttft_ms", "median"), agent),
                                  ("clients tps", ("clients", 0, "total_tps"), clients), ("clients n", ("clients", 0, "n"), clients),
                                  ("failure status", ("validity", "failure", "http_status"), failed)):
            for kind, value in (("html", html), ("bool", True), ("list", [1]), ("string number", "12")):
                def put(d, path=path, value=value):
                    node = d
                    for key in path[:-1]:
                        node = node[key]
                    node[path[-1]] = value
                mut(f"number {label} {kind}", put, base)
        # an own key only: names every object inherits are not fields
        for key in ("constructor", "toString", "hasOwnProperty", "valueOf", "__proto__"):
            for where, path, base in (("root", (), ok), ("machine", ("machine",), ok), ("runner", ("runner",), ok), ("stream", ("runs", 0, "stream"), v2),
                                      ("agent", ("agent",), agent), ("protocol agent", ("protocol", "agent"), agent), ("client row", ("clients", 0), clients),
                                      ("size", ("sizes", "medium"), ok)):
                def inject(d, path=path, key=key):
                    node = d
                    for step in path:
                        node = node[step]
                    node[key] = {"host": "internal-only.example", "secret": "opaque-secret-123"}
                mut(f"inherited key {key} in {where}", inject, base)
        # containers that are not objects: no exception on either side, the same problems
        for where, path in (("protocol", ("protocol",)), ("prompt hashes", ("protocol", "prompt_sha256")), ("gprobe", ("protocol", "gprobe")), ("validity", ("validity",)),
                            ("runner", ("runner",)), ("sizes", ("sizes",)), ("runs", ("runs",)), ("machine", ("machine",)), ("submission", ("submission",)),
                            ("failure", ("validity", "failure"))):
            for kind, value in (("string", "x"), ("number", 5), ("true", True), ("zero", 0), ("empty string", ""), ("list", [1]), ("empty list", []), ("null", None)):
                def swap(d, path=path, value=value):
                    node = d
                    for step in path[:-1]:
                        node = node[step]
                    node[path[-1]] = value
                mut(f"container {where} as {kind}", swap, failed if where == "failure" else ok)
        for where, path in (("agent", ("agent",)), ("protocol agent", ("protocol", "agent")), ("protocol blocks", ("protocol", "blocks")), ("clients", ("clients",)),
                            ("protocol skipped", ("protocol", "skipped")), ("sizes chat", ("sizes", "chat"))):
            for kind, value in (("string", "x"), ("number", 5), ("true", True), ("list", [1]), ("empty list", []), ("object", {"a": 1})):
                def swap2(d, path=path, value=value):
                    node = d
                    for step in path[:-1]:
                        node = node[step]
                    node[path[-1]] = value
                mut(f"v2 container {where} as {kind}", swap2, full)
        # patterns mean the same thing on both sides: no trailing newline, no non-ASCII digits or word characters
        mut("hash with a newline", lambda d: d["runs"][0].update(request_sha256="abcdef12\n"))
        mut("env key with a newline", lambda d: d["config"]["env"].update({"FOO\n": "1"}))
        mut("where with a newline", lambda d: d["validity"].update(status="failed", failure={"kind": "crash", "where": "medium run 1\n"}))
        mut("where with arabic digits", lambda d: d["validity"].update(status="failed", failure={"kind": "crash", "where": "medium run \u0663"}))
        mut("model file key with accents", lambda d: d["model"].update(files_sha256={"modelo-\u00e7\u00e3o.gguf": "ab" * 32}))
        mut("by with a newline", lambda d: d["submission"].update(by="name\n"))
        mut("leak after a non-ascii letter", lambda d: d.update(label="\u00e9/tmp/"))
        mut("share after a non-ascii letter", lambda d: d.update(label="\\\u00e9\\"))
        mut("ip after a non-ascii letter", lambda d: d.update(label="\u00e9 10.1.2.3 \u00e9"))
        mut("status with a newline", lambda d: d["validity"].update(status="a\nb"))
        mut("protocol id with a tab", lambda d: d["protocol"].update(id="standard\tv1"))
        # the closed skip pairs and the content a block promises
        mut("skip pair wrong", lambda d: d["protocol"].update(skipped=[{"block": "agent", "reason": "no_parallel_slots"}]), agent)
        mut("skip no stream timings", lambda d: d["protocol"].update(skipped=[{"block": "clients", "reason": "no_stream_timings"}]), clients)
        mut("decode-curve block", lambda d: d["protocol"].update(blocks=d["protocol"]["blocks"] + ["decode-curve"]), v2)
        mut("first-token without content", lambda d: d.update(runs=[], sizes={}), v2)
        mut("first-token without ttft", lambda d: [z.pop("ttft_ms", None) for z in d["sizes"].values()], v2)
        mut("first-token without streams", lambda d: [r.pop("stream", None) for r in d["runs"]], v2)
        mut("chat without ttft", lambda d: d["sizes"]["chat"].pop("ttft_ms"), chat)
        mut("chat missing a run", lambda d: d["runs"].pop(), chat)
        mut("agent missing a session", lambda d: d["agent"]["sessions"].pop(), agent)
        mut("agent missing a run", lambda d: d["runs"].pop(), agent)
        mut("clients missing a row", lambda d: d["clients"].pop(), clients)
        mut("clients wrong n", lambda d: d["clients"][0].update(n=3), clients)
        mut("clients wrong requests", lambda d: d["clients"][1].update(requests=9), clients)
        mut("clients reordered", lambda d: d["clients"].reverse(), clients)
        mut("full emptied", lambda d: d.update(runs=[], sizes={"chat": {}}, agent={"sessions": [{}, {}, {}]}, clients=[{}]), full)
        # the closed values of a run, and no text in them
        for key, value in (("finish_reason", "internal-host.example:opaque-secret"), ("finish_reason", "<b>x</b>"), ("finish_reason", True), ("finish_reason", 5), ("finish_reason", {"a": 1}),
                           ("output_check", "<b>x</b>"), ("output_check", 1), ("kind", "x"), ("kind", None), ("size", "x"), ("size", None), ("size", ["medium"])):
            mut(f"run {key} {value!r}", lambda d, key=key, value=value: d["runs"][0].update({key: value}))
        for value in ("length", "tool_calls", "other", None):
            mut(f"run finish_reason {value!r} is fine", lambda d, value=value: d["runs"][0].update(finish_reason=value))
        # a lone surrogate (it cannot be UTF-8; JavaScript would escape it where Python would not), and a proper pair
        for name, text in (("path", "\ud800C:\\x"), ("ip", "\ud80010.1.2.3"), ("token", "\ud800sk-abcdefgh1234"), ("low", "\udc00 /usr/lib/x/"), ("plain", "\ud800")):
            mut(f"lone surrogate {name}", lambda d, text=text: d.update(label=text))
        mut("lone surrogate in a key", lambda d: d["config"]["env"].update({"\ud800": "1"}))
        mut("surrogate pair is fine", lambda d: d.update(label="ok \U0001F600"))
        # messages never echo an exotic value: the same text whatever the value
        for value in (1.0, -0.0, 1e22, "\u0085", "a\u2028b", 12345678901234567890, "x" * 60):
            mut(f"status {value!r} message", lambda d, value=value: d["validity"].update(status=value))
            mut(f"protocol id {value!r} message", lambda d, value=value: d["protocol"].update(id=value))
        mut("extra keys that look like numbers", lambda d: d.update({"2": "x", "1": "y", "10": "z", "b": 1, "a": 1}))
        # a block that names itself but is a shell: the runs must be the requests the block promises
        mut("clients without its runs", lambda d: d.update(runs=[r for r in d["runs"] if r["size"] != "clients"]), clients)
        mut("agent runs all the same request", lambda d: [r.update(index=1, turn=1) for r in d["runs"] if r["size"] == "agent"], agent)
        mut("agent sessions empty objects", lambda d: d["agent"].update(sessions=[{}, {}, {}]), agent)
        mut("agent sessions without an index", lambda d: [x.pop("index") for x in d["agent"]["sessions"]], agent)
        mut("agent sessions same index", lambda d: [x.update(index=1) for x in d["agent"]["sessions"]], agent)
        mut("agent run turn out of range", lambda d: [r for r in d["runs"] if r["size"] == "agent"][-1].update(turn=6), agent)
        mut("agent one run replaced by another", lambda d: d["runs"].__setitem__(d["runs"].index([r for r in d["runs"] if r["size"] == "agent" and r["kind"] == "run"][0]), copy.deepcopy([r for r in d["runs"] if r["size"] == "agent" and r["kind"] == "run"][1])), agent)
        mut("agent run without a stream", lambda d: [r for r in d["runs"] if r["size"] == "agent" and r["kind"] == "run"][0].pop("stream"), agent)
        mut("agent run with a null ttft", lambda d: [r for r in d["runs"] if r["size"] == "agent" and r["kind"] == "run"][0]["stream"].update(ttft_ms=None), agent)
        mut("all ttft null", lambda d: [r["stream"].update(ttft_ms=None) for r in d["runs"] if "stream" in r], v2)
        mut("size ttft summary empty", lambda d: [z.update(ttft_ms={}) for z in d["sizes"].values() if "ttft_ms" in z], v2)
        mut("size ttft summary without runs", lambda d: d.update(runs=[r for r in d["runs"] if r["size"] != "medium"]), v2)
        mut("chat duplicate run", lambda d: [r for r in d["runs"] if r["size"] == "chat" and r["kind"] == "run"][1].update(index=1), chat)
        mut("chat run index out of range", lambda d: [r for r in d["runs"] if r["size"] == "chat" and r["kind"] == "run"][0].update(index=10), chat)
        mut("chat median null", lambda d: d["sizes"]["chat"]["ttft_ms"].update(median=None), chat)
        mut("clients duplicate request", lambda d: [r for r in d["runs"] if r["size"] == "clients" and r["kind"] == "run"][1].update(client=1, index=1, clients=2), clients)
        mut("clients errors do not match", lambda d: d["clients"][0].update(errors=1), clients)
        mut("clients row missing a key", lambda d: d["clients"][0].pop("total_tps"), clients)
        mut("clients refusal with a 503", lambda d: [r for r in d["runs"] if "error_status" in r and r["kind"] == "run"][0].update(error_status=503), busy)
        mut("clients refusal that has a stream", lambda d: [r for r in d["runs"] if "error_status" in r and r["kind"] == "run"][0].update(stream={"ttft_ms": 1}), busy)
        mut("clients warm-up refusal with a 503", lambda d: [r for r in d["runs"] if "error_status" in r and r["kind"] == "warmup"][0].update(error_status=503), busy)
        mut("clients warm-up refusal that has a stream", lambda d: [r for r in d["runs"] if "error_status" in r and r["kind"] == "warmup"][0].update(stream={"ttft_ms": 1}), busy)
        mut("clients extra run", lambda d: d["runs"].append(copy.deepcopy([r for r in d["runs"] if r["size"] == "clients" and r["kind"] == "run"][0])), clients)
        mut("agent skip with a big context", lambda d: (skip_agent(d), d.update(n_ctx=32768))[0], agent)
        mut("agent skip with a text context", lambda d: (skip_agent(d), d.update(n_ctx="8192"))[0], agent)
        mut("agent skip with a null context", lambda d: (skip_agent(d), d.update(n_ctx=None))[0], agent)
        mut("agent skip at the limit", lambda d: (skip_agent(d), d.update(n_ctx=16384))[0], agent)
        mut("agent skip just under the limit", lambda d: (skip_agent(d), d.update(n_ctx=16383))[0], agent)
        # the scout's findings: a leak is judged on the decoded text, a credential flag keeps no value, numbers stay in range, health agrees with itself, nesting is bounded
        for name, text in (("newline then token", "\nsk-abcdefgh12345"), ("newline then path", "\n/home/alice/secret"), ("newline then ip", "\n10.1.2.3"), ("nul then token", "\x00sk-abcdefgh12345"),
                           ("tab then token", "\tsk-abcdefgh12345"), ("letters then token", "xsk-abcdefgh12345 sk-abcdefgh12345"), ("unc share", "\\\\server\\share\\x"), ("windows path", "see E:\\private\\x")):
            mut(f"leak {name}", lambda d, text=text: d.update(label=text))
        mut("leak in a key", lambda d: d["config"]["env"].update({"/home/alice/x/": "1"}))
        mut("leak in a list", lambda d: d["config"].update(args=["--a", "\nsk-abcdefgh12345"]))
        mut("leaks in two keys, numeric names", lambda d: d.update({"2": "/alpha/secret/", "1": "/beta/secret/"}))
        mut("two leak kinds", lambda d: d.update(label="\n10.1.2.3 \nsk-abcdefgh12345 /home/alice/x/"))
        for flag in (["--api-key", "opaque-demo-secret"], ["--host", "gpu-box.internal"], ["--token=abc"], ["--endpoint=http://example.com"], ["--hf-token", "x"], ["--bind", "0.0.0.0"]):
            mut(f"args carry {flag[0]}", lambda d, flag=flag: d["config"]["args"].extend(flag))
        for flag in (["--api-key", "<redacted>"], ["--host=<host>"], ["--token=<redacted>"], ["--api-key"], ["--api-key", "--max-context"], ["--proxy", "<host>", "--kv", "int8"]):
            mut(f"args placeholder {flag[0]} {len(flag)} is fine", lambda d, flag=flag: d["config"]["args"].extend(flag))
        for name, value in (("integer too big", 10 ** 400), ("small", 12), ("negative huge", -10 ** 400)):
            for where, setter in (("n_ctx", lambda d, v: d.update(n_ctx=v)), ("status", lambda d, v: d["validity"].update(status=v)), ("protocol id", lambda d, v: d["protocol"].update(id=v)),
                                  ("run index", lambda d, v: d["runs"][0].update(index=v)), ("machine ram", lambda d, v: d["machine"].update(ram_gb=v)), ("agent index", None)):
                if setter is not None:
                    mut(f"number {name} in {where}", lambda d, setter=setter, value=value: setter(d, value))
        mut("agent index too big", lambda d: d["agent"]["sessions"][0].update(index=10 ** 400), agent)
        mut("agent run turn too big", lambda d: [r for r in d["runs"] if r["size"] == "agent" and r["kind"] == "run"][0].update(turn=10 ** 400), agent)
        mut("clients client too big", lambda d: [r for r in d["runs"] if r["size"] == "clients" and r["kind"] == "run"][0].update(client=10 ** 400), clients)
        mut("agent index beyond exact", lambda d: d["agent"]["sessions"][0].update(index=2 ** 60), agent)
        # a block that names itself must carry what a finished request carries
        mut("agent minimal shell", lambda d: (d.update(agent={"sessions": [{"index": i, "hit_pct": None, "reread_tokens": None, "new_tokens": None} for i in (1, 2, 3)]}),
                                              [r.clear() or r.update(size="agent", kind="run", index=i, turn=t, stream={"ttft_ms": 1}) for r in [] for i in () for t in ()]), agent)
        def shell(d):
            for r in d["runs"]:
                keep = {k: r[k] for k in ("size", "kind", "index", "turn", "clients", "client") if k in r}
                r.clear()
                r.update(keep, stream={"ttft_ms": 1})
            for z in d["sizes"].values():
                for k in list(z):
                    z[k] = {"median": 1} if k == "ttft_ms" else z[k]
        mut("v2 requests with only a first-token time", shell, v2)
        mut("full requests with only a first-token time", lambda d: (shell(d), d.update(agent={"sessions": [{"index": i, "hit_pct": None, "reread_tokens": None, "new_tokens": None} for i in (1, 2, 3)]})), full)
        mut("run without wall time", lambda d: [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].pop("wall_ms"), v2)
        mut("run without timings", lambda d: [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].update(timings={}), v2)
        mut("run without tokens", lambda d: [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].pop("tokens"), v2)
        mut("run without a request hash", lambda d: [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].pop("request_sha256"), v2)
        mut("size without prompt speed", lambda d: d["sizes"]["medium"].pop("prompt_tps"), v2)
        mut("agent turns missing", lambda d: d["agent"]["turns"].pop("3"), agent)
        mut("agent hit summary missing", lambda d: d["agent"].pop("hit_pct"), agent)
        mut("agent session hit null", lambda d: d["agent"]["sessions"][0].update(hit_pct=None), agent)
        mut("clients rounds null", lambda d: d["clients"][0].update(rounds=None), clients)
        mut("clients rounds 999", lambda d: d["clients"][0].update(rounds=999), clients)
        mut("clients metric null with answers", lambda d: d["clients"][0].update(total_tps=None), clients)
        mut("clients metric with no answers", lambda d: d["clients"][0].update(errors=d["clients"][0]["requests"]), clients)
        # health agrees with itself
        mut("garbage run with status ok", lambda d: [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].update(output_check="garbage"), v2)
        mut("garbage run with a failed result", lambda d: (d["validity"].update(status="failed", failure={"kind": "garbage", "where": "medium run 1"}), [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].update(output_check="garbage")), v2)
        mut("garbage run with a crash failure", lambda d: (d["validity"].update(status="failed", failure={"kind": "crash", "where": "medium run 1"}), [r for r in d["runs"] if r["size"] == "medium" and r["kind"] == "run"][0].update(output_check="garbage")), v2)
        mut("refusal with status ok", lambda d: d["validity"].update(status="ok", warnings=[]), busy)
        mut("ok with a warning", lambda d: d["validity"].update(warnings=["x"]), v2)
        mut("warnings without a warning", lambda d: d["validity"].update(status="warnings", warnings=[]), v2)
        mut("warnings with a warning", lambda d: d["validity"].update(status="warnings", warnings=["x"]), v2)
        mut("ok with an error text", lambda d: d["validity"].update(error="the server reported that it ran out of memory"), v2)
        # nesting is bounded without recursion
        for depth in (30, 200, 700):
            def deep(d, depth=depth):
                node = leaf = {}
                for _ in range(depth):
                    leaf["x"] = {}
                    leaf = leaf["x"]
                d["unexpected"] = node
            mut(f"nested {depth} deep", deep)
            mut(f"nested {depth} deep inside a run", lambda d, deep=deep: deep(d["runs"][0]))
        # declared text is limited: a private hostname is a leak, and no string is longer than the cap
        for name, text in (("hostname internal", "gpu-box.internal"), ("hostname upper", "GPU-BOX.INTERNAL"), ("hostname in a sentence", "run on gpu-box.lan today"), ("hostname corp", "a.b.corp"),
                           ("hostname local", "rig.local"), ("hostname with a dot after", "rig.home.")):
            mut(f"leak {name}", lambda d, text=text: d.update(label=text))
        for name, text in (("not a hostname localhost", "my.localhost"), ("not a hostname homepage", "x.homepage.com"), ("a version", "Strata 0.1.43.1"), ("200 chars", "a" * 200), ("150 emoji", "\U0001F600" * 150)):
            mut(f"label {name} is fine", lambda d, text=text: d.update(label=text))
        for name, text in (("201 chars", "a" * 201), ("201 emoji", "\U0001F600" * 201), ("1000 chars", "b" * 1000)):
            mut(f"label {name}", lambda d, text=text: d.update(label=text))
        mut("key of 201 chars", lambda d: d["config"]["env"].update({"K" * 201: "1"}))
        mut("long string in a list", lambda d: d["config"].update(args=["--a", "x" * 300]))
        mut("long string and a leak", lambda d: d.update(label="y" * 300 + " 10.1.2.3"))
        mut("v2 prompt hash", lambda d: d["protocol"]["prompt_sha256"].update({"medium.txt": "0" * 64}), v2)
        mut("unicode label", lambda d: d.update(label="résultat ✓ 测试"))
        mut("quote in label with leak", lambda d: d.update(label="it's /usr/local/x"))
        # standard-v3: the needle and quality blocks, the speed source, and the fields older results must not carry
        mut("v3 needle skipped", lambda d: replace_doc(d, skip_needle(v3)), v3)
        mut("v3 needle skipped at the limit", lambda d: replace_doc(d, skip_needle(v3, 32768)), v3)
        mut("v3 needle skipped with a text context", lambda d: replace_doc(d, skip_needle(v3, "8192")), v3)
        mut("v3 needle skipped with data", lambda d: (replace_doc(d, skip_needle(v3)), d.update(needle=copy.deepcopy(v3["needle"]))), v3)
        mut("v3 needle skipped with runs", lambda d: (replace_doc(d, skip_needle(v3)), d["runs"].append(copy.deepcopy(v3["runs"][-1]))), v3)
        mut("v3 needle skipped bad reason", lambda d: (replace_doc(d, skip_needle(v3)), d["protocol"].update(skipped=[{"block": "needle", "reason": "quality_result_missing"}])), v3)
        mut("v3 quality skipped", lambda d: replace_doc(d, skip_quality(v3)), v3)
        mut("v3 quality skipped with data", lambda d: (replace_doc(d, skip_quality(v3)), d.update(quality=copy.deepcopy(v3["quality"]))), v3)
        mut("v3 quality skipped bad reason", lambda d: (replace_doc(d, skip_quality(v3)), d["protocol"].update(skipped=[{"block": "quality", "reason": "context_too_small"}])), v3)
        mut("v3 both skipped", lambda d: replace_doc(d, skip_needle(skip_quality(v3))) or d["protocol"].update(skipped=[{"block": "needle", "reason": "context_too_small"}, {"block": "quality", "reason": "quality_result_missing"}]), v3)
        mut("v3 needle missing", lambda d: d.pop("needle"), v3)
        mut("v3 quality missing", lambda d: d.pop("quality"), v3)
        mut("v3 stream decode missing", lambda d: d["runs"][-1]["stream"].pop("decode_tps"), v3s)
        mut("v3 stream with timings", lambda d: d["runs"][0].update(timings={"prompt_n": 1}), v3s)
        mut("v3 stream empty timings", lambda d: [r.update(timings={}) for r in d["runs"]], v3s)
        mut("v3 stream null timings", lambda d: d["runs"][0].update(timings=None), v3s)
        mut("v3 stream list timings", lambda d: d["runs"][-1].update(timings=[]), v3s)
        for where in ("needle calibration", "needle run 1", "needle run 3", "needle calibration 1", "needle run", "needle", "needle warmup 2", "needle run 1000"):
            mut(f"v3 where {where}", lambda d, w=where: d["validity"].update(status="failed", failure={"kind": "crash", "where": w}), v3)
        mut("v3 stream decode null", lambda d: d["runs"][-1]["stream"].update(decode_tps=None), v3s)
        mut("v3 engine run says stream", lambda d: d["runs"][0].update(speed_source="stream"), v3)
        mut("v3 stream run says engine", lambda d: d["runs"][0].update(speed_source="engine"), v3s)
        mut("v3 speed source missing", lambda d: d["protocol"].pop("speed_source"), v3)
        mut("v3 speed source bad", lambda d: d["protocol"].update(speed_source="timings"), v3)
        mut("v3 speed source a list", lambda d: d["protocol"].update(speed_source=["engine"]), v3)
        mut("v3 run speed source missing", lambda d: d["runs"][-1].pop("speed_source"), v3)
        mut("v3 run speed source bad", lambda d: d["runs"][0].update(speed_source="x"), v3)
        mut("v3 run without timings", lambda d: d["runs"][-1].pop("timings"), v3)
        for name, fn in (("found above codes", lambda d: d["needle"].update(found=10)), ("codes", lambda d: d["needle"].update(codes=8)), ("seeds", lambda d: d["needle"].update(seeds=4)),
                         ("found negative", lambda d: d["needle"].update(found=-1)), ("found zero", lambda d: d["needle"].update(found=0)),
                         ("found true", lambda d: d["needle"].update(found=True)), ("summary empty", lambda d: d["needle"].update(prompt_tokens={})),
                         ("summary a list", lambda d: d["needle"].update(wall_ms=[1])), ("extra key", lambda d: d["needle"].update(answer="x")),
                         ("run found", lambda d: d["runs"][-1]["needle"].update(found=4)), ("run seed", lambda d: d["runs"][-1]["needle"].update(seed=1)),
                         ("run codes", lambda d: d["runs"][-1]["needle"].update(codes=2)), ("run extra key", lambda d: d["runs"][-1]["needle"].update(answer="x")),
                         ("run needle removed", lambda d: d["runs"][-1].pop("needle")), ("run needle a string", lambda d: d["runs"][-1].update(needle="x")),
                         ("run needle on chat", lambda d: d["runs"][0].update(needle={"seed": 1})), ("one seed missing", lambda d: d["runs"].pop()),
                         ("seed twice", lambda d: d["runs"][-1].update(index=1)), ("warmup", lambda d: d["runs"][-1].update(kind="warmup")),
                         ("index a string", lambda d: d["runs"][-1].update(index="3")), ("needle a list", lambda d: d.update(needle=[1])),
                         ("protocol seeds", lambda d: d["protocol"]["needle"].update(seeds=2)), ("protocol tokens", lambda d: d["protocol"]["needle"].update(max_tokens=64)),
                         ("protocol missing", lambda d: d["protocol"].pop("needle")), ("protocol extra", lambda d: d["protocol"]["needle"].update(x=1)),
                         ("protocol a string", lambda d: d["protocol"].update(needle="x"))):
            mut(f"v3 needle {name}", fn, v3)
        for name, fn in (("summary found above the run sum", lambda d: d["needle"].update(found=9)), ("summary found below the run sum", lambda d: d["needle"].update(found=7)),
                         ("summary found a fraction", lambda d: d["needle"].update(found=8.5)), ("summary codes a fraction", lambda d: d["needle"].update(codes=9.5)),
                         ("summary seeds a fraction", lambda d: d["needle"].update(seeds=3.5)), ("run found a fraction", lambda d: d["runs"][-1]["needle"].update(found=1.5)),
                         ("summary target differs", lambda d: d["needle"].update(target_tokens=30000)), ("run target differs", lambda d: d["runs"][-1]["needle"].update(target_tokens=27000)),
                         ("run sum accepted", lambda d: (d["needle"].update(found=9), [r["needle"].update(found=3) for r in d["runs"] if r["size"] == "needle"])),
                         ("failed item an object", lambda d: d["quality"]["failed"].__setitem__(0, {"id": "q003"})), ("failed item a list", lambda d: d["quality"]["failed"].__setitem__(0, ["q003"])),
                         ("failed item null", lambda d: d["quality"]["failed"].__setitem__(0, None))):
            mut(f"v3 round1 {name}", fn, v3)
        for name, fn in (("n", lambda d: d["quality"].update(n=131)), ("right", lambda d: d["quality"].update(right=112)), ("right above n", lambda d: d["quality"].update(right=131, failed=[])),
                         ("instrument right", lambda d: d["quality"]["instruments"]["mfc"].update(right=121)), ("failed empty with units wrong", lambda d: d["quality"].update(failed=[])),
                         ("failed repeats", lambda d: d["quality"].update(failed=["q003", "q003"])),
                         ("failed above n_cases", lambda d: (d["quality"]["instruments"]["mfc"].update(right=90), d["quality"].update(right=99, failed=["q%03d" % i for i in range(1, 22)]))),
                         ("failed above n - right", lambda d: (d["quality"]["instruments"]["goldset"].update(right=10), d["quality"]["instruments"]["mfc"].update(right=119), d["quality"].update(right=129, failed=["q001", "q002"]))),
                         ("failed with all right", lambda d: (d["quality"]["instruments"]["goldset"].update(right=10), d["quality"]["instruments"]["mfc"].update(right=120), d["quality"].update(right=130))),
                         ("n_cases off", lambda d: d["quality"].update(n_cases=21)), ("n_cases missing", lambda d: d["quality"].pop("n_cases")), ("n_cases fraction", lambda d: d["quality"].update(n_cases=20.5)),
                         ("cases missing", lambda d: d["quality"]["instruments"]["mfc"].pop("cases")), ("cases zero", lambda d: d["quality"]["instruments"]["mfc"].update(cases=0)),
                         ("cases fraction", lambda d: d["quality"]["instruments"]["mfc"].update(cases=10.5)), ("cases string", lambda d: d["quality"]["instruments"]["mfc"].update(cases="10")),
                         ("unit missing", lambda d: d["quality"]["instruments"]["mfc"].pop("unit")), ("unit unknown", lambda d: d["quality"]["instruments"]["mfc"].update(unit="item")),
                         ("unit case n not cases", lambda d: d["quality"]["instruments"]["mfc"].update(unit="case")),
                         ("unit question n below cases", lambda d: d["quality"]["instruments"]["goldset"].update(unit="question", cases=11)),
                         ("runner commit a list", lambda d: d["quality"]["runner"].update(commit=["x"])), ("failed a string", lambda d: d["quality"].update(failed="q003")),
                         ("failed word", lambda d: d["quality"]["failed"].__setitem__(0, "case three")), ("failed q03", lambda d: d["quality"]["failed"].__setitem__(0, "q03")),
                         ("failed q00003", lambda d: d["quality"]["failed"].__setitem__(0, "q00003")), ("failed newline", lambda d: d["quality"]["failed"].__setitem__(0, "q003\n")),
                         ("failed arabic digits", lambda d: d["quality"]["failed"].__setitem__(0, "q٣٣٣")), ("failed number", lambda d: d["quality"]["failed"].__setitem__(0, 3)),
                         ("no instruments", lambda d: d["quality"].update(instruments={})), ("instruments a list", lambda d: d["quality"].update(instruments=[1])),
                         ("instrument bad name", lambda d: d["quality"]["instruments"].update({"Bad Name": {"n": 0, "right": 0, "cases": 1, "unit": "case"}})),
                         ("instrument extra key", lambda d: d["quality"]["instruments"]["mfc"].update(prompt="x")), ("hash missing", lambda d: d["quality"].pop("cases_sha256")),
                         ("hash bad", lambda d: d["quality"].update(cases_sha256="not-hex")), ("n fraction", lambda d: d["quality"].update(n=20.5)),
                         ("n negative", lambda d: d["quality"].update(n=-20, right=-17)), ("n true", lambda d: d["quality"].update(n=True)),
                         ("extra model", lambda d: d["quality"].update(model={"family": "x"})), ("extra ran_at", lambda d: d["quality"].update(ran_at="2026-11-01")),
                         ("runner extra", lambda d: d["quality"]["runner"].update(host="x")), ("quality a string", lambda d: d.update(quality="x")),
                         ("all right", lambda d: d["quality"].update(right=130, instruments={"goldset": {"n": 10, "right": 10, "cases": 10, "unit": "case"}, "mfc": {"n": 120, "right": 120, "cases": 10, "unit": "question"}}, failed=[])),
                         ("one instrument", lambda d: d["quality"].update(n=20, right=17, instruments={"goldset": {"n": 20, "right": 17, "cases": 20, "unit": "case"}})),
                         ("one case two questions wrong", lambda d: d["quality"].update(n=4, n_cases=1, right=2, instruments={"mfc": {"n": 4, "right": 2, "cases": 1, "unit": "question"}}, failed=["q002"])),
                         ("runner commit dirty", lambda d: d["quality"]["runner"].update(commit="abc1234+dirty")),
                         ("protocol scoring", lambda d: d["protocol"]["quality"].update(scoring="judge")), ("protocol temperature false", lambda d: d["protocol"]["quality"].update(temperature=False)),
                         ("protocol missing", lambda d: d["protocol"].pop("quality")), ("protocol extra", lambda d: d["protocol"]["quality"].update(x=1))):
            mut(f"v3 quality {name}", fn, v3)
        for name, fn in (("suite quick", lambda d: d["protocol"].update(suite="quick")), ("suite custom", lambda d: d["protocol"].update(suite="custom")),
                         ("suite missing", lambda d: d["protocol"].pop("suite")), ("suite a list", lambda d: d["protocol"].update(suite=["decide"])),
                         ("blocks quick", lambda d: d["protocol"].update(blocks=["first-token", "chat"])), ("blocks reordered", lambda d: d["protocol"].update(blocks=["first-token", "chat", "quality", "needle"])),
                         ("blocks with agent", lambda d: d["protocol"].update(blocks=["first-token", "chat", "agent", "needle", "quality"])),
                         ("blocks without quality", lambda d: d["protocol"].update(blocks=["first-token", "chat", "needle"])),
                         ("agent data", lambda d: d["protocol"].update(agent=dict(schema.AGENT_PROTOCOL))), ("clients data", lambda d: d.update(clients=[])),
                         ("host relation missing", lambda d: d["runner"].pop("host_relation")), ("on the v2 schema", lambda d: d.update(schema="strata-bench/v2")),
                         ("on the v1 schema", lambda d: d.update(schema="strata-bench/v1")), ("v2 protocol id", lambda d: d["protocol"].update(id="standard-v2")),
                         ("needle size in sizes", lambda d: d["sizes"].update(needle={"decode_tps": {"median": 1}})), ("sizes with xlong", lambda d: d["sizes"].update(xlong={"decode_tps": {"median": 1}})),
                         ("sizes without long", lambda d: d["sizes"].pop("long")), ("prompt hash", lambda d: d["protocol"]["prompt_sha256"].update({"medium.txt": "0" * 64})),
                         ("failed in needle", lambda d: d["validity"].update(status="failed", failure={"kind": "oom", "where": "needle run 2"}) or d["runs"].pop()),
                         ("failed in needle warmup", lambda d: d["validity"].update(status="failed", failure={"kind": "oom", "where": "needle warmup 1"})),
                         ("failed without speed source", lambda d: d["validity"].update(status="failed", failure={"kind": "crash", "where": "medium run 1"}) or d["protocol"].pop("speed_source"))):
            mut(f"v3 {name}", fn, v3)
        for path, fn in (("needle", lambda d: d.update(needle=copy.deepcopy(v3["needle"]))), ("quality", lambda d: d.update(quality=copy.deepcopy(v3["quality"]))),
                         ("protocol needle", lambda d: d["protocol"].update(needle=dict(schema.NEEDLE_PROTOCOL))),
                         ("protocol quality", lambda d: d["protocol"].update(quality=dict(schema.QUALITY_PROTOCOL))),
                         ("protocol speed source", lambda d: d["protocol"].update(speed_source="engine")),
                         ("run needle", lambda d: d["runs"][0].update(needle={"seed": 1})), ("run speed source", lambda d: d["runs"][0].update(speed_source="engine")),
                         ("needle run", lambda d: d["runs"].append(copy.deepcopy(v3["runs"][-1]))),
                         ("stream decode", lambda d: d["runs"][0].setdefault("stream", {}).update(decode_tps=1)), ("stream prompt", lambda d: d["runs"][0].setdefault("stream", {}).update(prompt_tps=1)),
                         ("suite decide", lambda d: d["protocol"].update(suite="decide", blocks=["first-token", "chat"])),
                         ("block needle", lambda d: d["protocol"].update(blocks=["first-token", "chat", "needle"])),
                         ("block quality", lambda d: d["protocol"].update(suite="custom", blocks=["first-token", "quality"]))):
            mut(f"v1 with {path}", fn)
            mut(f"v2 with {path}", fn, quick)
        return [{"name": k, "doc": v} for k, v in out.items()]

    def test_javascript_returns_exactly_the_python_problems_on_every_case(self):
        cases = self.cases()
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "cases.json").write_text(json.dumps(cases))
        r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "run_cases.mjs"), str(tmp / "cases.json"), str(ROOT / "docs" / "schema.json")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        js = json.loads(r.stdout)
        for c, got in zip(cases, js):
            self.assertEqual(got, validate.problems(c["doc"]), c["name"])
        self.assertGreater(sum(1 for c in cases if validate.problems(c["doc"])), 30)        # the tampering cases really are rejected
        self.assertEqual([c["name"] for c in cases if not validate.problems(c["doc"])], ["ok", "failed", "warnings", "v2 ok", "v2 failed", "v2 agent ok", "v2 agent failed", "v2 chat ok", "v2 clients ok", "v2 clients busy", "v2 clients failed", "v2 quick", "v2 full", "v3 engine", "v3 stream", "by set", "by 39 chars", "machine id set", "host relation lan", "agent skipped", "where agent run 2 turn 3", "where agent warmup 1 turn 5", "clients skipped", "where clients 4 round 2", "where clients 8 warmup 1", "where chat run 9", "where chat warmup 1", "custom with the quick blocks", "container runs as empty list", "v2 container protocol skipped as empty list", "share after a non-ascii letter", "run finish_reason 'length' is fine", "run finish_reason 'tool_calls' is fine", "run finish_reason 'other' is fine", "run finish_reason None is fine", "surrogate pair is fine", "agent skip just under the limit", "args placeholder --api-key 2 is fine", "args placeholder --host=<host> 1 is fine", "args placeholder --token=<redacted> 1 is fine", "args placeholder --api-key 1 is fine", "args placeholder --proxy 4 is fine", "number small in n_ctx", "number small in run index", "number small in machine ram", "garbage run with a failed result", "garbage run with a crash failure", "warnings with a warning", "label not a hostname localhost is fine", "label not a hostname homepage is fine", "label a version is fine", "label 200 chars is fine", "label 150 emoji is fine", "unicode label", "v3 needle skipped", "v3 quality skipped", "v3 both skipped", "v3 stream empty timings", "v3 where needle calibration", "v3 where needle run 1", "v3 where needle run 3", "v3 round1 run sum accepted", "v3 quality all right", "v3 quality one instrument", "v3 quality one case two questions wrong", "v3 quality runner commit dirty", "v3 sizes with xlong", "v3 sizes without long", "v3 failed in needle", "v3 failed without speed source"])     # and only genuine results (a non-ASCII label is fine) pass

    def test_the_profile_rule_is_the_same_in_javascript_and_python(self):
        """The sizes of a result are exactly its profile's: standard-v1 is probe, medium, long, xlong; v2 is quick, standard or full. The upload page and the Worker run the JS gate."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        v2 = core.PROTOCOL_V2
        docs = {
            "v1 profile": real(tmp, "p1", sizes=("probe", "medium", "long", "xlong")),
            "v1 medium only": real(tmp, "p2", sizes=("medium",)),
            "v1 gprobe only": real(tmp, "p3", sizes=("gprobe",)),
            "v1 profile plus gprobe": real(tmp, "p4", sizes=("probe", "medium", "long", "xlong", "gprobe")),
            "v1 failed medium only": real(tmp, "p5", mode="crash", sizes=("medium",)),
            "v2 quick": real(tmp, "p6", sizes=("medium",), run_kw={"protocol": v2, "suite": "quick"}),
            "v2 standard": real(tmp, "p7", sizes=("medium",), run_kw={"protocol": v2, "suite": "standard"}),
            "v2 full": real(tmp, "p8", sizes=("medium",), run_kw={"protocol": v2, "suite": "full"}),
            "v2 custom": real(tmp, "p9", sizes=("medium", "probe"), run_kw={"protocol": v2}),
        }
        v3 = v3_from(docs["v2 quick"])
        docs["v3 decide"] = v3
        docs["v3 decide stream"] = to_stream(v3)
        docs["v3 with xlong"] = copy.deepcopy(v3)
        docs["v3 with xlong"]["sizes"]["xlong"] = {"decode_tps": {"median": 1}}
        docs["v3 without long"] = copy.deepcopy(v3)
        docs["v3 without long"]["sizes"].pop("long")
        docs["v3 suite quick"] = copy.deepcopy(v3)
        docs["v3 suite quick"]["protocol"]["suite"] = "quick"
        docs["v3 failed medium only"] = copy.deepcopy(v3)
        docs["v3 failed medium only"]["sizes"].pop("long")
        docs["v3 failed medium only"]["validity"].update(status="failed", failure={"kind": "crash", "where": "needle run 1"})
        (tmp / "cases.json").write_text(json.dumps([{"name": n, "doc": d, "gate": True} for n, d in docs.items()]))
        r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "run_cases.mjs"), str(tmp / "cases.json"), str(ROOT / "docs" / "schema.json")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        for (name, doc), got in zip(docs.items(), json.loads(r.stdout)):
            self.assertEqual(got, validate.gate(doc), name)
        accepted = [n for n, d in docs.items() if not validate.gate(d)]
        self.assertEqual(accepted, ["v1 profile", "v1 failed medium only", "v2 quick", "v2 standard", "v2 full", "v3 decide", "v3 decide stream", "v3 failed medium only"])
        self.assertEqual(validate.gate(docs["v3 with xlong"]), ["sizes must be exactly chat, medium, long for the decide suite (found chat, long, medium, xlong)"])
        self.assertEqual(validate.gate(docs["v3 suite quick"]).count("protocol.suite must be decide for strata-bench/v3"), 1)
        for name in ("v1 medium only", "v1 gprobe only", "v1 profile plus gprobe"):
            self.assertTrue(validate.gate(docs[name])[0].startswith("sizes must be exactly probe, medium, long, xlong for standard-v1"), name)
        self.assertEqual(validate.gate(docs["v2 custom"]), ["protocol.suite must be quick, standard or full: a set of sizes of one's own is not accepted"])

    def test_a_seeded_fuzz_of_mutations_gets_the_same_problems_from_both_validators(self):
        """Random edits (a value replaced, a key removed, an own or inherited key added) of a v1 result and of v2 results; whatever the edit, both
        validators answer with the same list and neither raises."""
        import random
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        bases = [real(tmp, "f1"), real(tmp, "f2", sizes=("medium", "chat", "agent", "clients"), run_kw={"protocol": core.PROTOCOL_V2, "suite": "full"}),
                 real(tmp, "f3", mode="crash", sizes=("clients",), run_kw={"protocol": core.PROTOCOL_V2})]
        pool = [None, True, False, 0, 7, -3, 1.5, 0.25, "x", "", "a\nb", "\u00e9", "\u00e9/tmp/", "/abs/path/x", "C:\\x", "10.1.2.3", "sk-abcdefgh12345", "ab" * 32, "failed", "ok",
                "standard-v2", "strata-bench/v2", "agent", "clients", 1.0, -0.0, 1e22, "\u0085", "a\u2028b", "\ud800", "\ud800C:\\x", "\udc00sk-abcdefgh1234", {"2": "x", "1": "y"}, "other", "length", [], [1], ["agent"], [{"block": "agent", "reason": "context_too_small"}], {}, {"a": 1}, {"sessions": [{}]}]
        keys = ["constructor", "__proto__", "toString", "extra", "stream", "turn", "agent", "clients", "suite", "blocks", "skipped", "host_relation", "chat", "ttft_ms"]
        rng = random.Random(20261012)

        def paths(node, prefix=()):
            yield prefix
            kids = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
            for k, v in kids:
                yield from paths(v, prefix + (k,))
        docs = []
        for i in range(450):
            d = copy.deepcopy(rng.choice(bases))
            for _ in range(rng.choice((1, 1, 2, 3))):
                allpaths = [p for p in paths(d) if p]
                where = rng.choice(allpaths)
                parent = d
                for step in where[:-1]:
                    parent = parent[step]
                move = rng.random()
                if move < 0.55:
                    parent[where[-1]] = copy.deepcopy(rng.choice(pool))
                elif move < 0.75 and isinstance(parent, dict):
                    del parent[where[-1]]
                elif isinstance(parent[where[-1]], dict):
                    parent[where[-1]][rng.choice(keys)] = copy.deepcopy(rng.choice(pool))
                else:
                    parent[where[-1]] = copy.deepcopy(rng.choice(pool))
            docs.append({"name": f"fuzz {i}", "doc": d})
        (tmp / "cases.json").write_text(json.dumps(docs))
        r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "run_cases.mjs"), str(tmp / "cases.json"), str(ROOT / "docs" / "schema.json")], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        js = json.loads(r.stdout)
        for c, got in zip(docs, js):
            self.assertEqual(got, validate.problems(c["doc"]), c["name"] + " " + json.dumps(c["doc"])[:300])
        self.assertGreater(sum(1 for c in docs if validate.problems(c["doc"])), 200)        # the edits really break things

    def test_the_schema_data_file_is_current(self):
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        import build_validator_data
        self.assertEqual(build_validator_data.main(["--check"]), 0)

    def test_the_python_validator_survives_a_non_object(self):
        for doc in ([], "x", 5, None):
            self.assertTrue(validate.problems(doc))


if __name__ == "__main__":
    unittest.main()
