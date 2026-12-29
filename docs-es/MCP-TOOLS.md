[← Volver al README](../README.es.md)

# 🧠 Tools del MCP

El servidor expone nueve herramientas técnicas neutrales: `search_novus_knowledge`, `novus_latency_summary`, `novus_rag_contract`, `list_indexed_projects`, `get_cached_context`, `analyze_implementation_task`, `verify_task`, `review_change` y `analyze_feature`. Sus modos de respuesta, catálogo de intents y contrato técnico siguen abajo.

Cada herramienta declara las cuatro pistas del MCP (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) según su handler. Una consulta que escribe telemetría o caché local **no** es de solo lectura. Usa `literal=True` para ficheros o símbolos conocidos (texto indexado, sin modelo), búsqueda resumida para síntesis y `analyze_feature` en `map` (filas literales, sin modelo), `fast` con `sections=[...]`, o `full` (narrativa cross-file). Mide el coste con `novus_latency_summary`.

## `search_novus_knowledge(query, type_filter="auto", projects=None, candidates=None, depth="normal", literal=None, max_bytes=None, offset=0, limit=None, full=False)`

Busca evidencia indexada y devuelve bloques con `path:line`, frescura del índice, estado de caché y declaraciones explícitas de GAP. **Las preguntas normales son válidas**: no hace falta keyword de intent ni `type_filter`; la búsqueda libre detecta el tipo y decide la sección, mientras que una keyword o `type_filter` acota el foco sin garantizar una sección aislada. Los endpoints nombrados (`cron/parlay/tick`) y los hooks de ciclo de vida (`onModuleDestroy`) se resuelven al código literal del handler; las preguntas `flow` llevan también cuerpos literales (hasta tres chunks). Las peticiones explícitas de definición (`definition of X`, `definición de X`) resuelven la declaración exacta con `path:line` y sin modelo; `type`/`class` sueltos en prosa siguen la búsqueda normal. Las peticiones de fichero entero devuelven sus bloques hasta un presupuesto. En un proyecto no indexado la respuesta lista los candidatos indexados y pide un `projects=[...]` explícito; `[CUERPO NO INDEXADO]` incluye la query exacta de seguimiento. No hay plazo por defecto; activa `NOVUS_RAG_QUERY_TIMEOUT` o `[mcp] query_timeout` si lo necesitas (véase [docs-es/internals/TIMEOUTS.md](internals/TIMEOUTS.md)).

| Parámetro | Valores | Descripción |
|---|---|---|
| `query` | string | Texto normal; agrega nombres exactos de clase o método cuando los tengas. |
| `type_filter` | `auto` · `all` · `architecture` · `summary` · `code` · `contract` · `dependencies` · `health` · `db_impact` · `conventions` · `business_rule` · `flow` · `error_path` · `cross_call` · `urls` · `tables` · `gaps` | Fuerza el tipo de chunk; `auto` lo detecta por keywords. `urls`/`tables`/`gaps` filtran por intención sobre todos los tipos. |
| `projects` | `None` · `[]` · `["proj"]` · `["A","B"]` | Omitido o vacío usa el proyecto actual; un nombre lo consulta; dos o más devuelven un mapa multiproyecto. |
| `candidates` | int · `None` | Pool de recuperación antes del triage (por defecto 25 por canal). |
| `depth` | `"normal"` · `"deep"` | `deep` duplica el pool de recuperación. |
| `literal` | `None` · `True` · `False` | `True` devuelve texto indexado sin llamada al LLM; sustituye la selección automática. |
| `max_bytes` | int · `None` | Presupuesto de bytes por respuesta literal. |
| `offset` · `limit` | ints | Offset de bloques base 0 y límite de bloques para la continuación literal. |
| `full` | bool | `True` devuelve todos los bloques literales sin topes de entrega. |

```python
search_novus_knowledge(
    "how are orders cached",
    projects=["orders-api"], depth="deep", literal=True, limit=5)
```

### Modos de respuesta

| Modo | Cuándo | Contenido |
|---|---|---|
| **SINGLE (keyword de intent)** | un proyecto con keyword de intent | Sección enfocada; la ruta resumida puede añadir evidencia complementaria y no aísla una sección |
| **SINGLE (pregunta normal)** | un proyecto, sin keyword ni `type_filter` | Búsqueda libre; el tipo detectado decide la sección; rutas o hooks nombrados se resuelven a código literal del handler |
| **MULTI (MAPA)** | `projects=["A","B",...]` | Un bloque por proyecto: comunidades, URLs, matriz, **🗄️ TABLAS DB** y **🌉 LLAMADAS ENTRE PROYECTOS**; sin snippets ni huecos salvo que se pidan |

En modo multiproyecto, un intent compacto (`snippets`/`deps`/`urls`/`tables`/`gaps`) devuelve solo esa sección por bloque con `mode=intent=<X>` en la cabecera.

### 🎯 Catálogo de intents — una consulta, una intención

| Intent | Keywords | Devuelve |
|---|---|---|
| `architecture` | `architecture`, `flow`, `communities`, `modules`, `how works`, `map` | Comunidades y matriz técnica |
| `snippets` | `snippet`, `snippets`, `code of`, `body of`, `show me`, `implementation of`, `source of` | Código real |
| `urls` | `paths`, `files`, `urls`, `where is`, `location`, `routes` | Rutas y ficheros |
| `tables` | `table`, `tables`, `db`, `database`, `mongo`, `schema`, `collection`, `persistence` | Tablas DB (prohibido inventar) |
| `deps` | `deps`, `dependencies`, `injection`, `depends on`, `constructor of`, `who injects` | `X depends on [Y, Z]` |
| `conventions` | `conventions`, `naming`, `stack`, `language`, `decorators` | Convenciones del proyecto |
| `gaps` | `gaps`, `missing`, `incomplete`, `what's missing` | Huecos con sugerencias |
| `business` | `business rule`, `regla de negocio`, `requirement`, `prd`, `formula`, `business logic`, o una pregunta sobre las reglas ("cuáles son las reglas para…") | Sección exacta de reglas de negocio (camino rápido, sin summarizer) |

`literal=True` devuelve texto indexado sin modelo: un fichero conocido entrega sus bloques hasta un presupuesto, y una consulta de símbolo entrega el cuerpo declarante más como mucho un bloque extra de contexto; si se recorta incluye el comando exacto de continuación. Una consulta literal sin ruta ni símbolo identificable lo dice.

## `novus_latency_summary(name=None, project=None, as_text=False)`

Devuelve mediciones locales de llamadas completadas: milisegundos de caché, recuperación, triage y proveedor, bytes de respuesta y totales, filtradas por `name` o `project`. `as_text=True` devuelve texto plano; si no, datos estructurados.

```python
novus_latency_summary(project="orders-api", as_text=True)
```

Solo números, nunca prompts, rutas ni contenido de ficheros. Un resultado vacío significa que no hay medición, **no** que el coste sea cero. Úsalo antes de afirmar un ahorro y compara la misma tarea y modelo con y sin índice.

## `novus_rag_contract(section=None)`

Devuelve el manual versionado de `novus-rag` como referencia operativa: sin argumentos el overview, un nombre de sección esa sección, `section="all"` el manual completo y un nombre desconocido la lista de secciones disponibles.

```python
novus_rag_contract(section="review")
```

El manual está en inglés en toda configuración y lleva la versión de la skill (`NOVUS RAG <version>`). Es el respaldo para clientes sin skills; la skill `novus-rag` sigue siendo principal.

## `list_indexed_projects()`

Lista los proyectos indexados con sus ramas indexadas y su frescura; no tiene parámetros. Los nombres exactos van a `projects=[...]` en las tools de búsqueda. Desde dentro de un repositorio indexado aplica su rama actual; si no, y para proyectos foráneos, aplica la última rama indexada.

```python
list_indexed_projects()
```

Registra un contador de uso local en `~/.novus-rag/telemetry.json` (desactívalo con `[telemetry] enabled = false`); nada sale de la máquina. Sin índice devuelve un mensaje de error.

## `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)`

Lee una entrada de contexto local ya almacenada por su `context_id` (`ctx_...`, de las tools de análisis). Un hit devuelve JSON con `status`, `context_id`, `sections`, `symbols`, `content`, `citations`, `tokens`, `truncated`, `omitted` y `freshness` (más `recovery` cuando se recorta). `sections`/`symbols` filtran entradas guardadas; `max_tokens` acota toda la respuesta JSON, incluidos todos los sobres `CACHE_MISS`.

```python
get_cached_context("ctx_...", sections=["plan"], max_tokens=1500)
```

Una entrada, filtro o presupuesto ausente devuelve un `CACHE_MISS` estructurado con `status`, `reason`, `context_id`, `missing` y `foundation`; sus motivos estables son `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` y `BUDGET_TOO_SMALL`. Un `CACHE_MISS` nunca genera texto, llama a modelos ni embeddings, indexa ni ejecuta herramientas externas. La caché solo guarda contenido del índice ya producido y una respuesta cacheada no es evidencia nueva. Un presupuesto por debajo del mínimo lanza `ValueError`.

## `analyze_implementation_task(task, projects=None, full=False)`

Recibe el texto del ticket tal cual y devuelve evidencia de implementación indexada: dónde vive cada concepto, proyectos a tocar, esquema actual, código vs configuración vs infraestructura, puntos de entrada y evidencia de TTL, mapa de propagación (llamadores, rutas, llamadores entre proyectos o vía gateway, tablas y escritores/lectores, eventos, observers, tests), reglas por mayoría, patrón de nombres, cuerpos literales y un plan de 9 puntos. Los símbolos a editar deben ser declaraciones reales; llamadas, palabras clave y prosa se conservan como ocurrencias de contexto. La evidencia de preflight de planes o candidatos existentes es informativa y nunca bloquea la guía. Las peticiones estratégicas amplias o documentales declaradas explícitamente devuelven `🗺️ Contexto para el plan` sin símbolo de edición.

```python
analyze_implementation_task(
    "Apply a 25% discount to frequent customers' orders for 24 hours",
    projects=["orders-api", "orders-cache-api", "admin-cms-api"], full=False)
```

`full=False` (por defecto) devuelve el paquete compacto y acotado; `full=True` devuelve la guía completa y el contexto de feature sin los topes de la entrega compacta, aunque el tope externo sigue aplicando; ambos usan claves de caché separadas. Una llamada repetida con la misma tarea, proyectos, índice y modo devuelve la guía en caché (`⚡ Guía desde caché … 0 llamadas al LLM`); el reindexado cambia la clave y las guías de más de una semana se borran. Las guías avisan cuando el índice va por detrás de la rama.

### Modo comparación

Si la tarea nombra dos proyectos indexados y pide comparar, la respuesta compara por proyecto: candidatos, endpoints, tablas y cuerpos literales de cada lado, y conceptos **sin rastro** en uno; no incluye plan de implementación.

## `analyze_feature(feature_name, projects=None, mode="map", sections=None)`

Tool por defecto para una tarea de feature: devuelve las secciones necesarias antes de implementar. `projects` omitido usa el directorio actual; un nombre selecciona ese proyecto; dos nombres (máximo) construyen desde el primero y añaden una sección compacta `CROSS-PROJECT CALLS`. `sections` acepta `business`, `conventions`, `architecture`, `deps`, `snippets`, `tables` y `urls`; `fast` resume solo esas, y sin lista manda `NOVUS_ANALYZE_SUBQUERIES`.

| Modo | Uso de modelo | Qué da |
|---|---|---|
| `map` — **default** | ninguno: cero llamadas a `llm.complete` | El mismo mapa que `full` sin modelos: todas las secciones como filas crudas del índice con `path:line`; solo evidencia, sin relaciones cross-file inventadas |
| `full` | resúmenes por modelo | El informe escrito por el modelo con narrativa cross-file |
| `fast` | resúmenes por modelo solo para `sections` | Solo las secciones pedidas, resumidas |

```python
analyze_feature("inventory", projects=["orders-api"], mode="map", sections=["urls", "tables"])
```

Las siete secciones, en orden, son 🧠 `BUSINESS RULES`, 📐 `CONVENTIONS`, 🕸️ `ARCHITECTURE`, 🔗 `DEPENDENCIES`, 📦 `SNIPPETS`, 🗄️ `DB TABLES AND SCHEMA` y 🔍 `FILES AND ROUTES`; las secciones `NO_DATA` se omiten, los cuerpos literales viajan aparte en `LITERAL BODIES` y el modelo nunca escribe cuerpos. Los nombres de modo no son intercambiables: `map` no es el flag `map_only` de la búsqueda multiproyecto. En `full`/`fast`, una keyword sin coincidencia informa de los vecinos más cercanos, no prueba un GAP; confirma con `literal=True` sobre una ruta real. `map` devuelve filas literales y un aviso explícito cuando no se recuperaron filas.

## `review_change(paths, project=None, root=None, probe=None)`

Revisión independiente y opcional tras una edición. Corre las mismas comprobaciones estáticas que el review de la CLI sobre las rutas editadas: compilador/linter (`tsc`, `eslint`, `phpstan`, `ruff` o `mypy`), patrón de nombres y `[[review.rules]]`, reglas por mayoría, llamadores y tests sin actualizar, higiene, seguridad, operaciones y consistencia documental. Los llamadores de un método se buscan dentro del proyecto revisado; si el cambio quita o renombra una ruta HTTP que otro repositorio indexado llama, o un campo que sigue usando un repositorio que llama a esta API, también avisa. Para ver el impacto entre repositorios antes de editar usa `analyze_implementation_task` con `projects`. Véase [REVIEW.md](REVIEW.md) para la lista completa de comprobaciones y las reglas propias.

```python
review_change(["src/orders/service.ts"], project="orders-api", probe="discount-24h")
```

Las rutas se resuelven contra la `root` validada y no pueden escapar de ella por symlinks; `project` desambigua. Si se pasa `probe`, o si existe una sonda guardada `__voluntary__`, esa sonda de `verify_task` corre en la revisión y añade `## Sonda de la tarea` con `✅ SONDA OK` o `❌ SONDA FALLIDA`; un fallo cuenta como fallo. Los encabezados de la sonda dependen del idioma de salida configurado (`[output] language` o `NOVUS_OUTPUT_LANGUAGE`): en inglés se muestran como `## Task probe` con `✅ PROBE OK` o `❌ PROBE FAILED`. La respuesta informa `REVIEW_INCOMPLETE` cuando se omitieron, saltaron o fallaron comprobaciones; `VERIFY_OK` es por fichero, nunca aprobación global. Un contador local de fallos consecutivos (TTL 24 h, por proyecto y sonda, o por ficheros si no hay sonda) es informativo, no tiene tope y nunca bloquea reintentos. Los hallazgos vuelven a la sesión que llama; no guarda planes ni registros externos.

## `verify_task(probe=None, checks=None, project=None, root=None)`

Define y ejecuta una sonda ejecutable opcional sin plan. `probe` es un identificador local opcional; omitido o vacío usa el reservado `__voluntary__`. Con `checks=[{kind, run, expect}]` (o un dict) guarda la línea base y avisa de que la primera ejecución debe fallar; al volver a llamar sin `checks` ejecuta la sonda guardada. Tipos: `command` (salida 0 más marcador), `index` (respuesta de una query al RAG), `answer` (respuesta de `analyze_feature` sin código del modelo ni error crítico, de como máximo 40.000 bytes y que contiene `expect`) y `approval` (solo una persona).

```python
verify_task("discount-24h", checks=[{"kind": "command", "run": "pytest -q test/test_discount.py", "expect": "passed"}])
```

Devuelve PASS, FAIL, SKIP o un error exacto; `SKIP` no es `PASS` y un fallo nunca impide volver a ejecutar la sonda. Todo PASS salvo una aprobación humana genuina de una sonda exclusivamente `approval` lleva un aviso, porque un FAIL registrado solo dice que una ejecución falló. Una sonda de frontend verifica comportamiento, nunca píxeles; se rechazan las comparaciones de snapshot o píxel y las sondas solo de build/lint. La `root` se valida antes de ejecutar: debe existir, ser un directorio, quedar dentro del espacio permitido y no escapar por un symlink; los checks `command` corren ahí, y un workdir guardado fuera se rechaza. Solo las sondas `index`/`answer` quedan obsoletas al reindexar.

## Contrato técnico: evidencia, frescura, caché y GAP

La evidencia se cita como `path:line` más el fragmento verificable que el índice devolvió; las conclusiones derivadas son inferencias, no citas. Cada respuesta informa su frescura del índice y su estado de caché, para que quien llama distinga evidencia fresca de respuesta cacheada.

La frescura es una insignia o sello de snapshot, no verdad absoluta sobre el árbol; si una insignia o aviso dice que la rama se movió, no lances un reindexado desde una tarea: avisa a la persona usuaria. Las respuestas literales verifican el sello de commit contra el HEAD de la rama sin leer ficheros ni llamar al modelo: si coincide emiten `✅ FRESCURA VERIFICADA`; si no, manda `[mcp] stale_policy` (`warn` responde con aviso, `refuse` rechaza la evidencia); los proyectos sin HEAD comparable conservan una nota neutra de no verificable. El estado de caché distingue un hit, un `CACHE_MISS` con su motivo y una caché no usada, siempre con `context_id`.

Lo que el índice no sostiene es un GAP con la consulta pendiente exacta, el alcance probado y la limitación; nunca repitas la consulta en bucle ni inventes rutas, tablas, dependencias o símbolos. El cliente controla su propio flujo y sus reintentos: con evidencia suficiente no ocurre recuperación adicional, la lectura de caché ocurre solo cuando falta evidencia y `verify_task` es voluntaria. Las respuestas acotadas recortan en límites seguros (nunca dentro de un cerco literal), anuncian `⚠️ Respuesta acotada` con el tamaño entregado frente al original y añaden un manifiesto de consultas exactas; lo que falta sigue en el índice.
