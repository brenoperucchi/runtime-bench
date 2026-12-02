# strata-bench protocols

What the runner sends and records, so results can be compared and challenged. There are three protocols. A result says which one it follows in `protocol.id`, and the dashboard shows it.

| | `standard-v1` | `standard-v2` | `standard-v3` |
|---|---|---|---|
| Schema | `strata-bench/v1` | `strata-bench/v2` (v1 plus new fields; v1 results stay valid) | `strata-bench/v3` (v2 plus new fields; v1 and v2 results stay valid) |
| How to run it | the default: no `--protocol` | `--protocol standard-v2` | `--protocol standard-v3 --suite decide` |
| What it measures | prompt and decode speed per prompt size, probes of short requests | everything in v1's text sizes, plus time to the first token, a short chat, a five-turn agent session with the prompt cache, and several clients at once | the `decide` suite: first token, a short chat, the medium and long prompts, a needle test with three codes hidden in a long text, and an imported quality count |
| Where the time to the first token comes from | not measured | measured by the client; includes the network, so a v2 result declares where the client ran (`runner.host_relation`) | as in v2 |
| Status | in use: the published results so far follow it | implemented and tested against test servers, with two blind reviews and a security check; its first measurement against a real Strata server is still to come | implemented and tested against test servers; no real measurement has been published yet |

Results of the three protocols sit side by side on the dashboard and are never ranked against each other on the fields only one of them has. [standard-v1](#standard-v1) comes first; [standard-v2](#standard-v2) and [standard-v3](#standard-v3) each build on the one before.

## standard-v1

### Prompts

Fixed public text in `strata_bench/prompts/` (excerpts of the Strata source, MIT). Their SHA-256 hashes are pinned in the code and written into every result; a result whose hashes differ is rejected by the validator. A checkout that changed line endings produces a different protocol and the runner refuses to start.

### Sampling and calls

Temperature 0, seed 42, a 256-token cap, and `cache_prompt` off for the size prompts. For each size there is 1 warm-up call and 3 measured runs. Each call starts with a constant first line per (size, run), so the server cannot answer from a previous call's cache by accident. A run that reuses more than a few prompt tokens is flagged as a warning.

### Measurements

- Sizes `short`, `medium`, `long`, `xlong`: prompt speed and decode speed in tokens per second, from the engine's own `timings`, median, minimum and maximum of the measured runs.
- `probe`: a fixed system prompt and one public code line per call, 1-token answers, 30 calls with the first 2 skipped. It measures the cached short-request path.
- `gprobe` (the `full` suite of `standard-v2`; not part of `standard-v1`): agent-shaped requests of about 150, 300 and 450 tokens, 30 calls per size, a different excerpt each time, 1 token out.

### Configuration identity

`config.args` and `config.env` are stored with paths replaced by the role of the flag that carries them and secrets redacted. The hash of that scrubbed block is `config_id`. Two results with the same `config_id` ran the same server arguments. `config_origin` says whether the config is what the setup wrote (`setup-default`) or yours (`custom-N`).

### Health

A call that fails because the server failed is recorded as a `failed` result: the kind is one of `crash`, `oom`, `garbage`, `hang`, `server_error`, and the place is the call name (for example `medium run 2`). Degenerate output means at least 40 words of which under 5% are distinct, or a long text with no letter or digit.

### What this does not prove (both protocols)

The hardware description is declared by the submitter. The runner checks the model file name and context size against the server, not the file contents. One result is one machine on one day. Different engine versions, configs or prompt sets are different measurements.

## standard-v2

`standard-v2` is additive. A result is written in schema `strata-bench/v2` and keeps every field of v1; the validator accepts both, and a v1 result must not carry the new fields. Run it with `--protocol standard-v2`.

- **What changes:** the four text sizes are requested as a stream (SSE) and thinking is fixed off (`reasoning_effort` none, `enable_thinking` false), so the first piece of text is the answer and not the start of reasoning. The texts and their hashes are the v1 ones. The probes and `gprobe` stay non-streamed one-token calls.
- **Time to first token (`ttft_ms`):** from just before the request is sent to the first non-empty piece of `content` or `reasoning_content`. Keep-alives and empty deltas do not count. It includes the network, so a v2 result declares `runner.host_relation` (`same-host`, `lan`, `remote`). `--host-relation` sets it; a loopback `--base` defaults to `same-host`, anything else must say.
- **Per request:** `runs[].stream` has `ttft_ms`, `total_ms`, `pieces` and `gap_ms` (p50, p95 and max of the time between pieces, null with fewer than two pieces). Per size: `sizes.<size>.ttft_ms` with median, min and max.
- **Speeds are still the engine's own** `timings`, read from the last chunk of the stream. A server that sends none gives an `incomplete` result (`no_stream_timings`), not a guess.
- **Failures:** a connection that closes before the stream finishes is a `crash`; an error event in the stream is `oom` or `server_error`. The server's own words are never kept. `failure.where` names are the same as in v1.
- `protocol.suite` names the profile that was run (see Suites below), and `protocol.blocks` lists the blocks that were asked for, in the order `first-token`, `chat`, `agent`, `clients`. `decode-curve` is reserved: it is not accepted until a protocol for it exists.

### The agent block (`standard` and `full` suites)

One conversation of five turns, repeated in one warm-up session and three measured ones. It measures what a coding agent does: a fixed system text and four tool definitions, a history that grows each turn, and a prompt cache that should keep every turn after the first from reading the past again.

- **Fixed texts, hashed:** `agent_system.txt`, `agent_tools.json` (four tools: `read_file`, `search`, `edit_file`, `run_command`), `agent_turns.json` (the turn template and five questions) and `agent_doc_1.txt` to `agent_doc_5.txt` (fixed slices of the public `xlong.txt`, 7,000 characters at most each). They are written for this project; `tools/make_agent_prompts.py --check` rebuilds them from `xlong.txt`.
- **Each turn** adds one document and one question as a new user message. The server's own answer (temperature 0, seed 42, at most 256 tokens) goes back into the history as the assistant message, so token counts differ between models and are recorded, not fixed. Requests are streamed, `cache_prompt` is true, and the tools are offered with `tool_choice: none` and never executed.
- **Sessions are separate:** the first line of the system text is `[strata-bench agent <warmup|run> <i>]`, so one session never reuses another's cache.
- **Per turn** (`runs[]` with `size: agent` and `turn: 1..5`): tokens read (`prompt_n`), tokens from the cache (`cache_n`), tokens generated, time to first token and the engine's own speeds. **Per session** (`agent.sessions[]`): `hit_pct`, `reread_tokens` and `new_tokens`. Before turn t the server has seen the previous turn plus its answer (`prior` tokens); `cache_n` of them should come back from the cache, so `hit_pct` is cache tokens over prior tokens across turns 2 to 5 (capped at 100) and `reread_tokens` is what was read again. **Per turn over the three sessions:** `agent.turns.<t>` with the median, min and max of each.
- **Warnings:** a session with under 50% of its past coming from the cache adds a warning (status `warnings`). It is slow, not invalid.
- **Skipped, not failed:** a server context under 16,384 tokens cannot hold the conversation, so the block is recorded in `protocol.skipped` with the reason `context_too_small` and no `agent` data. If nothing else was asked for, the run refuses (exit 2). The closed pairs are `agent` with `context_too_small` and `clients` with `no_parallel_slots`; the validator accepts no other block or reason.
- **Failures:** the same kinds as everywhere, with `failure.where` such as `agent run 2 turn 3`.
- `protocol.blocks` lists `agent` when it was asked for, and `protocol.agent` repeats the fixed settings (5 turns, 3 sessions, 1 warm-up, 256 tokens, cache on, `tool_choice` none); the validator rejects any other values.

### The chat block (every suite)

The fixed one-sentence prompt `short.txt`, streamed, with the answer capped at 100 tokens: 1 warm-up and 9 measured requests, each with its own first line (`[strata-bench chat run <i>]`) and `cache_prompt` false. It reports the first-token time and the decode speed of a short answer. Results go to `sizes.chat` (prompt and decode speed, prompt time, `ttft_ms`) and `runs[]` with `size: chat`. `protocol.chat` repeats the fixed settings and the validator rejects any other values.

### The clients block (`full` suite)

Several clients at once, as when a team or a few agents share one server. For N = 2, 4 and 8, N clients each send the public `medium.txt` (own first line `[strata-bench clients <N> <warmup|run> <round> <client>]`, `cache_prompt` false, streamed, at most 128 tokens). All N start together on a barrier. Each N gets 1 warm-up round and 2 measured rounds.

- **Per N** (`clients[]`): `requests` (measured requests sent), `errors`, `total_tps` (tokens all clients generated divided by the time from the common start to the last finish, median over the measured rounds; the common start is taken just before the barrier releases the clients, the end is the moment the last client's answer (or refusal) was complete, as each client records it, and a round in which nothing was generated counts as 0), and the p50 and p95 (nearest rank, over all measured requests of that N) of the first-token time and of the whole request's latency.
- **A refusal with 429 is counted, not failed:** a client the server turns away with HTTP 429 (too many requests) adds to `errors`, its `runs[]` entry carries `error_status` and no timings, and the result gets a warning, because that round served fewer than N clients. A 429 during a warm-up round also gives a warning, but it does not count in `errors` or `requests`, which are measured-round counters. Any other failure of a request is a failure of the server: a closed connection, a stream that ends early, a timeout, degenerate output, any 5xx, and in particular 503, which Strata answers while its engine restarts or after it died. The run stops with status `failed` and `failure.where` such as `clients 4 round 2` or `clients 4 warmup 1`. When several clients fail in one round the failure recorded is the first of crash, oom, garbage, hang, server_error, whatever order they finished in. A 4xx other than 429 is the client's own mistake and leaves the result `incomplete`.
- **Every request turned away** for an N leaves that row's numbers empty (null) and adds a warning.
- **Skipped, not failed:** a server that reports `total_slots` under 2 in `/props` cannot serve clients at once, so the block is recorded in `protocol.skipped` with `no_parallel_slots`. A server that does not report slots is run anyway. More clients than slots simply queue, which is part of what the block measures.
- `protocol.clients` repeats the fixed settings (counts `2,4,8`, 2 rounds, 1 warm-up round, 128 tokens) and the validator rejects any other values.

### Suites (`--suite`)

`--protocol standard-v2` with no `--suite` runs the `standard` suite. A suite is its own fixed list of blocks, and nobody picks sizes: the run takes no list of them.

| Suite | Runs | Blocks listed |
|---|---|---|
| `quick` | chat, medium, long | `first-token`, `chat` |
| `standard` | chat, medium, long, xlong, agent | `first-token`, `chat`, `agent` |
| `full` | standard plus clients and gprobe | `first-token`, `chat`, `agent`, `clients` |

### Profiles: the sizes of a result

Results are only comparable when everybody measured the same things, so nobody picks sizes. A result has exactly the `sizes` of its profile, and the validator (Python, the upload page and the Worker alike) rejects anything else:

| Profile | `sizes` of the result |
|---|---|
| `standard-v1` | `probe`, `medium`, `long`, `xlong` |
| `standard-v2` `quick` | `chat`, `medium`, `long` |
| `standard-v2` `standard` | `chat`, `medium`, `long`, `xlong` (and the `agent` block) |
| `standard-v2` `full` | `chat`, `medium`, `long`, `xlong`, `gprobe150`, `gprobe300`, `gprobe450` (and the `agent` and `clients` blocks) |

A `failed` result is a health entry and may stop anywhere. Fifteen results were measured before this rule, with sizes picked under the plans of the time (twelve were already published, and three came from a window that ran the afternoon the rule was decided), and a closed list in `strata_bench/validate.py` (`LEGACY`, by the sha256 of each file) keeps them: they are marked legacy on the dashboard, and the list does not grow.

A block the server cannot run is skipped with its closed reason and still listed in `protocol.blocks`; the suite keeps its name. The validator ties each suite name to exactly its list of blocks. Before anything is measured the run prints how many requests it will send, because how long that takes depends on the machine (the `standard` suite can take 30 to 60 minutes on a slow GPU). Ctrl+C keeps what was measured as an `incomplete` result.

### What the validator asks of a v2 result

- **Numbers are numbers.** Every measured value (timings, token counts, summaries, first-token and clients numbers, `http_status`) must be a finite number or null; a string or a boolean there is refused, so no text can ride in a metric.
- **A block listed in `protocol.blocks` must bring its content** unless it was skipped or the result is `failed`, and the content is checked request by request, not by count: `first-token` needs a `ttft_ms` summary with a numeric median for every text size that has one, and streamed runs of that size; `chat` needs `sizes.chat` and its measured runs numbered 1 to 9, each once and each streamed; `agent` needs sessions 1 to 3 with their four fields, and one measured run for every (session, turn) pair, each once and each streamed; `clients` needs the rows for 2, 4 and 8 clients with every field, and for each N one measured run for every (round, client), each once, either streamed or a 429 refusal without a stream, with the row's `errors` equal to the refusals counted. A result cannot claim a block it did not measure, or measure one request twice and call it two.
- **A skip is checked against the result:** `agent` skipped with `context_too_small` needs a numeric top-level `n_ctx` under 16,384.
- **The server's own words stay out.** `finish_reason` is recorded as `stop`, `length`, `tool_calls`, `content_filter` or `function_call`, and anything else as `other`; the validator accepts only those (or null), and likewise only `ok` or `garbage` for `output_check`, `warmup` or `run` for `kind`, and the known size and block names for `size`. The text of an error event is never kept. A string or key with an unpaired UTF-16 surrogate is refused (it cannot be written as UTF-8, and the two validators would read it differently), and NaN and Infinity are not JSON and are refused everywhere results are read.
- **Python and JavaScript agree.** Both validators read the same `docs/schema.json`, look only at a result's own keys (not names every object inherits), list problems in one fixed key order, match patterns as ASCII, scan the same text for paths and secrets, never echo an unusual value in a message (a short plain value is shown, anything else is not), and are tested against each other on hundreds of edited results.

### Notes on measuring

- **The stream reader** follows SSE framing: a blank line ends an event and an event may span several `data:` lines. A connection that ends inside an event, or after only keep-alive comments, counts as a crash unless the stream already finished with its closing `timings` (Strata sends a keep-alive for every line of prompt processing, so a server that dies while reading the prompt looks like this). An event that is complete but not JSON, or a 200 answer whose content type is not `text/event-stream` and that carried no event, leaves the result `incomplete`.
- **`cache_prompt`** is sent as documented, but a server may ignore it (Strata does). What keeps a request from reading another's cache is its own first line (`[strata-bench ...]`), which differs per request, per session and per client.
- **`reread_tokens` and `hit_pct`** compare each turn with the tokens the server had already seen. If the server's chat template renders an old answer differently from how it generated it (for example without an empty thinking block), that difference is counted as read again even when the cache worked. Compare it with the previous turn's `predicted_n` before blaming the cache.
- **Percentiles** are nearest rank over all measured requests of that N: with N = 2 and 2 rounds there are 4 samples, so p95 is the largest.

### What the scout's review added to the gate

- **Leaks are judged on the decoded text.** The path, address and token patterns run over every string and every key of the result, decoded and in one fixed order (not over its JSON spelling, where a newline or a NUL in front of a token hid it). A string with an unpaired surrogate is refused first.
- **Credentials and addresses stay out of the recorded configuration.** The runner replaces the value of any flag whose name says it carries a credential (`api-key`, `token`, `secret`, `passw`, `credential`, `bearer`, `auth`) with `<redacted>`, and of any flag whose name says it carries an address (`host`, `url`, `uri`, `endpoint`, `proxy`, `bind`, `address`) with `<host>`, in both `--flag value` and `--flag=value` forms. The gate refuses a result whose arguments still carry one.
- **Numbers stay in range.** Any number JavaScript cannot read exactly or at all (an integer of 400 digits, `1e400`) is refused, and so is a request that names itself with one.
- **A finished request is complete.** For every block, a measured request needs its first-token time, total time, the engine's timings (`prompt_n`, `prompt_ms`, `prompt_per_second`, `predicted_n`, `predicted_per_second`), its token counts and both hashes; the size summaries (`prompt_tps`, `decode_tps`, `prompt_ms`, `ttft_ms`), the agent's per-turn summaries and the clients' rows carry their numbers too, and a clients row with no answered request has null metrics.
- **A result agrees with itself about health.** A degenerate answer needs a `failed` result, a refused request needs `warnings` (or `failed`), status `ok` carries no warnings, status `warnings` carries at least one, and an error text only belongs to a `failed` result.
- **Nesting is bounded.** More than 20 levels is refused before anything walks the result, in both validators, without recursion.

### Declared text is limited, and the gate is a filter

Fields the person who ran the benchmark fills in (the label, names of hardware, model and build, notes in warnings) are limited text: any string or key is at most 200 characters, and the filters described above refuse paths, private addresses, private hostnames (a name ending in `.internal`, `.local`, `.lan`, `.corp`, `.home`, `.intranet`, `.localdomain` or `.private`), tokens with a known prefix, credentials in the recorded arguments and unpaired surrogates. These are filters, not a proof: they cannot tell a harmless sentence from one that hides a secret in plain words. **Read a result file before you share it**, and keep free text out of it.

## standard-v3

`standard-v3` is additive to `standard-v2`. A result is written in schema `strata-bench/v3`, keeps every field of v2 (including `runner.host_relation`, the suite and its blocks, and the closed skip reasons), and the validator accepts all three schemas. A v1 or v2 result must not carry the new fields. Run it with `--protocol standard-v3 --suite decide`; `decide` is the only suite of this protocol.

### The decide suite

| Suite | Runs | Blocks listed |
|---|---|---|
| `decide` | chat, medium, long, needle | `first-token`, `chat`, `needle`, `quality` |

The sizes measured are `chat`, `medium` and `long`, with the same prompts and the same streamed calls as the v2 `quick` suite (thinking off, first-token time, the same hashes). `needle` is a block, not a size, and `quality` is imported, not run. `sizes` holds exactly `chat`, `medium` and `long`.

### The needle block

A test of whether the server finds what it was told at a long context, and how long that takes.

- **Three seeds, one request each.** For each seed the runner builds a haystack from the public prompts: `medium.txt`, `long.txt` and `xlong.txt`, each without its first paragraph (the task it asks for), joined and repeated as often as needed, and cut at a line break. The prompt hashes are in `protocol.prompt_sha256` as for the other prompts.
- **Three codes per seed.** Each code is `VAULT-` and five digits, derived from the SHA-256 of the seed and the depth, written on a line of its own as `Vault access code N of 3: VAULT-xxxxx` and placed at 10, 50 and 90 percent of the haystack. The question asks for the three codes, in order, separated by spaces.
- **Size.** The target is the smaller of 200,000 tokens and 90% of the server context. The runner first sends one small calibration request to measure characters per token from the server's own `usage.prompt_tokens` (3.5 when the server gives no count), then sizes the haystack to the target. The real prompt tokens are recorded, and a prompt more than 10% off the target adds a warning.
- **Request.** Streamed, thinking off, temperature 0, at most 32 tokens, `cache_prompt` false, and a first line of its own (`[strata-bench needle run <seed>]`).
- **Found.** A code counts as found when its text appears in the answer. The answer is never stored, only its hash.
- **Per request** (`runs[]` with `size: needle`): `needle` with `seed`, `codes` (3), `found` and `target_tokens`, plus the usual tokens, first-token time and wall time. **Top level** `needle`: `seeds` (3), `codes` (9), `found`, `target_tokens`, and the median, minimum and maximum over the seeds of `prompt_tokens`, `ttft_ms` and `wall_ms`.
- **Skipped, not failed:** a server context under 32,768 tokens skips the block with the reason `context_too_small` and no `needle` data.
- `protocol.needle` repeats the fixed settings and the validator rejects any other values.

### Where the speed comes from: `speed_source`

`protocol.speed_source` is `engine` or `stream`, for the whole run, and every request repeats it in `runs[].speed_source`.

- `engine`: the server sent `timings` and the speeds are its own, as in v2.
- `stream`: the server sent no `timings` (Basalt is one). The runner then derives the speeds from the stream: decode speed is `usage.completion_tokens` divided by the time between the first and the last piece of text, and prompt speed is `usage.prompt_tokens` divided by the time to the first token. These go in `runs[].stream.decode_tps` and `runs[].stream.prompt_tps`, there are no `timings`, and the size summaries are built from them. A stream without `usage` is not measured, because counting pieces is not counting tokens. The tokens the server reused from its cache are unknown in this mode.
- **A run is one or the other.** The first request decides. A server that sends timings for some requests and not for others stops the run.
- **Why stream numbers are not comparable with engine ones.** Prompt speed taken from the time to the first token includes the network, the queue and the first sampling step, not only prompt processing, so it reads lower than the engine's figure for the same work. Decode speed from the stream depends on how the server groups tokens into pieces and on the network, and it leaves out the first token. The two kinds of number answer slightly different questions. The validator accepts both, the result carries a warning, and the dashboard marks stream results with a `stream` badge. Compare a stream result only with other stream results.

### The quality block (imported)

The runner does not run quality cases. A separate tool, llm-bench, runs them and writes a file with the schema `quality-mini/v1`; `--quality-result PATH` imports it. The result gets only counts and opaque ids:

- **Copied:** `cases_sha256` (the hash of the case set), `n`, `n_cases` and `right`, `instruments` (a name with its own `n`, `right`, `cases` and `unit`, for example `goldset` and `mfc`), `failed` (case ids of the form `q003`, nothing else) and `runner` (name, version and commit of llm-bench; the commit is any short string such as `abc1234+dirty`).
- **The unit.** `n` and `right` count scoring units, not cases. An instrument with `unit` `case` scores one unit per case, so its `n` equals its `cases` (goldset: 10 cases, n 10). An instrument with `unit` `question` asks several questions per case, so its `n` is at least its `cases` (mfc: 10 cases of 12 questions, n 120). Top-level `n` is the sum of the instruments' `n` (130 here), `right` the sum of their `right`, and `n_cases` the sum of their `cases` (20). The top-level `n` mixes units, so it is never a rate base: compare an instrument with the same instrument, and use the Wilson interval on that instrument's own `n`. The pages show no global rate; the A/B page adds only a plain mean of the instrument rates, outside every verdict.
- **What `failed` means.** It lists CASES (opaque ids `q001` to `q020`, pattern `q` plus 3 or 4 digits), not units. A case is listed when any of its scoring units was wrong, once, so one case with two wrong questions adds one id and two to the wrong units (`n` 4, `right` 2, `failed` `["q002"]` is valid). Hence `failed` has at most `n - right` ids and at most `n_cases` ids, no repeats, and it is empty exactly when `right` equals `n`: `right` below `n` with an empty list is refused, and so is `right` equal to `n` with a non-empty one.
- **Not copied:** the file's model, server, date and schema fields, and any other key. No prompt, no answer and no free text is ever read into the result.
- **Checked on import:** the schema string; each instrument's `unit` is `case` or `question`, its `cases` is an integer of at least 1, `n` equals `cases` for `case` and is at least `cases` for `question`, and `right` is not above `n`; the instruments add up to `n`, `right` and `n_cases`; `right` is not above `n`; the `failed` rules above; and the file's model family and quantization are the speed run's. A file that fails any of these is refused with a clear error.
- **Skipped, not failed:** a server context under 16,384 tokens cannot hold the conversation, so the block is recorded in `protocol.skipped` with the reason `context_too_small` and no `agent` data. If nothing else was asked for, the run refuses (exit 2). The closed pairs are `agent` with `context_too_small` and `clients` with `no_parallel_slots`; the validator accepts no other block or reason.
- **Failures:** the same kinds as everywhere, with `failure.where` such as `agent run 2 turn 3`.
- `protocol.blocks` lists `agent` when it was asked for, and `protocol.agent` repeats the fixed settings (5 turns, 3 sessions, 1 warm-up, 256 tokens, cache on, `tool_choice` none); the validator rejects any other values.

### The chat block (every suite)

The fixed one-sentence prompt `short.txt`, streamed, with the answer capped at 100 tokens: 1 warm-up and 9 measured requests, each with its own first line (`[strata-bench chat run <i>]`) and `cache_prompt` false. It reports the first-token time and the decode speed of a short answer. Results go to `sizes.chat` (prompt and decode speed, prompt time, `ttft_ms`) and `runs[]` with `size: chat`. `protocol.chat` repeats the fixed settings and the validator rejects any other values.

### The clients block (`full` suite)

Several clients at once, as when a team or a few agents share one server. For N = 2, 4 and 8, N clients each send the public `medium.txt` (own first line `[strata-bench clients <N> <warmup|run> <round> <client>]`, `cache_prompt` false, streamed, at most 128 tokens). All N start together on a barrier. Each N gets 1 warm-up round and 2 measured rounds.

- **Per N** (`clients[]`): `requests` (measured requests sent), `errors`, `total_tps` (tokens all clients generated divided by the time from the common start to the last finish, median over the measured rounds; the common start is taken just before the barrier releases the clients, the end is the moment the last client's answer (or refusal) was complete, as each client records it, and a round in which nothing was generated counts as 0), and the p50 and p95 (nearest rank, over all measured requests of that N) of the first-token time and of the whole request's latency.
- **A refusal with 429 is counted, not failed:** a client the server turns away with HTTP 429 (too many requests) adds to `errors`, its `runs[]` entry carries `error_status` and no timings, and the result gets a warning, because that round served fewer than N clients. A 429 during a warm-up round also gives a warning, but it does not count in `errors` or `requests`, which are measured-round counters. Any other failure of a request is a failure of the server: a closed connection, a stream that ends early, a timeout, degenerate output, any 5xx, and in particular 503, which Strata answers while its engine restarts or after it died. The run stops with status `failed` and `failure.where` such as `clients 4 round 2` or `clients 4 warmup 1`. When several clients fail in one round the failure recorded is the first of crash, oom, garbage, hang, server_error, whatever order they finished in. A 4xx other than 429 is the client's own mistake and leaves the result `incomplete`.
- **Every request turned away** for an N leaves that row's numbers empty (null) and adds a warning.
- **Skipped, not failed:** a server that reports `total_slots` under 2 in `/props` cannot serve clients at once, so the block is recorded in `protocol.skipped` with `no_parallel_slots`. A server that does not report slots is run anyway. More clients than slots simply queue, which is part of what the block measures.
- `protocol.clients` repeats the fixed settings (counts `2,4,8`, 2 rounds, 1 warm-up round, 128 tokens) and the validator rejects any other values.

### Suites (`--suite`)

`--protocol standard-v2` with no `--suite` runs the `standard` suite. A suite is its own fixed list of blocks, and nobody picks sizes: the run takes no list of them.

| Suite | Runs | Blocks listed |
|---|---|---|
| `quick` | chat, medium, long | `first-token`, `chat` |
| `standard` | chat, medium, long, xlong, agent | `first-token`, `chat`, `agent` |
| `full` | standard plus clients and gprobe | `first-token`, `chat`, `agent`, `clients` |

### Profiles: the sizes of a result

Results are only comparable when everybody measured the same things, so nobody picks sizes. A result has exactly the `sizes` of its profile, and the validator (Python, the upload page and the Worker alike) rejects anything else:

| Profile | `sizes` of the result |
|---|---|
| `standard-v1` | `probe`, `medium`, `long`, `xlong` |
| `standard-v2` `quick` | `chat`, `medium`, `long` |
| `standard-v2` `standard` | `chat`, `medium`, `long`, `xlong` (and the `agent` block) |
| `standard-v2` `full` | `chat`, `medium`, `long`, `xlong`, `gprobe150`, `gprobe300`, `gprobe450` (and the `agent` and `clients` blocks) |

A `failed` result is a health entry and may stop anywhere. Fifteen results were measured before this rule, with sizes picked under the plans of the time (twelve were already published, and three came from a window that ran the afternoon the rule was decided), and a closed list in `strata_bench/validate.py` (`LEGACY`, by the sha256 of each file) keeps them: they are marked legacy on the dashboard, and the list does not grow.

A block the server cannot run is skipped with its closed reason and still listed in `protocol.blocks`; the suite keeps its name. The validator ties each suite name to exactly its list of blocks. Before anything is measured the run prints how many requests it will send, because how long that takes depends on the machine (the `standard` suite can take 30 to 60 minutes on a slow GPU). Ctrl+C keeps what was measured as an `incomplete` result.

### What the validator asks of a v2 result

- **Numbers are numbers.** Every measured value (timings, token counts, summaries, first-token and clients numbers, `http_status`) must be a finite number or null; a string or a boolean there is refused, so no text can ride in a metric.
- **A block listed in `protocol.blocks` must bring its content** unless it was skipped or the result is `failed`, and the content is checked request by request, not by count: `first-token` needs a `ttft_ms` summary with a numeric median for every text size that has one, and streamed runs of that size; `chat` needs `sizes.chat` and its measured runs numbered 1 to 9, each once and each streamed; `agent` needs sessions 1 to 3 with their four fields, and one measured run for every (session, turn) pair, each once and each streamed; `clients` needs the rows for 2, 4 and 8 clients with every field, and for each N one measured run for every (round, client), each once, either streamed or a 429 refusal without a stream, with the row's `errors` equal to the refusals counted. A result cannot claim a block it did not measure, or measure one request twice and call it two.
- **A skip is checked against the result:** `agent` skipped with `context_too_small` needs a numeric top-level `n_ctx` under 16,384.
- **The server's own words stay out.** `finish_reason` is recorded as `stop`, `length`, `tool_calls`, `content_filter` or `function_call`, and anything else as `other`; the validator accepts only those (or null), and likewise only `ok` or `garbage` for `output_check`, `warmup` or `run` for `kind`, and the known size and block names for `size`. The text of an error event is never kept. A string or key with an unpaired UTF-16 surrogate is refused (it cannot be written as UTF-8, and the two validators would read it differently), and NaN and Infinity are not JSON and are refused everywhere results are read.
- **Python and JavaScript agree.** Both validators read the same `docs/schema.json`, look only at a result's own keys (not names every object inherits), list problems in one fixed key order, match patterns as ASCII, scan the same text for paths and secrets, never echo an unusual value in a message (a short plain value is shown, anything else is not), and are tested against each other on hundreds of edited results.

### Notes on measuring

- **The stream reader** follows SSE framing: a blank line ends an event and an event may span several `data:` lines. A connection that ends inside an event, or after only keep-alive comments, counts as a crash unless the stream already finished with its closing `timings` (Strata sends a keep-alive for every line of prompt processing, so a server that dies while reading the prompt looks like this). An event that is complete but not JSON, or a 200 answer whose content type is not `text/event-stream` and that carried no event, leaves the result `incomplete`.
- **`cache_prompt`** is sent as documented, but a server may ignore it (Strata does). What keeps a request from reading another's cache is its own first line (`[strata-bench ...]`), which differs per request, per session and per client.
- **`reread_tokens` and `hit_pct`** compare each turn with the tokens the server had already seen. If the server's chat template renders an old answer differently from how it generated it (for example without an empty thinking block), that difference is counted as read again even when the cache worked. Compare it with the previous turn's `predicted_n` before blaming the cache.
- **Percentiles** are nearest rank over all measured requests of that N: with N = 2 and 2 rounds there are 4 samples, so p95 is the largest.

### What the scout's review added to the gate

- **Leaks are judged on the decoded text.** The path, address and token patterns run over every string and every key of the result, decoded and in one fixed order (not over its JSON spelling, where a newline or a NUL in front of a token hid it). A string with an unpaired surrogate is refused first.
- **Credentials and addresses stay out of the recorded configuration.** The runner replaces the value of any flag whose name says it carries a credential (`api-key`, `token`, `secret`, `passw`, `credential`, `bearer`, `auth`) with `<redacted>`, and of any flag whose name says it carries an address (`host`, `url`, `uri`, `endpoint`, `proxy`, `bind`, `address`) with `<host>`, in both `--flag value` and `--flag=value` forms. The gate refuses a result whose arguments still carry one.
- **Numbers stay in range.** Any number JavaScript cannot read exactly or at all (an integer of 400 digits, `1e400`) is refused, and so is a request that names itself with one.
- **A finished request is complete.** For every block, a measured request needs its first-token time, total time, the engine's timings (`prompt_n`, `prompt_ms`, `prompt_per_second`, `predicted_n`, `predicted_per_second`), its token counts and both hashes; the size summaries (`prompt_tps`, `decode_tps`, `prompt_ms`, `ttft_ms`), the agent's per-turn summaries and the clients' rows carry their numbers too, and a clients row with no answered request has null metrics.
- **A result agrees with itself about health.** A degenerate answer needs a `failed` result, a refused request needs `warnings` (or `failed`), status `ok` carries no warnings, status `warnings` carries at least one, and an error text only belongs to a `failed` result.
- **Nesting is bounded.** More than 20 levels is refused before anything walks the result, in both validators, without recursion.

### Declared text is limited, and the gate is a filter

Fields the person who ran the benchmark fills in (the label, names of hardware, model and build, notes in warnings) are limited text: any string or key is at most 200 characters, and the filters described above refuse paths, private addresses, private hostnames (a name ending in `.internal`, `.local`, `.lan`, `.corp`, `.home`, `.intranet`, `.localdomain` or `.private`), tokens with a known prefix, credentials in the recorded arguments and unpaired surrogates. These are filters, not a proof: they cannot tell a harmless sentence from one that hides a secret in plain words. **Read a result file before you share it**, and keep free text out of it.

## standard-v3

`standard-v3` is additive to `standard-v2`. A result is written in schema `strata-bench/v3`, keeps every field of v2 (including `runner.host_relation`, the suite and its blocks, and the closed skip reasons), and the validator accepts all three schemas. A v1 or v2 result must not carry the new fields. Run it with `--protocol standard-v3 --suite decide`; `decide` is the only suite of this protocol.

### The decide suite

| Suite | Runs | Blocks listed |
|---|---|---|
| `decide` | chat, medium, long, needle | `first-token`, `chat`, `needle`, `quality` |

The sizes measured are `chat`, `medium` and `long`, with the same prompts and the same streamed calls as the v2 `quick` suite (thinking off, first-token time, the same hashes). `needle` is a block, not a size, and `quality` is imported, not run. `sizes` holds exactly `chat`, `medium` and `long`.

### The needle block

A test of whether the server finds what it was told at a long context, and how long that takes.

- **Three seeds, one request each.** For each seed the runner builds a haystack from the public prompts: `medium.txt`, `long.txt` and `xlong.txt`, each without its first paragraph (the task it asks for), joined and repeated as often as needed, and cut at a line break. The prompt hashes are in `protocol.prompt_sha256` as for the other prompts.
- **Three codes per seed.** Each code is `VAULT-` and five digits, derived from the SHA-256 of the seed and the depth, written on a line of its own as `Vault access code N of 3: VAULT-xxxxx` and placed at 10, 50 and 90 percent of the haystack. The question asks for the three codes, in order, separated by spaces.
- **Size.** The target is the smaller of 200,000 tokens and 90% of the server context. The runner first sends one small calibration request to measure characters per token from the server's own `usage.prompt_tokens` (3.5 when the server gives no count), then sizes the haystack to the target. The real prompt tokens are recorded, and a prompt more than 10% off the target adds a warning.
- **Request.** Streamed, thinking off, temperature 0, at most 32 tokens, `cache_prompt` false, and a first line of its own (`[strata-bench needle run <seed>]`).
- **Found.** A code counts as found when its text appears in the answer. The answer is never stored, only its hash.
- **Per request** (`runs[]` with `size: needle`): `needle` with `seed`, `codes` (3), `found` and `target_tokens`, plus the usual tokens, first-token time and wall time. **Top level** `needle`: `seeds` (3), `codes` (9), `found`, `target_tokens`, and the median, minimum and maximum over the seeds of `prompt_tokens`, `ttft_ms` and `wall_ms`.
- **Skipped, not failed:** a server context under 32,768 tokens skips the block with the reason `context_too_small` and no `needle` data.
- `protocol.needle` repeats the fixed settings and the validator rejects any other values.

### Where the speed comes from: `speed_source`

`protocol.speed_source` is `engine` or `stream`, for the whole run, and every request repeats it in `runs[].speed_source`.

- `engine`: the server sent `timings` and the speeds are its own, as in v2.
- `stream`: the server sent no `timings` (Basalt is one). The runner then derives the speeds from the stream: decode speed is `usage.completion_tokens` divided by the time between the first and the last piece of text, and prompt speed is `usage.prompt_tokens` divided by the time to the first token. These go in `runs[].stream.decode_tps` and `runs[].stream.prompt_tps`, there are no `timings`, and the size summaries are built from them. A stream without `usage` is not measured, because counting pieces is not counting tokens. The tokens the server reused from its cache are unknown in this mode.
- **A run is one or the other.** The first request decides. A server that sends timings for some requests and not for others stops the run.
- **Why stream numbers are not comparable with engine ones.** Prompt speed taken from the time to the first token includes the network, the queue and the first sampling step, not only prompt processing, so it reads lower than the engine's figure for the same work. Decode speed from the stream depends on how the server groups tokens into pieces and on the network, and it leaves out the first token. The two kinds of number answer slightly different questions. The validator accepts both, the result carries a warning, and the dashboard marks stream results with a `stream` badge. Compare a stream result only with other stream results.

### The quality block (imported)

The runner does not run quality cases. A separate tool, llm-bench, runs them and writes a file with the schema `quality-mini/v1`; `--quality-result PATH` imports it. The result gets only counts and opaque ids:

- **Copied:** `cases_sha256` (the hash of the case set), `n` and `right`, `instruments` (a name with its own `n` and `right`, for example `goldset` and `mfc`), `failed` (case ids of the form `q003`, nothing else) and `runner` (name, version and commit of llm-bench).
- **Not copied:** the file's model, server, date and schema fields, and any other key. No prompt, no answer and no free text is ever read into the result.
- **Checked on import:** the schema string; the instruments' `n` and `right` add up to `n` and `right`; `right` is not above `n`; the number of failed ids is `n` minus `right`; and the file's model family and quantization are the speed run's. A file that fails any of these is refused with a clear error.
- **Skipped, not failed:** without a file, the block is recorded in `protocol.skipped` with the reason `quality_result_missing`.
- `protocol.quality` repeats the fixed settings llm-bench declares (temperature 0, reasoning off, automatic scoring) and the validator rejects any other values. The score is a count of units answered right, never a judgment by a model.

### What the validator asks of a v3 result

- **Identity:** schema `strata-bench/v3`, `protocol.id` `standard-v3`, suite `decide` with exactly the blocks `first-token`, `chat`, `needle`, `quality`, and the measured sizes `chat`, `medium`, `long`.
- **Needle:** present unless skipped with `context_too_small` while the numeric `n_ctx` is under 32,768; `seeds` is 3, `codes` is 9, `found` is not above `codes`, and the runs of size `needle` match.
- **Quality:** present unless skipped with `quality_result_missing`; the sums of `n`, `right` and `n_cases`, the per-instrument unit rules, the `failed` rules (at most `n - right` and `n_cases` unique ids, empty exactly when `right` equals `n`) and the id and hash patterns hold as described above.
- **Speed source:** with `engine`, every finished request has the engine timings v2 requires; with `stream`, none has timings and each has `stream.decode_tps` and `stream.prompt_tps`; `protocol.speed_source` matches every request.
- **Nothing backwards:** v1 and v2 results must not carry `needle`, `quality`, `speed_source` or the new `stream` fields. The gate's key whitelist already refuses any key it does not know.
