## ES

Usa `literal=True` cuando ya conoces la ruta o el símbolo y quieres el texto indexado sin pasar por el resumidor. Es el modo adecuado para pedir el cuerpo verificado de algo ya localizado, no para descubrir dónde vive.

- Con símbolo: `search_novus_knowledge("show me the snippet of process.py.ProcessPayment in src/payments/process.py", literal=True)` devuelve solo el cuerpo que declara ese símbolo.
- Sin símbolo, con ruta: devuelve los cuerpos indexados de esa ruta.
- Si no conoces ruta ni símbolo, la primera consulta va sin `literal` y busca la ubicación; el cuerpo concreto se pide después con `literal=True`.

No pidas resumen cuando necesites un fragmento comprobable: el modo literal entrega el texto indexado tal cual. No uses `literal=True` para explorar un área desconocida, porque necesita una ruta o un símbolo de partida.

## EN

Use `literal=True` when you already know the path or symbol and want the indexed text directly, without the summarizer. It is the right mode for requesting the verified body of something already located, not for discovering where it lives.

- With a symbol: `search_novus_knowledge("show me the snippet of process.py.ProcessPayment in src/payments/process.py", literal=True)` returns only the body that declares that symbol.
- Without a symbol, with a path: it returns the indexed bodies of that path.
- If you know neither path nor symbol, the first query goes without `literal` and finds the location; the concrete body is requested afterwards with `literal=True`.

Do not ask for a summary when you need a checkable fragment: literal mode delivers the indexed text as-is. Do not use `literal=True` to explore an unknown area, because it needs a starting path or symbol.
