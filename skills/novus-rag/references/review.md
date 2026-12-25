`review_change` can be used independently, with no ticket and no plan: pass the edited paths inside the project's validated root —`root` is optional and, when given, must be that validated root— and, if the project name is ambiguous, the `project` parameter.

- No ticket: `review_change(["src/payments/process.py"])`
- With project: `review_change(["src/payments/process.py"], project="payments-api")`
- With validated root: `review_change(["src/payments/process.py"], root="<validated project root>")`

`verify_task` is voluntary and can also be used with no plan: define a ticket's probe with `kind` checks (`command`, `index`, `answer` or `approval`) and their `run`/`expect` fields where they apply, and run it to learn its state.

- Define the probe: `verify_task("fix payment retry", checks=[{"kind": "command", "run": "pytest tests/test_payments.py -k retry", "expect": "passed"}], project="payments-api")`
- Second invocation, with no `checks`, after defining it: `verify_task("fix payment retry", project="payments-api")`

Registering or defining the probe does not certify that it has run: its state is only established by running it or by what the second invocation returns, and a `SKIP` result does not credit a `PASS`.

An `approval` check never passes on its own: it waits for a person's approval. Neither call requires loading a plan or delegating work in order to be used; `review_change` is used independently by passing paths inside the project's validated root —and `project` if the name is ambiguous—.
