`review_change` can be used independently, with no external record: pass the edited paths inside the project's validated root —`root` is optional and, when given, must be that validated root— and, if the project name is ambiguous, the `project` parameter. Its full static review always runs (compiler/linter, the project's naming pattern and `[[review.rules]]`, Engram conventions, security, callers/tests and documentation) with a validated root; escapes and symlinks are rejected.

- Basic review: `review_change(["src/payments/process.py"])`
- With project: `review_change(["src/payments/process.py"], project="payments-api")`
- With validated root: `review_change(["src/payments/process.py"], root="<validated project root>")`
- With a saved probe: `review_change(["src/payments/process.py"], probe="fix-payment")`

If `probe="id"` is passed, or a saved `__voluntary__` probe exists, the static review also runs that saved `verify_task` probe as part of the same call, records the result and appends `## Sonda de la tarea` with `✅ SONDA OK` or `❌ SONDA FALLIDA`; a failed probe counts as a failure.

`review_change` keeps a local informative consecutive-failure counter (TTL 24 h), keyed by project and probe, or by files when there is no probe. A clean pass resets it; the counter has no cap and never blocks retries or requires stopping. It stores no plans or external records and writes no memory; the returned findings go back to the calling session. The convention review runs independently of the other checks: if any convention could not be verified, the review reports `REVIEW_INCOMPLETE` instead of a pass, and a local `VERIFY_OK` does not replace the overall result.

`verify_task` is voluntary and can also be used with no plan: define a probe with `checks` (`command`, `index`, `answer` or `approval`) and their `run`/`expect` fields where they apply, and run it to learn its state. `probe` is an optional local identifier; without it, `verify_task` uses `__voluntary__`. With no `checks`, it runs the saved probe; it returns `PASS` / `FAIL` / `SKIP` or an exact error, and `SKIP` does not count as `PASS`.

- Define the probe: `verify_task(probe="fix-payment", checks=[{"kind": "command", "run": "pytest tests/test_payments.py -k retry", "expect": "passed"}], project="payments-api")`
- Second invocation, with no `checks`, after defining it: `verify_task(probe="fix-payment", project="payments-api")`

Defining the probe does not certify that it has run: its state is only established by running it or by the returned result, and a `SKIP` does not credit a `PASS`. A failed `verify_task` run never blocks retries; the informative consecutive-failure counter belongs only to `review_change`. Command safety and the validated root are preserved, and frontend probes verify behaviour, rejecting snapshot and build-only probes.

An `approval` check never passes on its own: it waits for a person's approval. Neither call requires loading a plan or delegating work in order to be used; `review_change` is used independently by passing paths inside the project's validated root —and `project` if the name is ambiguous—.
