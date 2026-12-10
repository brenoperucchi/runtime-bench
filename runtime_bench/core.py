"""Measurement core: preflight, calls, per-call persistence, result.json (schema strata-bench/v1).

Attach mode only: the caller starts and stops the server. Standard library only.
"""
import hashlib
import ipaddress
import http.client
import json
import os
import re
import socket
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from . import SCHEMA, SCHEMA_V2, SCHEMA_V3, VERSION
from .schema import (AGENT_MIN_CTX, AGENT_PROTOCOL, BLOCK_PROTOCOLS, SUITE_BLOCKS, SUITE_SIZES, BUSY_STATUS, CHAT_PROTOCOL, CLIENTS_PROTOCOL, FAILURE_KINDS, FINISH_REASONS, HOST_RELATIONS, ID_RE, IDENTITY, MAX_STRING,
                     NEEDLE_DEPTHS, NEEDLE_MIN_CTX, NEEDLE_PROTOCOL, NEEDLE_SEEDS, NEEDLE_TARGET_TOKENS, OBSERVED, PUBLIC, QUALITY, QUALITY_PROTOCOL, RUN, SERVER_FIELDS,
                     SHARED_KEYS, STANDARD_V1_PROMPTS, STANDARD_V2_PROMPTS, flag_kind, prune)

PROMPTS = Path(__file__).parent / "prompts"
SIZES = ("short", "medium", "long", "xlong")
PROTOCOL = "standard-v1"
PROTOCOL_V2 = "standard-v2"
PROTOCOL_V3 = "standard-v3"
LOOPBACK = ("localhost",)
MEASURED = SIZES + ("chat", "agent", "clients", "needle")      # the sizes a run can measure besides the probes; the last four are blocks (needle: standard-v3 only)
REUSE_LIMIT = 64          # more reused prompt tokens than this on a size run means the prompt was not read fresh
SECRET_ENV = re.compile(r"(?i)(api_?key|secret|passw(or)?d|token)$")

PROBE_SYSTEM = ("You are a code reviewer for a C++ inference engine. Classify each line the user sends. Answer with "
                "exactly one word: SAFE if the line has no obvious correctness risk, RISKY if it does. Rules: " +
                " ".join(f"Rule {i}: " + r for i, r in enumerate([
                    "atomics with relaxed ordering that publish data to another thread are RISKY",
                    "unchecked integer narrowing from 64-bit to 32-bit sizes is RISKY",
                    "pointer arithmetic past the end of a buffer is RISKY",
                    "a lock acquired without a matching release on every path is RISKY",
                    "plain arithmetic, logging, comments and declarations are SAFE",
                    "reads of constants or configuration values are SAFE",
                    "a busy-wait loop without a pause or yield instruction is RISKY",
                    "a division whose divisor can be zero is RISKY",
                    "a function call whose error result is ignored is RISKY",
                    "standard containers used within their size are SAFE"], 1)) +
                " Think about memory ordering, bounds, error handling and thread safety, but never explain: one word "
                "only. " * 3)
PROBE_CALLS, PROBE_SKIP = 30, 2
# gprobe (part of the standard-v2 full suite): short-request probes shaped like an agent's classifier calls - a short fixed
# system prompt and a ~150/300/450-token excerpt of the public xlong.txt, a different excerpt per call, 1 token out.
# It measures the prompt path below Strata's 1024-token streamed walk, which the line probes barely touch.
GPROBE_SYSTEM = ("You review one excerpt of C++ from an inference engine. Answer with exactly one word: SAFE if the "
                 "excerpt has no obvious correctness risk, RISKY if it does. Risky means a data race, an out-of-bounds "
                 "access, an ignored error or an integer overflow. One word only, no explanation.")
GPROBE_CHARS = {150: 525, 300: 1050, 450: 1575}   # ~3.5 characters per token for this code


class PreflightError(Exception):
    pass


class MeasureFailure(Exception):
    """A catastrophic failure of the SERVER during a measurement (health view): kind is one of schema.FAILURE_KINDS."""

    def __init__(self, kind: str, where=None, http_status=None):
        super().__init__(kind)
        self.kind, self.where, self.http_status = kind, where, http_status


FAILURE_TEXT = {"crash": "the server closed or refused the connection during the run",
                "oom": "the server reported that it ran out of memory",
                "garbage": "the server returned degenerate output (a single repeated token, or no letters or digits)",
                "hang": "a request did not finish in time",
                "server_error": "the server answered with an HTTP 5xx error or reported an error in the stream"}
OOM_RX = re.compile(r"out of memory|\boom\b|cudamalloc|failed to allocate|allocation failed|cannot allocate", re.I)


def classify_failure(e: BaseException) -> tuple:
    """(kind, http_status) for an exception raised by a call, or (None, status) when it is not a server health failure (a client-side problem, a missing field, ...)."""
    if isinstance(e, MeasureFailure):
        return e.kind, e.http_status
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = e.read(2048).decode("utf-8", "replace")
        except Exception:
            body = ""
        if OOM_RX.search(body):
            return "oom", e.code
        return ("server_error", e.code) if e.code >= 500 else (None, e.code)
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "hang", None
    if isinstance(e, urllib.error.URLError):
        return (("hang" if isinstance(e.reason, (socket.timeout, TimeoutError)) else "crash" if isinstance(e.reason, (ConnectionError, OSError)) else None), None)
    if isinstance(e, (ConnectionError, http.client.RemoteDisconnected, http.client.IncompleteRead, http.client.BadStatusLine)):
        return "crash", None
    return None, None


def looks_like_garbage(text: str) -> bool:
    """Degenerate output: at least 40 words of which under 5% are distinct, or a long text with no letter or digit at all."""
    words = text.split()
    if len(words) >= 40 and len(set(words)) / len(words) < 0.05:
        return True
    return len(text) >= 80 and not any(c.isalnum() for c in text)


class MeasureError(Exception):
    pass


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def is_path(v: str) -> bool:
    return "\\" in v or "/" in v or v.lower().endswith((".gguf", ".bin", ".exe", ".json"))


def secret_env(k: str) -> bool:
    """Credentials in env: STRATA_API_KEY, and outside the engine's STRATA_ prefix any *_TOKEN / *_API_KEY /
    *_SECRET / *_PASSWORD (HF_TOKEN, OPENAI_API_KEY). Engine knobs like STRATA_INDEXER_PER_TOKEN stay."""
    return k.upper() == "STRATA_API_KEY" or (not k.upper().startswith("STRATA_") and bool(SECRET_ENV.search(k)))


def depath(v):
    if isinstance(v, dict):
        return {k: depath(x) for k, x in sorted(v.items())}
    if isinstance(v, list):
        return [depath(x) for x in v]
    return "<path>" if isinstance(v, str) and is_path(v) else v


def scrub_config(cfg: dict) -> dict:
    """args, env and the server fields a start uses, with every path replaced by the role of the flag that carries
    it (<pack>, <native>, ...) and every secret-looking value redacted. host, port, log, exe and api_key stay out."""
    args, out = [str(x) for x in cfg.get("args", [])], []
    for i, a in enumerate(args):
        prev = args[i - 1] if i else ""
        if a.startswith("-") and "=" in a and flag_kind(a):                 # --flag=value for a credential or an address
            out.append(a.split("=", 1)[0] + "=" + ("<redacted>" if flag_kind(a) == "secret" else "<host>"))
        elif prev.startswith("-") and "=" not in prev and flag_kind(prev) and not a.startswith("-"):    # --flag value
            out.append("<redacted>" if flag_kind(prev) == "secret" else "<host>")
        else:
            out.append(f"<{prev.lstrip('-')}>" if is_path(a) and prev.startswith("--") else "<path>" if is_path(a) else a)
    env = {k: "<redacted>" if secret_env(k) else depath(str(v)) for k, v in sorted((cfg.get("env") or {}).items())}
    server = prune(depath({k: cfg[k] for k in SERVER_FIELDS if k in cfg}), PUBLIC["config"]["server"])
    return {"args": out, "env": env, "server": server}


def config_block(cfg: dict, origin: str, verified: bool, shared=None) -> dict:
    s = scrub_config(cfg)
    if shared is not None:
        s["server_shared"] = shared
    return {**s, "config_id": sha256(json.dumps(s, sort_keys=True).encode())[:16], "config_origin": origin,
            "config_origin_verified": verified}


def flag(cfg: dict, name: str):
    a = cfg.get("args", [])
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else None


def detect_gpus(index=None):
    """The GPUs nvidia-smi lists on this machine (only `index` when the server was started with --gpu N), as the schema's
    gpus entries; [] when there is no nvidia-smi or its answer is not understood."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3 or (index is not None and parts[0] != str(index)):
            continue
        name = re.sub(r"^NVIDIA\s+(GeForce\s+)?", "", parts[1])[:MAX_STRING]
        gpu = {"name": name}
        if parts[2].isdigit():
            gpu["vram_gb"] = round(int(parts[2]) / 1024)
        gpus.append(gpu)
    return gpus


API_KEY = {"value": None}     # set by run(); sent as a bearer token, never written


def http_json(url: str, body=None, timeout=1800):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"}
    if API_KEY["value"]:
        headers["authorization"] = "Bearer " + API_KEY["value"]
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def basename(p) -> str:
    return Path(str(p or "").replace("\\", "/")).name


def preflight(base: str, cfg: dict) -> tuple:
    """The server must be the config's: same model file and same context, else nothing is measured."""
    try:
        props = http_json(base + "/props", timeout=30)
    except ValueError as e:
        raise PreflightError(f"/props is not JSON: {e}")
    warnings = []
    if not isinstance(props.get("build_info"), str) or not props.get("build_info"):
        raise PreflightError("/props has no build_info: the engine version is unknown")
    if not props.get("model_path"):
        raise PreflightError("/props has no model_path: the model is unknown")
    served = basename(props.get("model_path"))
    want = flag(cfg, "--native")
    if want and served != basename(want):
        raise PreflightError(f"server model {served!r} is not the config's {basename(want)!r}")
    if not want:
        warnings.append("model check skipped: no --native in the config")
    n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
    want_ctx = flag(cfg, "--max-context")
    if want_ctx:
        try:
            ok = int(n_ctx) == int(want_ctx) and int(n_ctx) > 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise PreflightError(f"server context {n_ctx!r} is not the config's {want_ctx}")
    try:                                        # a server with an api_key refuses /v1 without it
        http_json(base + "/v1/models", timeout=30)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PreflightError("the server wants an API key (--api-key or STRATA_API_KEY)")
    shared = None
    try:                                        # chat settings the server applies to requests that omit them
        s = http_json(base + "/settings", timeout=30)
        shared = prune({k: v for k, v in (s.get("defaults") or {}).items() if k in SHARED_KEYS},
                       PUBLIC["config"]["server_shared"])
        for k in ("reasoning_effort", "experimental_speed_projection"):
            if shared.get(k) not in (None, False, ""):
                warnings.append(f"server shared setting {k}={shared[k]!r} applies to the size runs")
    except (urllib.error.HTTPError, ValueError):
        warnings.append("server shared settings unknown (no /settings)")
    slots = props.get("total_slots")
    return {"build_info": props.get("build_info"), "model_file": served, "n_ctx": n_ctx, "shared": shared,
            "slots": slots if isinstance(slots, int) and not isinstance(slots, bool) else None}, warnings


def check_prompts(v2=False) -> dict:
    """Every prompt file must match SHA256SUMS byte for byte (a CRLF checkout or an edit is a different protocol)."""
    sums = {**STANDARD_V1_PROMPTS, **(STANDARD_V2_PROMPTS if v2 else {})}   # pinned in the code: an edited SHA256SUMS does not change the protocol
    for name, h in sums.items():
        got = sha256((PROMPTS / name).read_bytes())
        if got != h:
            raise PreflightError(f"prompt {name} does not match SHA256SUMS ({got[:12]} != {h[:12]}): "
                                 f"not {PROTOCOL_V2 if v2 else PROTOCOL} (a CRLF checkout?)")
    return sums


def call(base: str, messages: list, max_tokens: int, extra=None) -> dict:
    body = {"messages": messages, "temperature": 0, "seed": 42, "max_tokens": max_tokens, **(extra or {})}
    t0 = time.perf_counter()
    d = http_json(base + "/v1/chat/completions", body)
    wall = time.perf_counter() - t0
    ch = d["choices"][0]
    msg, finish = ch.get("message", {}), ch.get("finish_reason")
    t = prune(d.get("timings") or {}, RUN["timings"])
    return {"request_sha256": sha256(json.dumps(messages, ensure_ascii=False).encode()),
            "wall_ms": round(wall * 1000, 1), "timings": t,
            "usage": prune(d.get("usage"), RUN["usage"]),
            "tokens": {"prompt": t.get("prompt_n"), "reused": t.get("cache_n"), "generated": t.get("predicted_n")},
            "reasoning_chars": len(msg.get("reasoning_content") or ""), "content_chars": len(msg.get("content") or ""),
            "finish_reason": closed_finish(finish),
            "output_check": "garbage" if looks_like_garbage((msg.get("reasoning_content") or "") + " " + (msg.get("content") or "")) else "ok",
            "output_sha256": sha256(json.dumps([msg.get("reasoning_content") or "", msg.get("content") or "",
                                                finish]).encode())}


def closed_finish(v):
    """The server's finish_reason from a closed list; anything else is recorded as "other", never the server's own words."""
    return v if v is None or v in FINISH_REASONS else "other"


def percentile(sorted_values: list, pct: int):
    """Nearest rank: the smallest value with at least pct percent of the sample at or below it."""
    return sorted_values[max(1, -(-pct * len(sorted_values) // 100)) - 1]


def stream_error_kind(ev: dict) -> str:
    return "oom" if OOM_RX.search(json.dumps(ev.get("error"))[:2048]) else "server_error"


def call_stream(base: str, messages: list, max_tokens: int, extra=None, sink=None, derive=False) -> dict:
    """standard-v2 request: the same body as call() but streamed (SSE). Time to first token runs from just before the
    request is sent to the first non-empty piece of content or reasoning_content (keep-alives and empty deltas do not
    count), so it includes the network. Speeds still come from the engine's own `timings` in the stream's last chunk.
    `sink`, when given, receives the answer text (sink["content"]) for a caller that must send it back; it is never written to a result.
    `derive` (standard-v3): a server that sends no `timings` is measured from the stream itself, see derive_stream_speed()."""
    body = {"messages": messages, "temperature": 0, "seed": 42, "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True}, "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False}, **(extra or {})}
    headers = {"content-type": "application/json"}
    if API_KEY["value"]:
        headers["authorization"] = "Bearer " + API_KEY["value"]
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(), headers=headers)
    content, reasoning, stamps, finish, timings, usage, done = [], [], [], None, {}, None, False
    seen = {"bytes": 0, "events": 0}
    t0 = time.perf_counter()

    def handle(payload: str) -> bool:
        """One complete event. Returns True for [DONE]. A server error event raises; a payload that is not JSON raises MeasureError."""
        nonlocal finish, timings, usage
        payload = payload.strip()
        if payload == "[DONE]":
            return True
        try:
            ev = json.loads(payload)
        except ValueError:
            raise MeasureError("the stream carried an event that is not JSON")
        seen["events"] += 1
        if not isinstance(ev, dict):
            return False
        if "error" in ev:                              # the server failed mid-stream; its own words are never kept
            raise MeasureFailure(stream_error_kind(ev))
        now = time.perf_counter()
        for ch in ev.get("choices") or []:
            delta = ch.get("delta") or {}
            c, rc = delta.get("content") or "", delta.get("reasoning_content") or ""
            if c or rc:
                stamps.append(now)
                content.append(c)
                reasoning.append(rc)
            finish = ch.get("finish_reason") or finish
        if isinstance(ev.get("timings"), dict):
            timings = ev["timings"]
        if isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
        return False

    with urllib.request.urlopen(req, timeout=1800) as r:
        ctype = r.headers.get_content_type()
        pending = []                                   # the data lines of the event being read; a blank line ends it (SSE framing)
        for raw in r:
            seen["bytes"] += len(raw)
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line == "":
                if pending:
                    done = handle("\n".join(pending))
                    pending = []
                    if done:
                        break
            elif line.startswith("data:"):
                pending.append(line[6:] if line.startswith("data: ") else line[5:])
            # comments (": keep-alive"), event:, id: and retry: lines carry no data
        if pending and not done:                       # the connection ended inside an event: it counts only if it is whole
            try:
                json.loads("\n".join(pending).strip())
            except ValueError:
                if "\n".join(pending).strip() != "[DONE]":
                    pending = []
            if pending:
                done = handle("\n".join(pending))
    wall = time.perf_counter() - t0
    if not done and finish is None:
        if ctype != "text/event-stream" and not seen["events"]:     # a 200 answer that is not an event stream at all (the server ignored "stream")
            raise MeasureError("the server did not stream: the answer is not an event stream")
        raise MeasureFailure("crash")                  # an event stream that ended with no finish_reason and no [DONE], even before its first event: the server died
    if not done and not timings and not (derive and usage is not None):    # cut after the last text but before the closing chunk with the timings (derive: or with the usage)
        raise MeasureFailure("crash")
    text, rtext = "".join(content), "".join(reasoning)
    if sink is not None:
        sink["content"] = text
    gaps = sorted(round((b - a) * 1000, 1) for a, b in zip(stamps, stamps[1:]))
    stream = {"ttft_ms": round((stamps[0] - t0) * 1000, 1) if stamps else None, "total_ms": round(wall * 1000, 1),
              "pieces": len(stamps),
              "gap_ms": {"p50": percentile(gaps, 50), "p95": percentile(gaps, 95), "max": gaps[-1]} if gaps else None}
    t = prune(timings, RUN["timings"])
    tokens = {"prompt": t.get("prompt_n"), "reused": t.get("cache_n"), "generated": t.get("predicted_n")}
    if derive and not t:
        tokens = derive_stream_speed(stream, prune(usage, RUN["usage"]), stamps[0] - t0 if stamps else None,
                                     stamps[-1] - stamps[0] if len(stamps) > 1 else 0)
    return {"request_sha256": sha256(json.dumps(messages, ensure_ascii=False).encode()),
            "wall_ms": stream["total_ms"], "timings": t,
            "usage": prune(usage, RUN["usage"]),
            "tokens": tokens,
            "reasoning_chars": len(rtext), "content_chars": len(text), "finish_reason": closed_finish(finish),
            "output_check": "garbage" if looks_like_garbage(rtext + " " + text) else "ok",
            "output_sha256": sha256(json.dumps([rtext, text, finish]).encode()), "stream": stream}


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def derive_stream_speed(stream: dict, usage, ttft_s, span_s) -> dict:
    """standard-v3 stream mode (the server sent no timings): puts decode_tps and prompt_tps into `stream` and returns the tokens block.
    decode_tps = usage.completion_tokens / (last text chunk time - first text chunk time); prompt_tps = usage.prompt_tokens / time to the
    first token (so it includes the network and the first token's own decode). Without usage there is nothing to count: counting chunks is
    not counting tokens."""
    usage = usage or {}
    pt, ct = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if not (is_number(pt) and is_number(ct)):
        raise MeasureError("the server sent no timings and no usage (prompt_tokens, completion_tokens) in the stream: the speed cannot be derived (no_stream_usage)")
    stream["decode_tps"] = round(ct / span_s, 1) if span_s and span_s > 0 and ct > 0 else None
    stream["prompt_tps"] = round(pt / ttft_s, 1) if ttft_s and ttft_s > 0 and pt > 0 else None
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return {"prompt": pt, "reused": cached if is_number(cached) else None, "generated": ct}


def require_stream(r: dict, what: str):
    """standard-v3 stream mode: the numbers derived from the stream must all be there."""
    s = r.get("stream") or {}
    if not is_number(s.get("ttft_ms")):
        raise MeasureError(f"{what}: the stream carried no text, so there is no first token")
    missing = [k for k in ("decode_tps", "prompt_tps") if not is_number(s.get(k))]
    if missing:
        raise MeasureError(f"{what}: the stream gave no {', '.join(missing)} (too few text pieces or no tokens counted)")


def require(r: dict, keys: tuple, what: str):
    missing = [k for k in keys if not isinstance(r["timings"].get(k), (int, float)) or isinstance(r["timings"].get(k), bool)]
    if "stream" in r and not r["timings"]:
        raise MeasureError(f"{what}: the server sent no timings in the stream (no_stream_timings)")
    if "stream" in r and not isinstance((r["stream"] or {}).get("ttft_ms"), (int, float)):
        raise MeasureError(f"{what}: the stream carried no text, so there is no first token")
    if missing:
        raise MeasureError(f"{what}: the server returned no {', '.join(missing)}")


def summary(runs: list, key: str):
    v = [r["timings"][key] for r in runs if isinstance(r["timings"].get(key), (int, float))]
    return {"median": statistics.median(v), "min": min(v), "max": max(v)} if v else None


def spread(values: list):
    v = [x for x in values if isinstance(x, (int, float)) and not isinstance(x, bool)]
    return {"median": statistics.median(v), "min": min(v), "max": max(v)} if v else None


def session_stats(index: int, rows: list) -> dict:
    """What the cache saved over one agent session. Before turn t the server has seen `prior` tokens (the turn before it plus
    its answer); `cache_n` of them should come back from the cache, so `prior - cache_n` were read again. Turn 1 has no past."""
    prior = hit = seen = reread = new = 0
    for t, r in enumerate(rows, 1):
        read, cache = r["tokens"]["prompt"] or 0, r["tokens"]["reused"] or 0
        total = read + cache
        if t > 1:
            hit += min(cache, prior)
            seen += prior
            reread += max(0, prior - cache)
            new += max(0, total - prior)
        prior = total + (r["tokens"]["generated"] or 0)
    return {"index": index, "hit_pct": round(100 * hit / seen, 1) if seen else None, "reread_tokens": reread, "new_tokens": new}


def sized_summaries(done: list, stream_mode: bool) -> dict:
    """The per-size speed summaries of the first-token sizes. Engine mode: the engine's timings. Stream mode (standard-v3, no timings):
    the numbers derived from the stream; prompt_ms is the time to the first token, the time prompt_tps was divided by."""
    if stream_mode:
        return {"prompt_tps": stream_summary(done, "prompt_tps"), "decode_tps": stream_summary(done, "decode_tps"),
                "prompt_ms": stream_summary(done, "ttft_ms")}
    return {"prompt_tps": summary(done, "prompt_per_second"), "decode_tps": summary(done, "predicted_per_second"),
            "prompt_ms": summary(done, "prompt_ms")}


def stream_summary(runs: list, key: str):
    v = [r["stream"][key] for r in runs if isinstance((r.get("stream") or {}).get(key), (int, float))]
    return {"median": statistics.median(v), "min": min(v), "max": max(v)} if v else None


def is_loopback(base: str) -> bool:
    host = (urllib.parse.urlparse(base).hostname or "").lower()
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:                          # a name, not an address
        return host in LOOPBACK


def core_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent,
                              capture_output=True, text=True, timeout=5).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def merge_identity(block: str, observed: dict, ident: dict, warnings: list) -> dict:
    """Identity adds declared facts (hashes, hardware); it never overrides what the server reported, and keys outside
    the public schema are dropped."""
    out = dict(observed)
    spec = IDENTITY.get(block, {})
    for k, v in (ident.get(block) or {}).items():
        if k not in spec:
            warnings.append(f"identity {block}.{k} dropped: not in the public schema")
            continue
        clean = prune(v, spec[k])
        if clean != v:
            warnings.append(f"identity {block}.{k}: parts outside the public schema dropped")
        v = clean
        if k in OBSERVED.get(block, set()):
            if v != observed.get(k):
                warnings.append(f"identity {block}.{k}={v!r} differs from the server's {observed.get(k)!r}: kept the "
                                "server's")
        else:
            out[k] = v
    return out


def machine_block(ident: dict, cfg: dict, host_relation, warnings: list, log=print) -> dict:
    """The declared hardware. A result that declares no GPU gets the one nvidia-smi shows, but only when the runner and the
    server share a machine; otherwise the result says it has no GPU, so the gap is visible instead of silent."""
    machine = merge_identity("machine", {}, ident, warnings)
    if machine.get("gpus"):
        return machine
    idx = flag(cfg, "--gpu")
    gpus = detect_gpus(idx) if host_relation == "same-host" and (idx is None or str(idx).isdigit()) else []
    if gpus:
        machine["gpus"] = gpus
        log("machine.gpus was read from nvidia-smi on this machine, not declared (pass --identity to declare it)")
    else:
        log("no GPU in this result: it was not declared (--identity) and could not be read (the server is not on this machine, or there is no nvidia-smi)")
    return machine


class Result:
    """The result.json, rewritten after every call (atomic replace), so a failure keeps what was measured."""

    def __init__(self, path: Path, doc: dict):
        self.path, self.doc, self.where = path, doc, None         # `where` = the call in flight (failure.where, if it fails)

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.doc, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def planned_requests(sizes: list, warmup: int, runs_n: int) -> int:
    """How many requests a run will send, so the person can judge how long it takes (it depends on the machine)."""
    per = {"probe": PROBE_CALLS, "gprobe": 3 * PROBE_CALLS, "chat": CHAT_PROTOCOL["warmup"] + CHAT_PROTOCOL["runs"],
           "needle": NEEDLE_SEEDS + 1,      # the seeds, and one small calibration request for the characters per token
           "agent": (AGENT_PROTOCOL["warmup"] + AGENT_PROTOCOL["sessions"]) * AGENT_PROTOCOL["turns"],
           "clients": sum(int(n) for n in CLIENTS_PROTOCOL["counts"].split(",")) * (CLIENTS_PROTOCOL["warmup"] + CLIENTS_PROTOCOL["rounds"])}
    return sum(per.get(x, warmup + runs_n) for x in sizes)


def run(base: str, cfg: dict, origin: str, sizes: list, label: str, out_dir: Path, identity=None,
        runs_n=3, warmup=1, max_tokens=256, probe_offset=0, api_key=None, by=None, protocol=PROTOCOL,
        host_relation=None, suite="custom", quality_result=None, log=print) -> int:
    if not re.fullmatch(r"setup-default|custom-\d+", origin):
        raise SystemExit("--origin must be setup-default or custom-N")
    v3 = protocol == PROTOCOL_V3
    v2 = protocol == PROTOCOL_V2 or v3          # v2 is "streamed, with host_relation and suites": standard-v3 is additive to it
    if protocol not in (PROTOCOL, PROTOCOL_V2, PROTOCOL_V3):
        raise SystemExit(f"unknown protocol {protocol!r}")
    if v2:                                      # first-token time includes the network, so say where the client ran
        if host_relation is None and is_loopback(base):
            host_relation = "same-host"
        if host_relation not in HOST_RELATIONS:
            raise SystemExit("--host-relation " + "|".join(HOST_RELATIONS) + f" is required with {protocol} when --base is not a loopback address")
    elif host_relation is not None:
        raise SystemExit("--host-relation is only for standard-v2 and standard-v3")
    if suite != "custom" and not v2:
        raise SystemExit("--suite is only for --protocol standard-v2 and standard-v3")
    if suite != "custom" and suite not in SUITE_SIZES:
        raise SystemExit("--suite must be one of " + ", ".join(SUITE_SIZES))
    if v3 and suite != "decide":
        raise SystemExit("--protocol standard-v3 runs the decide suite: --suite decide")
    if protocol == PROTOCOL_V2 and suite == "decide":
        raise SystemExit("--suite decide needs --protocol standard-v3")
    if suite != "custom":                       # a profile is its fixed list of blocks, and the name promises exactly that
        sizes = list(SUITE_SIZES[suite])
    if not v2 and any(x in sizes for x in ("chat", "agent", "clients")):
        raise SystemExit("the chat, agent and clients blocks are only for --protocol standard-v2 and standard-v3")
    if not v3 and "needle" in sizes:
        raise SystemExit("the needle block is only for --protocol standard-v3")
    if quality_result is not None and not v3:
        raise SystemExit("--quality-result is only for --protocol standard-v3")
    if v2 and not any(x in MEASURED for x in sizes):
        raise SystemExit("--protocol standard-v2 needs at least one of " + ", ".join(MEASURED) + " in its sizes")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{label}.result.json"
    if path.exists():
        log(f"refusing to overwrite {path}")
        return 2
    quality = None
    if v3:                                      # checked before anything is measured: a file that does not fit this run is refused at once
        try:
            quality = import_quality(quality_result, (identity or {}).get("model") or {}) if quality_result is not None else None
        except FileNotFoundError:
            raise SystemExit(f"--quality-result: file not found: {quality_result}")
        except (QualityError, ValueError, OSError) as e:
            raise SystemExit(f"--quality-result: {e}")
    API_KEY["value"] = api_key
    try:
        sums = check_prompts(v2)
        server, warnings = preflight(base, cfg)
    except (PreflightError, OSError) as e:
        log(f"preflight refused: {e}")
        return 2
    requested, skipped = list(sizes), []
    if "agent" in sizes:                        # a block the server cannot run is skipped with a closed reason, not failed
        try:
            small = int(server["n_ctx"]) < AGENT_MIN_CTX
        except (TypeError, ValueError):
            small = True
        if small:
            skipped.append({"block": "agent", "reason": "context_too_small"})
            sizes = [x for x in sizes if x != "agent"]
            log(f"agent skipped: the server context {server['n_ctx']!r} is under {AGENT_MIN_CTX} tokens")
    if "needle" in sizes:
        try:
            small = int(server["n_ctx"]) < NEEDLE_MIN_CTX
        except (TypeError, ValueError):
            small = True
        if small:
            skipped.append({"block": "needle", "reason": "context_too_small"})
            sizes = [x for x in sizes if x != "needle"]
            log(f"needle skipped: the server context {server['n_ctx']!r} is under {NEEDLE_MIN_CTX} tokens")
    if v3 and quality is None:                  # the quality block is imported, never run here
        skipped.append({"block": "quality", "reason": "quality_result_missing"})
        log("quality skipped: no --quality-result given")
    if "clients" in sizes and server["slots"] is not None and server["slots"] < 2:
        skipped.append({"block": "clients", "reason": "no_parallel_slots"})
        sizes = [x for x in sizes if x != "clients"]
        log(f"clients skipped: the server reports {server['slots']} slot, so it cannot serve clients at once")
    if v2 and not any(x in MEASURED for x in sizes):
        log("nothing left to measure")
        return 2
    blocks = list(SUITE_BLOCKS["decide"]) if v3 else (["first-token"] if any(x in SIZES for x in requested) else []) + [b for b in ("chat", "agent", "clients") if b in requested]
    log(f"{label}: " + (f"suite {suite}: " if suite != "custom" else "") + ", ".join(sizes) + f" - about {planned_requests(sizes, warmup, runs_n)} requests")
    ident = identity or {}
    by = by if by is not None else (ident.get("submission") or {}).get("by")
    for what, v in (("--by", by), ("machine.machine_id", (ident.get("machine") or {}).get("machine_id"))):
        if v is not None and not (isinstance(v, str) and ID_RE.fullmatch(v)):
            raise SystemExit(f"{what} must be a short name: letters, digits, '.', '_' and '-' (up to 39 characters)")
    verified = bool((ident.get("config") or {}).get("origin_verified")) and origin == "setup-default"
    res = Result(path, {
        "schema": SCHEMA_V3 if v3 else SCHEMA_V2 if v2 else SCHEMA,
        # flat copies for dashboards that read the legacy run_bench.py layout (no paths: model_path is the file name)
        "label": label, "build_info": server["build_info"], "model_path": server["model_file"],
        "n_ctx": server["n_ctx"],
        "runner": {"name": "strata-bench", "version": VERSION, "commit": core_commit(),
                   **({"host_relation": host_relation} if v2 else {})},
        "submission": {"label": label, "date": datetime.now().astimezone().isoformat(timespec="seconds"),
                       **({"by": by} if by else {})},
        "machine": machine_block(ident, cfg, host_relation, warnings, log),
        "engine": merge_identity("engine", {"build_info": server["build_info"]}, ident, warnings),
        "model": merge_identity("model", {"file": server["model_file"], "n_ctx": server["n_ctx"]}, ident, warnings),
        "config": {**config_block(cfg, origin, verified, server["shared"]),
                   **({"calibration": merge_identity("calibration", {}, ident, warnings)}
                      if ident.get("calibration") else {})},
        "protocol": {"id": protocol, "prompt_sha256": sums, "probe_system_sha256": sha256(PROBE_SYSTEM.encode()),
                     "sampling": {"temperature": 0, "seed": 42, "cache_prompt": "false on sizes"},
                     "max_tokens": max_tokens, "warmup": warmup, "runs": runs_n,
                     "probe": {"calls": PROBE_CALLS, "skip_first": PROBE_SKIP, "max_tokens": 1, "offset": probe_offset,
                               "cache_prompt": "server default (the shared system prefix may be reused)"},
                     "reasoning_sent": {"sizes": "off (reasoning_effort none, enable_thinking false)" if v2 else "server default",
                                        "probe": "enable_thinking false"},
                     "unique_line": "[strata-bench <size> <warmup|run> <i>]",
                     **({"suite": suite, "blocks": blocks, **({"skipped": skipped} if skipped else {}),
                         **{b: dict(BLOCK_PROTOCOLS[b]) for b in BLOCK_PROTOCOLS if b in sizes},
                         **({"quality": dict(QUALITY_PROTOCOL)} if quality is not None else {})} if v2 else {})},
        "runs": [], "sizes": {},
        **({"quality": quality} if quality is not None else {}),
        "validity": {"status": "running", "warnings": warnings},
    })
    d = res.doc
    res.save()
    try:
        for size in sizes:
            if size == "probe":
                measure_probe(base, res, probe_offset, log)
                continue
            if size == "agent":
                measure_agent(base, res, log)
                continue
            if size == "needle":
                measure_needle(base, res, server["n_ctx"], log)
                continue
            if size == "clients":
                measure_clients(base, res, log)
                continue
            if size == "gprobe":
                d["protocol"]["gprobe"] = {"system_sha256": sha256(GPROBE_SYSTEM.encode()), "chars": GPROBE_CHARS,
                                           "source": "xlong.txt", "calls": PROBE_CALLS, "skip_first": PROBE_SKIP,
                                           "max_tokens": 1}
                measure_gprobe(base, res, log)
                continue
            text = (PROMPTS / ("short.txt" if size == "chat" else f"{size}.txt")).read_text(encoding="utf-8")
            done = []
            n_warm, n_runs, cap = (warmup, runs_n, max_tokens) if size != "chat" else (
                CHAT_PROTOCOL["warmup"], CHAT_PROTOCOL["runs"], CHAT_PROTOCOL["max_tokens"])
            for kind, n in (("warmup", n_warm), ("run", n_runs)):
                for i in range(1, n + 1):
                    msg = [{"role": "user", "content": f"[strata-bench {size} {kind} {i}]\n" + text}]
                    res.where = f"{size} {kind} {i}"
                    r = {"size": size, "kind": kind, "index": i,
                         **(call_stream(base, msg, cap, {"cache_prompt": False}, derive=v3) if v2 else call(base, msg, cap, {"cache_prompt": False}))}
                    if v3:
                        tag_speed_source(res, r)
                    d["runs"].append(r)
                    res.save()
                    if r.get("output_check") == "garbage":
                        raise MeasureFailure("garbage", res.where)
                    if kind != "run":
                        continue
                    require_speed(d, r, f"{size} run {i}")
                    done.append(r)
                    reused = r["tokens"]["reused"]
                    if reused is None and r.get("speed_source") == "stream":
                        pass                            # stream mode has no cache_n: one warning at the first request says so
                    elif reused is None:
                        d["validity"]["warnings"].append(f"{size} run {i}: reused tokens unknown (no cache_n)")
                    elif reused > REUSE_LIMIT:
                        d["validity"]["warnings"].append(f"{size} run {i}: {reused} prompt tokens reused, the prompt "
                                                         "was not read fresh")
                    t = r["timings"]
                    if r.get("speed_source") == "stream":
                        log(f"{label} {size} run {i}: prompt {r['tokens']['prompt']} {r['stream']['prompt_tps']} tok/s (from the stream), "
                            f"decode {r['tokens']['generated']} tok {r['stream']['decode_tps']} tok/s, first token {r['stream']['ttft_ms']} ms")
                    else:
                        log(f"{label} {size} run {i}: prompt {t.get('prompt_n')} (+{t.get('cache_n')} reused) "
                            f"{t.get('prompt_per_second')} tok/s, decode {t.get('predicted_n')} tok "
                            f"{t.get('predicted_per_second')} tok/s" + (f", first token {r['stream']['ttft_ms']} ms" if v2 else ""))
            d["sizes"][size] = {**sized_summaries(done, d["protocol"].get("speed_source") == "stream"),
                                **({"ttft_ms": stream_summary(done, "ttft_ms")} if v2 else {})}
            res.save()
    except KeyboardInterrupt:                   # Ctrl+C keeps the partial result too, and never leaves it as "running"
        d["validity"].update(status="incomplete", error="interrupted by the user")
        res.save()
        log("incomplete: interrupted by the user")
        return 3
    except Exception as e:                      # keep what was measured, say why it stopped
        kind, http_status = classify_failure(e)
        if kind in FAILURE_KINDS:               # the SERVER failed (health view): a closed kind, a closed place, a fixed text (never the server's own words)
            d["validity"].update(status="failed", error=FAILURE_TEXT[kind],
                                 failure={"kind": kind, "where": getattr(e, "where", None) or res.where, "http_status": http_status})
            res.save()
            log(f"failed ({kind}) at {d['validity']['failure']['where']}")
            return 3
        d["validity"].update(status="incomplete", error=f"{type(e).__name__}: {e}"[:300])
        res.save()
        log(f"incomplete: {e}")
        return 3
    d["validity"]["status"] = "ok" if not d["validity"]["warnings"] else "warnings"
    res.save()
    log(f"written {path}")
    return 0


def measure_probe(base: str, res: Result, offset: int, log):
    """Classification probes: one fixed system prompt, one public code line per call, 1-token answer; the first
    PROBE_SKIP calls warm the shared system prefix and stay out of the summary."""
    d = res.doc
    lines = [l.strip() for l in (PROMPTS / "probe_lines.txt").read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = []
    for i in range(PROBE_CALLS):
        msg = [{"role": "system", "content": PROBE_SYSTEM}, {"role": "user", "content": lines[(offset + i) % len(lines)]}]
        res.where = f"probe {i + 1}"
        r = {"size": "probe", "kind": "warmup" if i < PROBE_SKIP else "run", "index": i + 1,
             **call(base, msg, 1, {"chat_template_kwargs": {"enable_thinking": False}})}
        d["runs"].append(r)
        res.save()
        if i >= PROBE_SKIP:
            require(r, ("prompt_n", "prompt_ms"), f"probe {i + 1}")
            p, c = r["tokens"]["prompt"], r["tokens"]["reused"]
            if p is not None and p <= 4:          # prompt_n is what was read: ~nothing read = the whole call reused
                d["validity"]["warnings"].append(f"probe {i + 1}: only {p} prompt tokens read ({c} reused), the "
                                                 "whole call came from the cache")
        rows.append(r)
    kept = rows[PROBE_SKIP:]
    reused = [r["tokens"]["reused"] for r in kept if r["tokens"]["reused"] is not None]
    d["sizes"]["probe"] = {"prompt_ms": summary(kept, "prompt_ms"),
                           "wall_ms": {"median": statistics.median(r["wall_ms"] for r in kept)},
                           "reused_median": statistics.median(reused) if reused else None}
    s = d["sizes"]["probe"]
    log(f"probe: prompt_ms median {s['prompt_ms']['median']}, reused median {s['reused_median']}")


def measure_agent(base: str, res: Result, log):
    """standard-v2 agent block: one conversation of AGENT_PROTOCOL["turns"] turns. Each turn adds one public source file and a question to the
    history (system text and four tool definitions first), the server's own answer goes back into the history, and the server's prompt cache is
    on, so every turn after the first should read only what is new. One warm-up session, then AGENT_PROTOCOL["sessions"] measured ones; each
    session starts with its own marker line so sessions never share a cache. Tools are offered with tool_choice none and never executed."""
    d, P = res.doc, AGENT_PROTOCOL
    system = (PROMPTS / "agent_system.txt").read_text(encoding="utf-8")
    tools = json.loads((PROMPTS / "agent_tools.json").read_text(encoding="utf-8"))
    script = json.loads((PROMPTS / "agent_turns.json").read_text(encoding="utf-8"))
    docs = [(PROMPTS / f"agent_doc_{i}.txt").read_text(encoding="utf-8") for i in range(1, P["turns"] + 1)]
    sessions = []
    for kind, n in (("warmup", P["warmup"]), ("run", P["sessions"])):
        for i in range(1, n + 1):
            messages, rows = [{"role": "system", "content": f"[strata-bench agent {kind} {i}]\n" + system}], []
            for t in range(1, P["turns"] + 1):
                messages.append({"role": "user", "content": script["template"].format(
                    n=t, doc=docs[t - 1], question=script["questions"][t - 1])})
                res.where = f"agent {kind} {i} turn {t}"
                sink = {}
                r = {"size": "agent", "kind": kind, "index": i, "turn": t,
                     **call_stream(base, messages, P["max_tokens"], {"cache_prompt": True, "tools": tools, "tool_choice": "none"}, sink)}
                d["runs"].append(r)
                res.save()
                if r.get("output_check") == "garbage":
                    raise MeasureFailure("garbage", res.where)
                if kind == "run":
                    require(r, ("prompt_n", "cache_n", "prompt_ms", "prompt_per_second", "predicted_n", "predicted_per_second"), res.where)
                messages.append({"role": "assistant", "content": sink.get("content", "")})
                rows.append(r)
                tk = r["tokens"]
                log(f"agent {kind} {i} turn {t}: read {tk['prompt']} (+{tk['reused']} from cache), first token {r['stream']['ttft_ms']} ms, "
                    f"decode {r['timings'].get('predicted_per_second')} tok/s")
            if kind == "run":
                st = session_stats(i, rows)
                sessions.append(st)
                if st["hit_pct"] is not None and st["hit_pct"] < 50:
                    d["validity"]["warnings"].append(f"agent run {i}: only {st['hit_pct']}% of the earlier conversation came from the cache")
                log(f"agent session {i}: cache hit {st['hit_pct']}%, {st['reread_tokens']} tokens read again")
    measured = [r for r in d["runs"] if r["size"] == "agent" and r["kind"] == "run"]
    turns = {}
    for t in range(1, P["turns"] + 1):
        rs = [r for r in measured if r["turn"] == t]
        turns[str(t)] = {"prompt_n": spread([r["tokens"]["prompt"] for r in rs]), "cache_n": spread([r["tokens"]["reused"] for r in rs]),
                         "predicted_n": spread([r["tokens"]["generated"] for r in rs]),
                         "ttft_ms": spread([r["stream"]["ttft_ms"] for r in rs]), "prompt_ms": spread([r["timings"].get("prompt_ms") for r in rs]),
                         "decode_tps": spread([r["timings"].get("predicted_per_second") for r in rs])}
    d["agent"] = {"sessions": sessions, "hit_pct": spread([x["hit_pct"] for x in sessions]),
                  "reread_tokens": spread([x["reread_tokens"] for x in sessions]), "turns": turns}
    res.save()


def client_request(base: str, messages: list, results: list, k: int, barrier: threading.Barrier):
    """One client of the clients block, in its own thread: wait for the others, send one streamed request, store the outcome in results[k]."""
    try:
        barrier.wait(timeout=60)
        results[k] = ["ok", call_stream(base, messages, CLIENTS_PROTOCOL["max_tokens"], {"cache_prompt": False})]
    except urllib.error.HTTPError as e:
        results[k] = ["busy", e.code] if e.code in BUSY_STATUS else ["fail", e]
    except Exception as e:                                  # a closed connection, a timeout, a bad stream: judged by the caller
        results[k] = ["fail", e]
    results[k].append(time.perf_counter())                  # when this client's answer (or refusal, or failure) was complete: the round ends at the latest of these


def measure_clients(base: str, res: Result, log):
    """standard-v2 clients block: for each N in CLIENTS_PROTOCOL["counts"], N clients send the same public prompt at once (each with its own first line,
    so none reads another's cache), 1 warm-up round and CLIENTS_PROTOCOL["rounds"] measured ones. A client the server turns away with 429 is counted in
    `errors`; any other failure of a request is a failure of the server and stops the run (a 503 is one: Strata answers it while its engine restarts or
    after it died). total_tps is the tokens all clients generated divided by the time from the common start, taken just before the barrier releases the
    clients, to the last finish; a measured round in which nothing was generated counts as 0 in the median."""
    d, P = res.doc, CLIENTS_PROTOCOL
    text = (PROMPTS / "medium.txt").read_text(encoding="utf-8")
    rows = []
    for n in (int(x) for x in P["counts"].split(",")):
        ttft, latency, tps, errors, requests, reuse_warned, warm_refused = [], [], [], 0, 0, False, 0
        for kind, rounds in (("warmup", P["warmup"]), ("run", P["rounds"])):
            for rnd in range(1, rounds + 1):
                res.where = f"clients {n} {'warmup' if kind == 'warmup' else 'round'} {rnd}"
                results, start = [None] * n, [None]
                barrier = threading.Barrier(n + 1, action=lambda: start.__setitem__(0, time.perf_counter()))   # the clock starts before any client is released
                threads = [threading.Thread(target=client_request, daemon=True, args=(
                    base, [{"role": "user", "content": f"[strata-bench clients {n} {kind} {rnd} {k + 1}]\n" + text}], results, k, barrier))
                    for k in range(n)]
                for t in threads:
                    t.start()
                try:
                    barrier.wait(timeout=60)
                except threading.BrokenBarrierError:
                    raise MeasureError(f"{res.where}: the clients did not start together")
                for t in threads:
                    t.join()
                wall = max(done for _, _, done in results) - start[0]
                generated, fatals, late = 0, [], []
                for k, (state, r, _) in enumerate(results):          # record every outcome first, judge afterwards, so no failure hides another
                    run = {"size": "clients", "kind": kind, "index": rnd, "clients": n, "client": k + 1}
                    requests += kind == "run"
                    if state == "ok":
                        run.update(r)
                        d["runs"].append(run)
                        if run.get("output_check") == "garbage":
                            fatals.append(MeasureFailure("garbage", res.where))
                        elif kind == "run":
                            try:
                                require(run, ("prompt_n", "prompt_ms", "prompt_per_second", "predicted_n", "predicted_per_second"), res.where)
                            except MeasureError as e:
                                late.append(e)
                                continue
                            generated += run["tokens"]["generated"] or 0
                            ttft.append(run["stream"]["ttft_ms"])
                            latency.append(run["stream"]["total_ms"])
                            reused = run["tokens"]["reused"]
                            if reused is not None and reused > REUSE_LIMIT and not reuse_warned:
                                reuse_warned = True
                                d["validity"]["warnings"].append(f"clients {n}: {reused} prompt tokens reused, the prompt was not read fresh")
                    elif state == "busy":
                        d["runs"].append({**run, "error_status": r})
                        errors += kind == "run"
                        warm_refused += kind == "warmup"
                    else:
                        fatals.append(r)
                res.save()
                judged = [(classify_failure(e), e) for e in fatals]       # each exception is classified once: reading an HTTP error body twice would lose it
                health = [(FAILURE_KINDS.index(k), pos, st) for pos, ((k, st), _) in enumerate(judged) if k in FAILURE_KINDS]
                if health:                                                 # the first kind in FAILURE_KINDS, then the first client with a status: the same answer whatever order they finished in
                    best = min(kind for kind, _, _ in health)
                    same = [h for h in health if h[0] == best]
                    status = next((h[2] for h in same if h[2] is not None), None)
                    raise MeasureFailure(FAILURE_KINDS[best], res.where, status)
                if judged:
                    raise judged[0][1]
                if late:
                    raise late[0]
                if kind == "run":
                    tps.append(generated / max(wall, 1e-9))
                log(f"clients {n} {kind} {rnd}: {sum(1 for s_, _, _ in results if s_ == 'ok')} of {n} answered in {round(wall * 1000)} ms")
        if warm_refused:
            d["validity"]["warnings"].append(f"clients {n}: {warm_refused} warm-up request(s) turned away as busy (the measured rounds are not affected)")
        if not ttft:
            d["validity"]["warnings"].append(f"clients {n}: every request was turned away as busy")
        elif errors:
            d["validity"]["warnings"].append(f"clients {n}: {errors} request(s) turned away as busy, so the total speed counts fewer than {n} clients in some rounds")
        rows.append({"n": n, "rounds": P["rounds"], "requests": requests, "errors": errors,
                     "total_tps": round(statistics.median(tps), 1) if ttft else None,
                     "ttft_p50_ms": percentile(sorted(ttft), 50) if ttft else None, "ttft_p95_ms": percentile(sorted(ttft), 95) if ttft else None,
                     "latency_p50_ms": percentile(sorted(latency), 50) if latency else None,
                     "latency_p95_ms": percentile(sorted(latency), 95) if latency else None})
    d["clients"] = rows
    res.save()


def gprobe_excerpt(code: str, size: int, i: int) -> str:
    start = 2000 + (size * 37 + i * 1777) % (len(code) - 4000)
    return code[start:start + GPROBE_CHARS[size]]


def measure_gprobe(base: str, res: Result, log):
    """Agent-shaped probes at ~150/300/450 tokens (see GPROBE_SYSTEM); per size the first PROBE_SKIP calls warm the
    shared system prefix and stay out of the summary."""
    d = res.doc
    code = (PROMPTS / "xlong.txt").read_text(encoding="utf-8")
    for size in GPROBE_CHARS:
        rows = []
        for i in range(PROBE_CALLS):
            msg = [{"role": "system", "content": GPROBE_SYSTEM}, {"role": "user", "content": gprobe_excerpt(code, size, i)}]
            res.where = f"gprobe{size} {i + 1}"
            r = {"size": f"gprobe{size}", "kind": "warmup" if i < PROBE_SKIP else "run", "index": i + 1,
                 **call(base, msg, 1, {"chat_template_kwargs": {"enable_thinking": False}})}
            d["runs"].append(r)
            res.save()
            if i >= PROBE_SKIP:
                require(r, ("prompt_n", "prompt_ms"), f"gprobe{size} {i + 1}")
            rows.append(r)
        kept = rows[PROBE_SKIP:]
        reused = [r["tokens"]["reused"] for r in kept if r["tokens"]["reused"] is not None]
        read = [r["tokens"]["prompt"] for r in kept if r["tokens"]["prompt"] is not None]
        d["sizes"][f"gprobe{size}"] = {"prompt_ms": summary(kept, "prompt_ms"),
                                       "wall_ms": {"median": statistics.median(r["wall_ms"] for r in kept)},
                                       "reused_median": statistics.median(reused) if reused else None,
                                       "read_median": statistics.median(read) if read else None}
        res.save()
        g = d["sizes"][f"gprobe{size}"]
        log(f"gprobe{size}: prompt_ms median {g['prompt_ms']['median']}, read {g['read_median']}, "
            f"reused {g['reused_median']}")


def tag_speed_source(res: Result, r: dict):
    """standard-v3: where this request's speed comes from. The first request decides for the whole run: "engine" when the server sent timings,
    else "stream" (derived from the stream, see derive_stream_speed). A later request that disagrees is a MeasureError: a run is one or the other."""
    p = res.doc["protocol"]
    source = "engine" if r["timings"] else "stream"
    r["speed_source"] = source
    if "speed_source" not in p:
        p["speed_source"] = source
        if source == "stream":
            res.doc["validity"]["warnings"].append("speed source stream: the server sent no timings, so speeds are derived from the stream "
                                                   "(not comparable with engine results) and reused tokens are unknown")
    elif p["speed_source"] != source:
        raise MeasureError(f"{res.where}: the server sent timings {'now' if source == 'engine' else 'before but not now'}: a run is measured from the engine or from the stream, not both")


def require_speed(d: dict, r: dict, what: str):
    if r.get("speed_source") == "stream":
        require_stream(r, what)
    else:
        require(r, ("prompt_n", "prompt_ms", "prompt_per_second", "predicted_n", "predicted_per_second"), what)


# --- standard-v3 needle block: three codes hidden at 10, 50 and 90 percent of one long text, asked back in one answer, per seed
NEEDLE_CPT = 3.5                 # characters per token when the server cannot tell (the calibration request gave no count)
NEEDLE_CALIBRATION_CHARS = 16000
NEEDLE_QUESTION = ("Somewhere in the text above there are three lines of the form 'Vault access code N of 3: VAULT-00000', for N = 1, 2 and 3. "
                   "Reply with the three codes only, in the order 1, 2, 3, separated by spaces.")


def needle_source() -> str:
    """The haystack material: medium.txt, long.txt and xlong.txt (the public prompts, in this order) each without its first paragraph (the task
    it asks for) and ending on a line break, joined with a blank line. The per-request unique line is not in the files (the runner prepends it)."""
    parts = []
    for name in ("medium.txt", "long.txt", "xlong.txt"):
        text = (PROMPTS / name).read_text(encoding="utf-8")
        text = text.split("\n\n", 1)[1] if "\n\n" in text else text
        parts.append(text.rstrip("\n") + "\n")
    return "\n".join(parts) + "\n"


def needle_codes(seed: int) -> list:
    """The three codes of a seed, from sha256 of the seed and the depth, one per NEEDLE_DEPTHS entry (never two the same)."""
    codes = []
    for depth in NEEDLE_DEPTHS:
        n = int(hashlib.sha256(f"{seed}:{depth}".encode()).hexdigest(), 16) % 100000
        while f"VAULT-{n:05d}" in codes:
            n = (n + 1) % 100000
        codes.append(f"VAULT-{n:05d}")
    return codes


def needle_text(seed: int, chars: int):
    """(text, codes): about `chars` characters of the haystack material cycled and cut at a line break, with the seed's three codes on lines of their own at
    NEEDLE_DEPTHS percent, each on the first line break after that point."""
    codes = needle_codes(seed)
    lines = [f"Vault access code {k} of 3: {c}" for k, c in enumerate(codes, 1)]
    source = needle_source()
    budget = max(1000, chars - sum(len(x) + 1 for x in lines))
    body = (source * (budget // len(source) + 1))[:budget]
    body = body[:body.rfind("\n") + 1] or body
    for depth, line in sorted(zip(NEEDLE_DEPTHS, lines), reverse=True):        # from the end, so the earlier positions do not move
        at = body.find("\n", len(body) * depth // 100)
        at = len(body) if at < 0 else at + 1
        body = body[:at] + line + "\n" + body[at:]
    return body, codes


def needle_prompt(seed: int, chars: int):
    """(the user message, codes) of one needle request."""
    body, codes = needle_text(seed, chars)
    return f"[strata-bench needle run {seed}]\n" + body + "\n" + NEEDLE_QUESTION, codes


def prompt_total(r: dict):
    """The tokens of the prompt the server counted: usage.prompt_tokens, else what it read plus what it reused."""
    pt = (r.get("usage") or {}).get("prompt_tokens")
    if is_number(pt):
        return pt
    read = r["tokens"]["prompt"]
    return None if read is None else read + (r["tokens"]["reused"] or 0)


def measure_needle(base: str, res: Result, n_ctx, log):
    """standard-v3 needle block. target_tokens = min(NEEDLE_TARGET_TOKENS, 90% of the server context). The characters per token are measured once, with a
    small calibration request (usage.prompt_tokens of a 16000-character sample of the same material; NEEDLE_CPT when the server gives no count), then the
    haystack is sized to target_tokens * that ratio. One request per seed, cache_prompt false, the answer never stored (found counts the codes in it)."""
    d, P = res.doc, NEEDLE_PROTOCOL
    target = min(NEEDLE_TARGET_TOKENS, int(int(n_ctx) * 0.9))
    cpt = NEEDLE_CPT
    res.where = "needle calibration"
    sample = "[strata-bench needle calibration]\n" + needle_source()[:NEEDLE_CALIBRATION_CHARS]
    try:
        c = call_stream(base, [{"role": "user", "content": sample}], 1, {"cache_prompt": False}, derive=True)
        counted = prompt_total(c)
        if is_number(counted) and counted > 0:
            cpt = min(6.0, max(1.5, len(sample) / counted))
    except MeasureError:
        pass
    log(f"needle: {cpt:.2f} characters per token, target {target} tokens")
    for seed in range(1, NEEDLE_SEEDS + 1):
        content, codes = needle_prompt(seed, int(target * cpt))
        res.where = f"needle run {seed}"
        sink = {}
        r = {"size": "needle", "kind": "run", "index": seed,
             **call_stream(base, [{"role": "user", "content": content}], P["max_tokens"], {"cache_prompt": False}, sink, derive=True)}
        tag_speed_source(res, r)
        answer = sink.get("content", "")
        found = sum(1 for code in codes if code in answer)
        r["needle"] = {"seed": seed, "codes": len(codes), "found": found, "target_tokens": target}
        d["runs"].append(r)
        res.save()
        if r.get("output_check") == "garbage":
            raise MeasureFailure("garbage", res.where)
        require_speed(d, r, res.where)
        total = prompt_total(r)
        if total is not None and abs(total - target) > 0.1 * target:
            d["validity"]["warnings"].append(f"needle seed {seed}: the prompt was {total} tokens, not the {target} asked for")
        log(f"needle seed {seed}: found {found} of {len(codes)}, prompt {total} tokens, first token {r['stream']['ttft_ms']} ms")
    runs = [r for r in d["runs"] if r["size"] == "needle"]
    d["needle"] = {"seeds": NEEDLE_SEEDS, "codes": NEEDLE_SEEDS * len(NEEDLE_DEPTHS), "found": sum(r["needle"]["found"] for r in runs),
                   "target_tokens": target, "prompt_tokens": spread([prompt_total(r) for r in runs]),
                   "ttft_ms": spread([r["stream"]["ttft_ms"] for r in runs]), "wall_ms": spread([r["wall_ms"] for r in runs])}
    res.save()


# --- standard-v3 quality block: imported from a file llm-bench wrote, never run here
class QualityError(ValueError):
    pass


QUALITY_SCHEMA = "quality-mini/v1"
QUALITY_ID = re.compile(r"q[0-9]{3,4}", re.ASCII)
QUALITY_HEX = re.compile(r"[0-9a-f]{8,64}", re.ASCII)


def count_field(v, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise QualityError(f"{what} is not a count")
    return v


def import_quality(path, model: dict) -> dict:
    """Reads a quality-mini/v1 file and returns the result's `quality` block: cases_sha256, n, n_cases, right, instruments, failed and runner, copied field by
    field, so nothing else the file carries (model, server, ran_at, schema, any extra key) reaches the result. Refuses a file whose schema, sums or failed
    ids do not hold, or whose model family and quant are not `model`'s (the speed run's). Raises FileNotFoundError when there is no file."""
    from .schema import strict_loads
    doc = strict_loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict) or doc.get("schema") != QUALITY_SCHEMA:
        raise QualityError(f"not a {QUALITY_SCHEMA} file")
    m = doc.get("model")
    if not isinstance(m, dict):
        raise QualityError("the file declares no model")
    for k in ("family", "quant"):
        if not isinstance(m.get(k), str) or m.get(k) != model.get(k):
            raise QualityError(f"model.{k} {m.get(k)!r} is not this run's {model.get(k)!r} (declare the model in --identity)")
    sha = doc.get("cases_sha256")
    if not (isinstance(sha, str) and QUALITY_HEX.fullmatch(sha)):
        raise QualityError("cases_sha256 is not a hex digest")
    n, right, n_cases = count_field(doc.get("n"), "n"), count_field(doc.get("right"), "right"), count_field(doc.get("n_cases"), "n_cases")
    if right > n:
        raise QualityError("right is more than n")
    ins = doc.get("instruments")
    if not isinstance(ins, dict) or not ins:
        raise QualityError("instruments is missing")
    instruments, key = {}, QUALITY["instruments"].key
    for name, v in ins.items():
        if not key.fullmatch(str(name)) or not isinstance(v, dict):
            raise QualityError("an instrument name or value is not allowed")
        i_n, i_right = count_field(v.get("n"), f"instruments.{name}.n"), count_field(v.get("right"), f"instruments.{name}.right")
        i_cases, unit = count_field(v.get("cases"), f"instruments.{name}.cases"), v.get("unit")
        if i_right > i_n:
            raise QualityError(f"instruments.{name}: right is more than n")
        if i_cases < 1:
            raise QualityError(f"instruments.{name}: cases must be at least 1")
        if unit not in ("case", "question"):
            raise QualityError(f"instruments.{name}: unit must be 'case' or 'question'")
        if (unit == "case" and i_n != i_cases) or (unit == "question" and i_n < i_cases):
            raise QualityError(f"instruments.{name}: n does not fit {i_cases} cases counted by {unit}")
        instruments[name] = {"n": i_n, "right": i_right, "cases": i_cases, "unit": unit}
    vals = list(instruments.values())
    if sum(v["n"] for v in vals) != n or sum(v["right"] for v in vals) != right or sum(v["cases"] for v in vals) != n_cases:
        raise QualityError("the instruments do not add up to n, right and n_cases")
    failed = doc.get("failed")
    if not isinstance(failed, list) or not all(isinstance(x, str) and QUALITY_ID.fullmatch(x) for x in failed):
        raise QualityError("failed is not a list of case ids (q plus 3 or 4 digits)")
    if len(set(failed)) != len(failed):
        raise QualityError("failed lists a case id twice")
    if (len(failed) == 0) != (right == n):
        raise QualityError("failed must be empty exactly when right equals n")
    if len(failed) > n_cases or len(failed) > n - right:
        raise QualityError("failed lists more cases than n_cases or than the wrong units (n - right)")
    r = doc.get("runner")
    if not isinstance(r, dict):
        raise QualityError("the file declares no runner")
    runner = {}
    for k in ("name", "version", "commit"):
        if k in r:
            if not isinstance(r[k], str) or len(r[k]) > MAX_STRING:
                raise QualityError(f"runner.{k} is not a short string")
            runner[k] = r[k]
    return {"cases_sha256": sha, "n": n, "n_cases": n_cases, "right": right, "instruments": instruments, "failed": list(failed), "runner": runner}
