# Novus RAG — reproducible public A/B

This directory contains a minimal, self-contained harness for checking a claim about
Novus RAG on **public repositories only**. No private project names, paths or
credentials are included.

## What it measures

For each case, the same plain-language question—with no file paths—is answered twice
with the same model and the same scoring, changing only how context is obtained:

- **with RAG** — one `search_novus_knowledge` call over an already-built isolated
  index of the public repo;
- **without RAG** — an `rg`-style agent: it searches the keywords a developer would
  search and opens up to 5 of the best-matching files in full (`--baseline grep`,
  the default).

The earlier explicit-path method (`--baseline exact`), which handed the no-RAG arm the
exact files named in the query, and the unfair alphabetical baseline (`--baseline
search`) are discarded and kept only as a historical record.

Scoring is literal and auditable: each case has 4 needles, checked by casefolded
substring in the answer. The report records wall time, retrieval time, context
bytes, the number of files read and the provider-reported `prompt_tokens` /
`completion_tokens` for each arm. Context bytes are **not** used as a token
estimate; the measured token totals are in [RESULTS.md](RESULTS.md). No prices
are claimed because the provider does not report them.

## Fixed datasets

| Name | Repository | License | Commit |
|---|---|---|---|
| `nestjs` | `nestjs/nest` | MIT | `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3` |
| `flask` | `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` |
| `fastify` | `fastify/fastify` | MIT | `45a7975dd39237ec7c129564d6dc5248d3422f08` |

The simple sets have 5 NestJS tasks, 3 Flask tasks and 3 Fastify tasks, each task
with 4 needles. Cases live in `cases/<name>-simple.json`.

## Run it

Requirements: Novus RAG installed, OpenCode Go keys in `~/.novus-rag/.env`, and the
public repos cloned locally. Set `NOVUS_AB_CLI` if `novus-rag` is not on `PATH`;
`NOVUS_AB_MODEL` defaults to `hy4-flash`. Keys are read from `~/.novus-rag/.env`; set
`NOVUS_AB_KEYS_FILE` when the process `HOME` is not the account home (a harness may run under a
different `HOME`).

**Account selection is whole-account.** There is no separate embedding key: the
same account does embeddings and the LLM. `--account N` pins one account for
everything; `--account auto` switches to the next account when one is exhausted
(embedding and LLM together). The default is account `1`, overridable with
`NOVUS_AB_ACCOUNT`. To see which accounts exist:

```sh
python evaluation/novus-ab/index_repo.py --list-accounts
```

```sh
# 1. Clone a public repo at the fixed commit
git clone https://github.com/nestjs/nest.git "$SRC"
git -C "$SRC" checkout b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3

# 2. Index it into an isolated DB (never the user's production DB).
#    Use --account auto to let it switch accounts when one runs out of quota.
python evaluation/novus-ab/index_repo.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto

# 3. Run the valid simple-question A/B (no paths in the question)
python evaluation/novus-ab/run_ab.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto \
  --cases evaluation/novus-ab/cases/nestjs-simple.json --phase one --baseline grep

# 4. Inspect results/one/report-one.json
```

`$WORKDIR` must be a directory the caller owns; the script creates `db/` and
`home/.novus-rag/` inside it. Results are written to `results/<name>/`.

## Results of the reference run

**Valid evidence:** [RESULTS.md](RESULTS.md) and `results-summary.json` report
the simple-question protocol — plain questions without paths, a real rg-style
baseline, and 20/20, 12/12 and 12/12 for NestJS, Flask and Fastify. The earlier
explicit-path run is void and kept only as a record of the flawed method.

## Limitations (do not overstate)

- Queries in the valid protocol are plain-language questions without file paths;
  wording changes affect retrieval, and the stable run is the one published.
- Needles are casefolded substrings, not semantic judgements: they check that the
  answer names the right files and symbols, not that every sentence is correct.
- Token accounting comes from noisier replication runs; one NestJS route case
  returned no context in the replication.
- Wall time includes provider latency and varied substantially between runs.
  Treat sub-30% differences as noise; no universal speedup is claimed.
- The first version of this harness used an unfair alphabetical baseline and a
  12,000-character truncation; those runs were discarded and the reference run
  was redone with full files. Do not mix them with these numbers.
- Ground truth was corrected before the reference run, and two NestJS needles
  were revised after inspecting the answers; the same saved answers were
  re-scored without new model calls. Ground truth in `cases/` is the audited
  version.

## Privacy

`bench/` and `scripts/` are private and are not part of this fixture. The scripts
read credentials from the user's own home at runtime; they never print or store
them. No result file contains a private project name or a local user path.
