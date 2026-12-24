## ES

Una consulta expresa una intención. Conserva la grafía real de los nombres exactos de clase, método o símbolo tal como aparecen en el código o el índice; no impongas PascalCase ni otra conversión —por ejemplo, un `type_filter` válido como `business_rule` se pasa tal cual, en snake_case—. La keyword de intención es opcional: sin ella, la consulta se resuelve como búsqueda libre; con `type_filter` explícito, ese filtro fija la intención.

Intenciones habituales (keyword en inglés):

- `architecture`, `flow`, `map`: cómo se conecta una parte con otra.
- `snippet`, `code of`, `body of`, `show me`: el código de un símbolo concreto.
- `paths`, `files`, `where is`, `routes`: dónde vive algo.
- `table`, `database`, `schema`, `collection`: persistencia.
- `deps`, `dependencies`, `constructor of`, `who injects`: dependencias e inyección.
- `conventions`, `naming`, `stack`: patrones del proyecto.
- `gaps`, `missing`, `incomplete`: huecos del índice.
- `business rule`, `regla de negocio`, `policy`: reglas de negocio.

Pasa los parámetros de forma explícita cuando importen: `projects` con los nombres exactos indexados, `type_filter`, `limit`/`offset`, `max_bytes`, `candidates`, `depth` y `full`.

Ejemplos:

- `search_novus_knowledge("code of ProcessPayment", projects=["payments-api"])`
- `search_novus_knowledge("architecture of the billing flow", type_filter="architecture", projects=["payments-api"])`
- `search_novus_knowledge("tables written by ProcessPayment", projects=["payments-api"], limit=20)`

## EN

One query expresses one intent. Preserve the real spelling of exact class, method or symbol names as they appear in the code or the index; do not impose PascalCase or any other conversion —for example, a valid `type_filter` such as `business_rule` is passed as-is, in snake_case—. The intent keyword is optional: without it, the query resolves as a free search; with an explicit `type_filter`, that filter sets the intent.

Usual intents (keyword in English):

- `architecture`, `flow`, `map`: how one part connects to another.
- `snippet`, `code of`, `body of`, `show me`: the code of a specific symbol.
- `paths`, `files`, `where is`, `routes`: where something lives.
- `table`, `database`, `schema`, `collection`: persistence.
- `deps`, `dependencies`, `constructor of`, `who injects`: dependencies and injection.
- `conventions`, `naming`, `stack`: project patterns.
- `gaps`, `missing`, `incomplete`: index gaps.
- `business rule`, `regla de negocio`, `policy`: business rules.

Pass parameters explicitly when they matter: `projects` with the exact indexed names, `type_filter`, `limit`/`offset`, `max_bytes`, `candidates`, `depth` and `full`.

Examples:

- `search_novus_knowledge("code of ProcessPayment", projects=["payments-api"])`
- `search_novus_knowledge("architecture of the billing flow", type_filter="architecture", projects=["payments-api"])`
- `search_novus_knowledge("tables written by ProcessPayment", projects=["payments-api"], limit=20)`
