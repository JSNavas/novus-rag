# Novus RAG — reproducible public A/B

This directory contains a minimal, self-contained harness for checking a claim about
Novus RAG on **public repositories only**. No private project names, paths or
credentials are included.

## What it measures

For each case, the same question is answered twice with the same model and the same
scoring, changing only the context:

- **with RAG** — the context returned by `search_novus_knowledge` from an isolated
  index of the public repo (literal mode, with the paths named in the case);
- **without RAG** — the full contents of those exact files, i.e. what a developer
  or an agent with `rg` would open. This is the honest `rg`/`fd` baseline.

Scoring is literal and auditable: each case has 4 needles, checked by casefolded
substring in the answer. The report records wall time, retrieval time, context
bytes and the number of files read. It does **not** claim token or cost savings.

## Fixed datasets

| Name | Repository | License | Commit |
|---|---|---|---|
| `nestjs` | `nestjs/nest` | MIT | `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3` |
| `flask` | `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` |
| `fastify` | `fastify/fastify` | MIT | `45a7975dd39237ec7c129564d6dc5248d3422f08` |

Each has 5 tasks × 4 needles. Cases live in `cases/<name>.json`.

## Run it

Requirements: Novus RAG installed, OpenCode Go keys in `~/.novus-rag/.env`, and the
public repos cloned locally. Set `NOVUS_AB_CLI` if `novus-rag` is not on `PATH`;
`NOVUS_AB_MODEL` defaults to `hy4-flash`.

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

# 3. Run the A/B with the SAME account mode; repeat with --phase two for a second sample
python evaluation/novus-ab/run_ab.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto \
  --cases evaluation/novus-ab/cases/nestjs.json --phase one --baseline exact

# 4. Inspect results/one/report-one.json
```

`$WORKDIR` must be a directory the caller owns; the script creates `db/` and
`home/.novus-rag/` inside it. Results are written to `results/<name>/`.

## Results of the reference run

**⚠️ INVALID — do not cite as evidence.** `results-summary.json` comes from a run
where the query contained the exact file paths and the no-RAG arm received the
full contents of those same files. Nothing was left to search, so it measured
reading, not retrieval, and systematically favoured the no-RAG arm. It is kept
only to document the flawed method. The valid benchmark asks plain questions
with no paths and gives the no-RAG arm a real rg-style search; it is being run
first on the already-indexed private datasets and only then on public repos.

## Limitations (do not overstate)

- The queries include exact paths. A case where the RAG must *find* the relevant
  files from a natural-language question is not covered here and remains open.
- Needles are substrings, not semantic judgements: they check that the answer
  names the right files and symbols, not that every sentence is correct.
- Wall time includes provider latency and varied substantially between runs.
  Treat sub-30% differences as noise.
- The first version of this harness used an unfair alphabetical baseline and a
  12,000-character truncation; those runs were discarded and the reference run
  was redone with full files. Do not mix them with these numbers.
- A wrong ground-truth needle (`RequestContext` for a Flask commit where
  `request_context()` returns `AppContext`) was corrected before the reference
  run. Ground truth in `cases/` is the audited version.

## Privacy

`bench/` and `scripts/` are private and are not part of this fixture. The scripts
read credentials from the user's own home at runtime; they never print or store
them. No result file contains a private project name or a local user path.
