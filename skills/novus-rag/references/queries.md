For an implementation or change task, `analyze_implementation_task` can provide starting evidence; for a known path or symbol, `search_novus_knowledge` with `literal=True` is direct; for a broad feature question, `analyze_feature` in `map` mode is an option (use `full` only for a cross-file narrative). One query expresses one intent. Preserve the real spelling of exact class, method or symbol names as they appear in the code or the index; do not impose PascalCase or any other conversion —for example, a valid `type_filter` such as `business_rule` is passed as-is, in snake_case—. The intent keyword is optional: without it, the query resolves as a free search; with an explicit `type_filter`, that filter sets the intent.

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
