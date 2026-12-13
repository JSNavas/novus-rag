# Reproducible evaluation fixtures

All datasets describe the **same generated filesystem**: `novus_demo.py` writes
`bench-api/` (NestJS) and `bench-web/` (Vue), and every file is pinned by SHA256.
`evaluate_answers.py` is offline (standard library only): no model, no network,
no index and no credentials. It scores saved citations, not prose.

| File | Cases | Role |
|---|---|---|
| `demo-impact.json` | 3 | Published suite. Ground truth for the saved run in `results/2026-12-05/`. Kept unchanged. |
| `demo-impact-extended.json` | 5 | Coverage extension. Identical pins plus two cases; does not replace or re-score the published suite. |
| `demo-impact-p11d.json` | 50 | Internal ES/EN retrieval evaluation with identical pins; not an independent or blind sample. |

The two added cases exercise behaviour the published suite did not cover:

* `q4-web-to-api-route-chain` (English): the web panel's `/orders` request is
  chained to the API controller prefix and list handler in the other project.
  A citation must land on the right file **and** line in both projects.
* `q5-es-invoice-number-rule` (Spanish question, English evidence): the question
  language changes, but the pinned business-rule text and the code that builds
  the invoice number are English. Scoring is language-neutral.

`test/test_demo_evaluation.py` also compares the saved smoke-run answers with a
two-line citation correction. The measured delta is citation-level only
(path coverage and reference count unchanged). That comparison is not a model
benchmark: it makes no claim of task completion, prose entailment, real model
gain or cost advantage.

Run:

```bash
python3 novus_demo.py bench-projects
python -m pytest -q test/test_demo_evaluation.py
```

The published `results/` files are a historical record of one run; adding cases
here does not rewrite their claims.
