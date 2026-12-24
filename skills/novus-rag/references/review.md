## ES

`review_change` se puede usar de forma independiente, sin ticket y sin plan: pasa las rutas editadas dentro de la raíz validada del proyecto y, si el nombre del proyecto es ambiguo, el parámetro `project`.

- Sin ticket: `review_change(["src/payments/process.py"])`
- Con proyecto: `review_change(["src/payments/process.py"], project="payments-api")`
- Con ticket asociado a una sonda ya definida: `review_change(["src/payments/process.py"], ticket="fix payment retry")`

`verify_task` es voluntario y también se puede usar sin plan: define la sonda de un ticket con comprobaciones `kind` (`command`, `index`, `answer` o `approval`) y sus campos `run`/`expect` cuando apliquen, y ejecútala para conocer su estado.

- Definir la sonda: `verify_task("fix payment retry", checks=[{"kind": "command", "run": "pytest tests/test_payments.py -k retry", "expect": "passed"}], project="payments-api")`
- Segunda invocación, sin `checks`, tras definirla: `verify_task("fix payment retry", project="payments-api")`

Registrar o definir la sonda no certifica que se haya ejecutado: el estado solo consta por su ejecución o por lo que devuelva la segunda invocación, y un resultado `SKIP` no acredita un `PASS`.

Una comprobación de tipo `approval` no pasa por sí sola: espera la aprobación de una persona. Ninguna de las dos llamadas exige cargar un plan ni delegar trabajo para poder usarse; `review_change` se usa de forma independiente pasando rutas dentro de la raíz validada del proyecto —y `project` si el nombre es ambiguo—.

## EN

`review_change` can be used independently, with no ticket and no plan: pass the edited paths inside the project's validated root and, if the project name is ambiguous, the `project` parameter.

- No ticket: `review_change(["src/payments/process.py"])`
- With project: `review_change(["src/payments/process.py"], project="payments-api")`
- With a ticket tied to an already-defined probe: `review_change(["src/payments/process.py"], ticket="fix payment retry")`

`verify_task` is voluntary and can also be used with no plan: define a ticket's probe with `kind` checks (`command`, `index`, `answer` or `approval`) and their `run`/`expect` fields where they apply, and run it to learn its state.

- Define the probe: `verify_task("fix payment retry", checks=[{"kind": "command", "run": "pytest tests/test_payments.py -k retry", "expect": "passed"}], project="payments-api")`
- Second invocation, with no `checks`, after defining it: `verify_task("fix payment retry", project="payments-api")`

Registering or defining the probe does not certify that it has run: its state is only established by running it or by what the second invocation returns, and a `SKIP` result does not credit a `PASS`.

An `approval` check never passes on its own: it waits for a person's approval. Neither call requires loading a plan or delegating work in order to be used; `review_change` is used independently by passing paths inside the project's validated root —and `project` if the name is ambiguous—.
