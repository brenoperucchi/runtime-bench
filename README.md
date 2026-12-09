# runtime-bench

Community measurements of local LLM inference runtimes with fixed public prompts, and a health view of the failures people run into. It works with any server that speaks the OpenAI-style streaming API and reports usage. [Strata](https://github.com/Niko1221/Strata) and llama.cpp servers are the ones it was built against.

runtime-bench was called strata-bench. The schema ids in result files still use the old name (strata-bench/v1 to v3).

**Results and dashboard: https://brenoperucchi.github.io/runtime-bench/**

<p align="center">
  <a href="https://brenoperucchi.github.io/runtime-bench/quick.html">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/quick-dark.png">
      <img src="docs/img/quick.png" alt="The runtime-bench quick view: a list of results on the left, one card per selected result, and a bar chart of the prompt speed at each prompt size" width="900">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://brenoperucchi.github.io/runtime-bench/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/dashboard-dark.png">
      <img src="docs/img/dashboard.png" alt="The runtime-bench dashboard: a summary strip, a full-width speed map of every result, what changed between engine releases, drawn against a noise band, and the same model on an RTX 5090 and a Tesla V100S" width="900">
    </picture>
  </a>
</p>

runtime-bench is an independent project. It is not part of any of the runtimes it measures and is not maintained by their authors. MIT licensed.

## What you get

- A runner that measures a server you already run and writes one `result.json` per configuration. The schema is `strata-bench/v1`, or `strata-bench/v2` with `--protocol standard-v2`.
- A validator that gates what gets published. It accepts only results of the public protocol and refuses anything that looks like a local path, a private address or a secret.
- A dashboard and a quick view, described below.

## Dashboard

A one-line summary sits above four tabs: results, machines, engine versions, contributors, latest and failed runs. The contributors count links to a thank-you page that lists everyone who sent a result.

**Dashboard tab.** It opens with a speed map, one point per result: further right means a faster prompt, higher up means a faster answer. Drag on the chart to zoom into an area, and right-click to zoom out. The buttons zoom or fit the chart to the data. Expand opens the map over the page, and there the mouse wheel zooms around the pointer.

Below it, a "What changed" panel draws every change against the run-to-run noise band, in three tabs:

- Releases: one row per engine release, over every machine.
- By GPU: each machine's comparisons in compact rows.
- Configurations: the arguments that differ.

The panel keeps its height as results grow, because groups fold and long lists stop at five rows. It says "insufficient data" instead of a verdict until three machines back a release. A pair where the build and the configuration changed together is shown but flagged, since the numbers cannot say which one moved them. The same model on different machines has its own view.

A legacy result that has only the short prompts (`gprobe`) has no medium or long speed. It is compared by the time to read the prompt, where a drop is the improvement, in its own table.

**Results tab.** It lists every result with prompt and decode speeds side by side for the same model and config. A link with a filter (`?by=name`) opens on it. Tick two or three results and Compare opens them side by side with a scoreboard of who leads on more measures. Only measures present in every selected result count, and a lead inside the noise band is a tie. The page says that this counts measures: it does not show that one setup is better overall, or why.

**Community reports tab.** It lists the community reports of the Strata repository, read by `tools/import_strata_reports.py` into `docs/community.json` with the commit and source of each. The columns are CPU, RAM, GPU and VRAM, engine version, quantisation, context, and the 4K, 32K and 128K prompt and decode speeds. You can filter by version and quantisation and sort by any column. The short chat, the 16K prompt and HumanEval are in the file, but too few reports state them to earn a column.

Two more filters narrow the list. Show picks the full reports (those that state the prompt speed at 4K, 32K and 128K and the decode speed), the ones with at least one speed, or all of them. Context limits the context the reporter ran with: up to 32K, 128K, 256K, 1M, or over 1M. A notice on the tab says these reports are not comparable with the results, and they are never ranked with them.

**Health tab.** It lists the catastrophic failures that runs recorded: crash, out of memory, degenerate output, hang and server error.

## Quick view

[`quick.html`](https://brenoperucchi.github.io/runtime-bench/quick.html) draws one measurement for up to three results as bars, with a card for each result and a table of the change against a baseline. A change inside the noise band is shown as noise, never as a win.

- The result list is newest first. Results sent under your name come first when the link has `?by=your-name`.
- Filters opens a dialog to search by name, GPU, model, quantisation, protocol, engine version and date.
- With no link, it opens on the three newest results of the most complete protocol that has at least three.
- You can drop your own `*.result.json` files onto the page. They are checked in the browser with the public validator and are never uploaded.

The idea comes from a viewer by dshein-alt (issue 32 of the old strata-bench repository).

## Run it

You need Python 3.10 or newer (standard library only) and a running server.

```
python3 -m runtime_bench run --base http://127.0.0.1:18299 --config yourmodel.json \
    --origin setup-default --label myrig-0142-default --out results/ --identity my-identity.json
python3 -m runtime_bench validate results/*.result.json
```

Add `--protocol standard-v2` to also measure the time to the first token, a five-turn agent session with the prompt cache on, and 2, 4 and 8 clients at once (`--suite quick`, `standard` or `full`). The guide has the details.

Then send the file with the [upload page](https://brenoperucchi.github.io/runtime-bench/submit.html), a pull request that adds it under `results/`, or a "Submit a result" issue. The step-by-step guide, with the identity file and what each status means, is in [docs/SUBMIT.md](docs/SUBMIT.md). What exactly is sent and recorded is in [docs/PROTOCOL.md](docs/PROTOCOL.md).

## How it behaves

- Attach mode: you start and stop the server. The runner refuses to measure (exit 2) if the server's model file or context differs from the config's, if a prompt file was modified, or if the result file already exists. It never overwrites a result.
- It saves after every call. A run that stops early keeps what it measured: exit 3, with status `failed` when the server failed (crash, out of memory, degenerate output, hang, 5xx) or `incomplete` for anything else, such as Ctrl+C. Only `ok`, `warnings` and `failed` results can be published.
- `--origin` is `setup-default` (the config the release's setup writes) or `custom-N`. The config's `args` and `env` are stored with paths replaced by roles (`<pack>`, `<native>`, ...) and hashed into `config_id`.
- Nobody picks sizes. `standard-v1` always measures `probe`, `medium`, `long` and `xlong`; `standard-v2` runs one of the suites `quick`, `standard` or `full`. Results are only comparable when everybody measured the same things, so the validator, CI, the upload page and the Worker reject a result whose sizes are not exactly those of its profile. A closed list of fifteen results measured before this rule (`validate.LEGACY`) keeps its place and is marked legacy; it does not grow.
- Protocol `standard-v1`: prompts in `runtime_bench/prompts` (hashes in `SHA256SUMS`), temperature 0, seed 42, 256-token cap, 1 warm-up and 3 measured runs, a constant first line per (size, run). The probes use a fixed system prompt and 30 one-token calls, the first 2 skipped.
- Protocol `standard-v2` (`--protocol standard-v2`): the same texts, streamed, plus the time to the first token, a short chat, a five-turn agent session with the prompt cache, and several clients at once, in the suites `quick`, `standard` and `full`. The two protocols are described in [docs/PROTOCOL.md](docs/PROTOCOL.md); v1 stays the default.
- `gprobe` (part of the `full` suite of `standard-v2`): 30 calls at each of about 150, 300 and 450 tokens shaped like an agent's classifier request. It measures the prompt path below the 1024-token streamed walk of some engines, which the line probes barely touch. Results go to `sizes.gprobe150/300/450`.
- The top level keeps flat `label`, `build_info`, `model_path` (file name only) and `n_ctx`, and `sizes{}` keeps the `prompt_tps`, `decode_tps` and `prompt_ms` medians that existing dashboards read.

## Develop

```
python3 -m unittest discover -s tests
python3 tools/build_site.py          # rebuild docs/data.json from results/ (CI does this after each merge)
```

The page in `docs/` is static: plain HTML, CSS and JavaScript reading `docs/data.json`, served by GitHub Pages from `main` and `/docs`.

The prompts are excerpts of the Strata source (https://github.com/Niko1221/Strata, MIT); see `runtime_bench/prompts/README.md` for how each one was cut.
