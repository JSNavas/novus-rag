[← Back to README](../README.md)

# 🧪 Evaluation: saved answers on the demo projects

A small, public, reproducible evaluation of **saved answers**: it checks that the file and line
citations an agent (or a person) wrote really exist in the two synthetic projects that
`novus_demo.py` generates. Standard library only: no model, no network, no index.

It exists so this kind of check no longer depends on the private benchmark. The dataset, the
evaluator and the tests all live in this repository, and the whole run happens offline.

## What it does not do

- It does not judge prose. There is no LLM anywhere in the loop, so it never decides whether an
  answer reads well, whether the reasoning is right, or whether a task was solved.
- It claims no completed task and compares no agent or model. A comparison exists only when you
  run it yourself with the protocol below, and nothing is recorded here until it is.
- It does not query the RAG: the ground truth is the generated filesystem, read directly and
  hashed with SHA256.
- Indexing cost is measured separately, by the scale benchmark in [BENCHMARK.md](BENCHMARK.md);
  it is never mixed into these scores.

## Public A/B harness

The model-based harnesses in `evaluation/novus-ab/` (`run_ab.py`,
`run_ab_multiproject.py`, `run_agent_rag_vs_rg.py`) read the model from
`NOVUS_AB_MODEL` (default `hy4-flash`), the keys file from `NOVUS_AB_KEYS_FILE`
and the CLI from `NOVUS_AB_CLI`. They pin one OpenCode account with `--account N`
and write only inside an isolated workdir.

## Dataset

`evaluation/demo-impact.json` holds three questions about impact and contracts, each with
the paths a good answer must mention and the source anchors (file, line, exact text) that pin the
claim: `q1-order-paid-impact` (what paying an order triggers), `q2-order-cancel-contract` (the
cancel route and its refusal check) and `q3-web-orders-contract` (how the panel reaches the API).

All 133 generated files are pinned by SHA256 in `source_files`; the evaluator reads only
pinned files. The six files containing the expected anchors were reviewed against the questions.
The `review` field records that two fresh generator runs produced byte-identical manifests.
Generator changes require source review before pins and anchors are updated.

When you ask a model for answers, send only `cases[].question`. The `expected_paths` and
`expected_references` fields are gold and never leave the evaluator.

References may be qualified (`bench-api/src/modules/orders/orders.service.ts:49`) or
unqualified (`src/modules/orders/orders.service.ts:49`) when exactly one project holds that
path. A path both projects hold is refused as ambiguous instead of guessed, and absolute paths,
`..` traversal and symlinks that leave the root are rejected without being read.

## Commands

Python 3.13+ and the standard library run the evaluator; the sample generator also needs Git.
The dataset defaults to
`evaluation/demo-impact.json`; `--dataset` overrides it.

```bash
# 1. generate the two demo projects into a fresh directory
python3 novus_demo.py /tmp/novus-demo
```

```bash
# 2. evaluate a saved answers file (format below)
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo \
  --answers answers.json \
  --output report.json
```

```bash
# 3. the tests of this module only (offline)
python3 -m pytest -q test/test_demo_evaluation.py
```

```bash
# 4. optional strict hygiene: fail on empty submissions and duplicate citations
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo \
  --answers answers.json \
  --output report.json \
  --strict
```

Exit code `0` means no errors — a missing case is penalized in the metrics, not reported as an
error. Exit code `1` means the `errors` list of the report says what is wrong: unknown or
duplicated id, unsafe or ambiguous citation, dataset hash mismatch; with `--strict` it also means
an empty submission or a repeated citation. Exit code `2` means the output file could not be
written. A scored report containing citation errors has status `scored_with_errors`; a strict run
that only fails its own checks has status `strict_failed`. Exit code `0` validates the evaluation
process, not the quality of an answer.

## Answers file

One JSON object: `schema` plus one entry per answered case, with the citations as strings of
`path` or `path:line`. Ids must exist in the dataset: an unknown or duplicated id is an error,
a case left out of the file is a penalty.

```json
{
  "schema": "novus-demo-answers/v1",
  "answers": [
    {
      "id": "q1-order-paid-impact",
      "references": [
        "bench-api/src/modules/orders/orders.service.ts:49",
        "src/modules/invoices/invoices.service.ts:43"
      ]
    }
  ]
}
```

## Metrics

The three families stay separate on purpose, and every ratio is `matched / total` rounded to
four decimals (an empty total scores `0`, never a free pass).

- **Expected path coverage** — how many of the files a good answer must mention were cited.
- **Existing references** — citations with a supplied line that falls inside a pinned file. Bare paths
  contribute to file coverage only. An
  existing location does **not** prove that the claim written around it is correct; it only
  proves that the citation resolves.
- **Anchor coverage** — citations whose line carries the exact pinned source text. That is still
  not a judgement of the prose: it proves where the pinned sentence sits, not that the answer
  is right.

Missing cases lower expected-path and anchor coverage. The existing-reference ratio is
conditional on submitted citations, so it cannot establish overall answer quality. Unsafe or
ambiguous citations produce neutral errors; unverified names are not echoed.

These counters are additive and never change the three coverage figures above:

- **Empty submissions** — `cases_empty` counts cases present in the answers file with zero
  citations. For backward compatibility they still count in `cases_answered`;
  `cases_answered_with_references` is answered minus empty. Expected-path and anchor coverage
  already penalize them because nothing can match.
- **Duplicate citations** — `references_duplicate` counts citations that repeat an earlier
  resolved `path:line` inside the same case (resolution happens first, so `src/x.ts:1` and
  `bench-api/src/x.ts:1` are the same citation). `references_unique` is the number of distinct
  resolved citations, `references_existing_unique` those whose line exists, and
  `references_existing_unique_ratio` is the repeat-proof version of the existing-reference ratio.
  The legacy `references_existing` and `references_existing_ratio` still count every submission,
  so repetition can inflate them; use the unique metrics when hygiene matters.
- **Unlisted citations** — `references_unlisted` counts distinct resolved citations whose path is
  not in that case's `expected_paths`, and `cases_with_unlisted` counts cases with at least one.
  They are **not errors and not proof of irrelevance**: the expected set is curated, not complete
  ground truth. The evaluator cannot call an extra valid file wrong or compute exact precision;
  it can only show how much of the submitted set falls outside the reviewed list.

`--strict` is opt-in and fails only on empty submissions and duplicate citations. It never fails
on unlisted citations: without complete ground truth that verdict would be dishonest.

## Output

The report contains dataset identity/hash, metrics, validated relative references and neutral
errors. It excludes answer prose, local absolute paths and unknown input names. Raw answer files
need their own privacy review before publication; custom datasets must also be reviewed.

```json
{
  "schema": "novus-demo-evaluation/v1",
  "status": "ok",
  "metrics": {
    "cases_answered": 3,
    "cases_missing": 0,
    "cases_empty": 0,
    "cases_answered_with_references": 3,
    "expected_path_coverage": 1.0,
    "references_existing": 7,
    "references_unique": 7,
    "references_duplicate": 0,
    "references_existing_unique": 7,
    "references_existing_unique_ratio": 1.0,
    "references_unlisted": 0,
    "anchor_coverage": 1.0
  },
  "errors": []
}
```

## Recorded smoke run

One development run is preserved with [raw answers and reports](../evaluation/results/2026-12-05/).
It found all 7 expected file mentions, 11 of 12 submitted references resolved to a supplied line,
and 5 of 7 expected anchors matched. The invoice listener had no line citation; the web request
cited its function header rather than its return statement. Bare path mentions count only toward
file coverage. This is one run, with no agent comparison or task-completion claim.

## Comparing conditions

To compare with and without a feature, follow this protocol. The smoke run above is a single
development run; use the protocol below to measure any difference in your own project.

- Same agent, same model, same prompt, same generated projects: only the feature under test
  changes between the two conditions.
- At least three runs per condition. Publish every run and its spread, never only the best one.
- Produce the answers without the gold — only the questions go to the model — then evaluate both
  conditions with this same evaluator and this same dataset.
- Keep indexing cost and wall time out of these scores: measure them separately, the way
  [BENCHMARK.md](BENCHMARK.md) measures indexing.
- Store every raw `answers.json` and `report.json`; review raw answers for private information
  before publishing them.

## Regenerating the dataset pins

When `novus_demo.py` changes, the evaluator stops instead of scoring against stale files: it
reports `hash_mismatch` for every changed source file, with the expected and the actual digest,
and `anchor_mismatch` for a line that moved.

```bash
python3 - <<'PY'
import hashlib, pathlib
root = pathlib.Path("/tmp/novus-demo")
for name in ("bench-api/src/modules/orders/orders.service.ts",):
    print(hashlib.sha256((root / name).read_bytes()).hexdigest(), name)
PY
```

Read the generator diff by hand first: a moved anchor means the question must be checked again
against the new code. Only then paste the new digests into `source_files`, fix any moved line or
anchor, and run `python3 -m pytest -q test/test_demo_evaluation.py`, which pins the same hashes
from a fresh generation.

## Limitations

- Citations only: the evaluator never reads the answer prose, so it can neither reward a good
  explanation nor catch a wrong one that happens to cite a real line.
- An existing file and line prove nothing about the claim; even an exact anchor proves only
  where the pinned text sits.
- The expected set is not exhaustive: a valid citation outside it is reported as unlisted, not
  as wrong, and this evaluation makes no precision or recall claim over every relevant file.
- Three questions over two synthetic projects are a smoke test for citation hygiene, not a
  benchmark score and not a ranking of agents.
- The dataset is tied to the output of `novus_demo.py`: any generator change requires the
  re-review described above.
- No task is claimed solved here, and no agent or model comparison is included: both exist only
  after somebody runs the protocol above and records the runs.

## Current public evidence (10 Dec 2026)

The independent A/B on three pinned public repositories reports 44/44 literal needles with Novus
Rag versus 39/44 for an agent using `rg`, and 82,183 total tokens versus 293,712. The needles
measure symbol presence, not reasoning; the 10 s vs 22 s figure is a warm-cache comparison.

A valid known-file case where `rg` wins on latency is recorded in the private harness and is not
published as public evidence. The public cross-repo question, the agent-with-tokens run of that
case, and an external 50–100 question set with audited ground truth remain pending. No universal
speedup is claimed.
