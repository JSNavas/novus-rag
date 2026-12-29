[← Back to README](../README.md)

# 📊 Benchmark and reproducible measurement

This page summarizes what has been measured about Novus Rag, favourable or not, and explains how to measure a corpus of your own. The public A/B is exploratory: a small sample of 11 simple questions on three pinned repositories, not a general benchmark or an adoption claim.

## With and without Novus Rag, making real changes

Four change requests on a sample shop with two repositories, an API (NestJS) and its web client. The agent really edits the code, and a script checks every place that had to change, that nothing else changed and that the API still compiles. No arm was told that the change also affects the web client, and only one was told where it is. Three runs per task and arm, 60 in total, with the same client.

| | Small model with Novus Rag, named in the request | Small model with Novus Rag, one line in `AGENTS.md` | Small model without Novus Rag; a person wrote where the web client is | Small model without Novus Rag | Larger model without Novus Rag |
|---|:---:|:---:|:---:|:---:|:---:|
| Complete changes | **12 of 12** | **12 of 12** | 10 of 12 | 0 of 12 | 0 of 12 |
| Individual checks passed | **78 of 78** | **78 of 78** | 76 of 78 | 63 of 78 | 61 of 78 |
| Median time per task | 32 s | 33 s | 26.5 s | **21.5 s** | 95 s |
| Median new tokens per task | 40,409 | 39,453 | 22,283 | **19,403** | 34,529 |

The small model is DeepSeek V4.1 Flash and the larger one is DeepSeek V4 Pro. The tasks: rename a field of customers, including the database column; remove a field of reviews, also from the database; move the endpoint that returns one shipment; serve the order lines under another path.

What it shows and what it does not:

- **Small models gain the most.** With the project in front of it, the small model finished every change. The larger one, without it, never updated the web client.
- **If nobody tells the agent about the other repository, it does not find it; with Novus Rag, it does.** Without Novus Rag and without a hint, no run of either model updated the web client. With both repositories indexed, every run did, because Novus Rag reads the connection from the code.
- **Telling it by hand works when you already know.** With the line "The web client that uses this API is in ../bench-web" in `AGENTS.md`, and no Novus Rag, the small model completed 10 of 12 and spent about half the tokens; the two failures lacked the database migration. That arm was added later, with the same tasks and checks. For two repositories you know well, keeping that line up to date may be all you need. It only covers the connections someone knows and remembers to write; Novus Rag also gives the file and the function of each call.
- **One line in `AGENTS.md` is enough.** It gave the same result as naming Novus Rag in every request. Only connecting it is not: in an earlier measurement with eight tasks, the agent used it on its own in 2 of 24 runs and the result was an exact tie, 12 of 24 complete with and without it.
- **What it costs.** A complete change used about twice the agent's new tokens and about 10 seconds more than the same model without Novus Rag, which never finished one. Compared with that model once a person told it where the web client is, 1.8 times the tokens. These are the agent's tokens; the ones your configured model spends indexing and scoring are not included. For questions about the code it was the other way round: 3.6 times fewer tokens in the [public A/B](#public-ab-on-pinned-repositories) below, against searching by keyword and opening whole files.
- **It does not help everywhere.** In an earlier measurement, three tasks that stayed inside the API came out right in 9 of 9 runs with and without Novus Rag, which cost about twice the tokens. In another one, a separate AI model that did not know which arm each change came from scored "refund an order completely" 26 of 30 without Novus Rag and 23 of 30 with it.
- **Limits:** one client, two models of one family, one small sample project and three runs per task. The machine was doing other work, so take the times as a guide. It does not predict your project. The project is the one `novus-rag demo` creates, so you can repeat the tasks on it. The script that checks this table is not published; the one for the public repositories below is.

### The same on public repositories

The sample shop is ours, so we repeated the comparison on public projects: three APIs and three web clients that implement the [RealWorld](https://github.com/gothinkster/realworld) specification, by different authors. Six tasks per pair (rename or remove a field, move an endpoint), three runs per task, the same two models and the same rules: the request never mentions the web client. Version 252 was improved and measured with these projects.

| Complete changes, of 18 | Small model with Novus Rag | Small model without it; a person wrote where the web client is | Small model without it | Larger model without it |
|---|:---:|:---:|:---:|:---:|
| **NestJS + Vue** | **18** | 5 | 0 | 0 |
| **FastAPI + React** | **16** | 3 | 0 | 0 |
| **Laravel + Next.js** | **18** | 3 | 0 | 0 |
| **Total, of 54** | **52** | 11 | 0 | 0 |

| The three pairs together | Small model with Novus Rag | Small model; a person wrote where the web client is | Small model | Larger model |
|---|:---:|:---:|:---:|:---:|
| Individual checks passed, of 342 | **337** | 258 | 231 | 233 |
| Median time per task | 131 s | 34 s | **32 s** | 120 s |
| Median new tokens per task | 51,489 | 26,776 | **24,077** | 38,484 |

What it shows and what it does not:

- **Without Novus Rag, the web client was never touched.** In the 54 runs of each model on these pairs, nobody told them and neither found it. With one written line that says where it is, the small model edited it in 12 of 54.
- **What it costs.** About twice the tokens and a minute and a half more per change than the same model without Novus Rag, which never finished one.
- **Finding is not finishing.** Sometimes Novus Rag names the other repository and the agent leaves it "for later". Read the summary the agent gives you, and run `novus-rag review`.
- **Limits:** one client, two models of one family, small projects that share one specification, and three runs per task.

The script, the exact tasks, the fixed commits and the checks are in [evaluation/cross-repo](../evaluation/cross-repo/README.md).

## Public A/B on pinned repositories

The public A/B compares the same plain-language question with the same model, prompt and literal needles, changing only how context is obtained. The questions contain no file paths. The RAG arm makes one `search_novus_knowledge` call over an already-built isolated index; the no-RAG arm uses `rg` to search the keywords a developer would search and opens up to five best-matching files in full. The sample has 5 NestJS, 3 Flask and 3 Fastify questions with 4 literal needles each. The fixed commits and licenses are:

| Project | Repository | License | Commit |
|---|---|---|---|
| nestjs | `nestjs/nest` | MIT | `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3` |
| flask | `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` |
| fastify | `fastify/fastify` | MIT | `45a7975dd39237ec7c129564d6dc5248d3422f08` |

Across the sample the RAG arm matched 44/44 needles versus 39/44 for the `rg`-style agent. Context delivered was 3–40 kB with RAG versus 15–181 kB without it. The measured advantage is less reading (10–20× fewer context bytes on Fastify) and higher needle recall on the larger monorepo.

Provider-reported tokens on the replication run were 48,035 input and 34,148 output with RAG, versus 256,775 input and 36,937 output without RAG. Total tokens were 82,183 versus 293,712 (3.6×), with a 5.3× input reduction and similar output in both arms. No cost figures are claimed because the provider does not report prices. The full protocol, tables and limits live in [evaluation/novus-ab/RESULTS.md](../evaluation/novus-ab/RESULTS.md) and [evaluation/novus-ab/README.md](../evaluation/novus-ab/README.md).

## How to reproduce the A/B

Requirements are Novus RAG installed, OpenCode Go keys in `~/.novus-rag/.env`, and the public repositories cloned locally. The harness creates `db/` and `home/.novus-rag/` inside `$WORKDIR`; never point it at your production database. `NOVUS_AB_MODEL` defaults to `hy4-flash`. Account selection is whole-account: `--account N` pins one account and `--account auto` switches when one is exhausted.

```bash
git clone https://github.com/nestjs/nest.git "$SRC"
git -C "$SRC" checkout b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3

python evaluation/novus-ab/index_repo.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto

python evaluation/novus-ab/run_ab.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto \
  --cases evaluation/novus-ab/cases/nestjs-simple.json --phase one --baseline grep
```

The report is written to `results/one/report-one.json`.

## Offline citation evaluation on the demo projects

[docs/internals/EVALUATION.md](internals/EVALUATION.md) defines a public, offline evaluation of saved answers using `evaluation/evaluate_answers.py` with only the standard library: no model, no network and no index. It checks three questions over two synthetic projects generated by `novus_demo.py`, with all 133 generated files pinned by SHA256. Its three metric families stay separate: expected path coverage, existing references and anchor coverage. Empty submissions, duplicate citations and unlisted citations are additive counters, not changes to those coverage figures.

The recorded smoke run found all 7 expected file mentions, 11 of 12 submitted references resolved to a supplied line, and 5 of 7 expected anchors matched. It is one development run with no agent comparison and no task-completion claim.

```bash
python3 novus_demo.py /tmp/novus-demo
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo --answers answers.json --output report.json
```

Send only `cases[].question` when asking a model for answers; the `expected_paths` and `expected_references` fields are gold and stay in the evaluator. Reports exclude answer prose, local absolute paths and unknown input names. Raw answer files need their own privacy review before publication, and custom datasets must also be reviewed.

## How to compare conditions

- Use the same agent, model, prompt and generated projects; only the feature under test changes between the two conditions.
- Run at least three times per condition and publish every run with its spread, never only the best run.
- Produce answers without the gold, then evaluate both conditions with the same evaluator and dataset.
- Keep indexing cost and wall time out of the scores and measure them separately.
- Store every raw `answers.json` and `report.json`, and review raw answers for private information before publishing.
- Do not combine protocols or historical runs with different datasets, models or denominators.

## Reading the results honestly

Fewer context bytes do not automatically mean fewer input tokens or lower cost; use the provider-reported `prompt_tokens` and `completion_tokens` when they exist. An agent that calls Novus Rag and then repeats the search with `rg`/`fd` has paid twice and saved nothing.

## Measuring your own indexing cost

Indexing cost is measured separately and is never mixed into answer scores. Use a corpus you own and an isolated workdir, then record the corpus size, file count and languages, embedding model, LLM provider, hardware, concurrency, number of runs, wall time, peak RSS and storage size.

```bash
# On a corpus you own, with a fresh isolated workdir:
novus-rag sync
# Change roughly 1% of the files, then:
novus-rag update
```

A single run is indicative only; repeat it when you need variance. Do not compare measurements taken on different corpora, embedding models, providers, hardware or concurrency settings.

## Limitations

- Queries in the valid protocol are plain-language questions without file paths; wording changes affect retrieval, and the stable run is the one published.
- Needles are casefolded substrings: they verify that the answer names the right files and symbols, not that every sentence is correct or that a task was completed.
- Token accounting comes from noisier replication runs; one NestJS route case returned no context in the replication.
- Wall time includes provider latency and varied widely; treat sub-30% differences as noise and do not claim a universal speedup.
- The earlier explicit-path run, kept in `cases/` only as a historical record, the unfair alphabetical baseline and the 12,000-character truncation were discarded; do not mix them with these numbers.
- Ground truth was corrected before the reference run, and two NestJS needles were revised after inspecting the answers; the same saved answers were re-scored without new model calls.
- The offline citation evaluation does not judge prose, does not query the RAG, and makes no task-completion or agent-ranking claim. It is a smoke test: its expected set is not exhaustive, unlisted citations are not wrong, and an existing line or anchor proves location, not the correctness of a claim.
- Indexing measurements depend on corpus, hardware, embedding model, provider and concurrency; single runs are not a variance estimate.

## Useful links

- [Changes on public repositories: script and tasks](../evaluation/cross-repo/README.md)
- [Reproducible public A/B harness](../evaluation/novus-ab/README.md)
- [Public A/B results](../evaluation/novus-ab/RESULTS.md)
- [Offline evaluation guide](internals/EVALUATION.md)
- [Offline evaluator](../evaluation/evaluate_answers.py)
- [Demo evaluation dataset](../evaluation/demo-impact.json)
