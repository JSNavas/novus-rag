[← Volver al README](../README.es.md)

# 📜 Contrato del agente y uso del RAG

El contrato que gobierna a los agentes (canales MCP, bloques literales, marcas de garantía) y la guía práctica de uso: intents, scoring y pipeline de consulta.

## 📜 El contrato del agente (`novus_rules.py`)

Las reglas que gobiernan el uso del RAG **son la mitad del producto**: sin
ellas el agente recibe las herramientas y sigue leyendo archivos a mano.
Viven en `novus_rules.py` y viajan **dentro del MCP**, así que funcionan igual
en OpenCode, Claude Code, Cursor, Codex o una flota de subagentes.

### Lo que el cliente hace realmente con un MCP (medido)

Esto no es teoría: son mediciones contra **Claude Code 2.1.314**, comparando
`input + cache` de `claude --print --output-format json` con y sin servidor.

| Qué se midió | Coste |
|---|---|
| Stub con 1 tool y `instructions` vacío | +32 tokens |
| Stub con los **docstrings reales** (5.457 chars), sin `instructions` | **+65 tokens** |
| Stub con `instructions` de 45 KB | +1.887 tokens |

Dos conclusiones que cambian el diseño:

1. **Los esquemas de las tools van diferidos.** 5.457 chars de docstrings
   cuestan 65 tokens: solo viajan los *nombres*. El esquema (y por tanto las
   reglas que lleve el docstring) llega cuando el agente carga la tool, no
   antes. Es buen sitio para reglas *de esa tool*, no para el contrato.
2. **`instructions` se ingiere, pero truncado a ~4.100 chars.** Curva medida
   con el propio contrato: 2.000 chars → 811 tokens · 4.000 → 1.514 ·
   8.000 → 1.542 · 45.086 → 1.546. Satura.

Mandar los 45 KB por ahí entregaba **88 de 796 líneas (9%)** y se perdía en
silencio lo esencial: la regla del filesystem, Ronda 2 y el compiler-in-the-loop.

### Los tres canales, ya con el reparto correcto

| Canal | Qué lleva | Límite |
|---|---|---|
| `instructions` del `initialize` | `CORE_CONTRACT` — 2.808 chars: filesystem vs RAG, qué tool usar, keywords de intent, subagentes, paralelo para consultas independientes | ~4.100 chars, por eso el núcleo cabe entero |
| Tool `novus_rag_contract(section=None)` | `AGENT_CONTRACT` — el overview por defecto, una sección suelta por nombre, o `section='all'` para el manual completo | Ninguno: viaja en el cuerpo de una respuesta |
| `TOOL_DIRECTIVE` | Pie de cada respuesta del RAG, 515 chars | El único que el modelo no puede no leer |

El pie se añade con un decorador (`_with_directive`) **debajo** de `@mcp.tool()`
y con `functools.wraps`, para que FastMCP siga leyendo la firma y el docstring
reales al construir el esquema.

### Subagentes y flotas (Task/Agent, equipos de roles)

El contrato ya **no prohíbe** delegar: prohíbe delegar el RAG a un agente que
no lo haya leído. La regla es una sola, igual para el agente principal y para
cualquier subagente:

> Antes de la primera llamada a `search_novus_knowledge` / `analyze_feature`,
> llamá `novus_rag_contract()` y seguí lo que diga.

Funciona con contexto corto: `novus_rag_contract(section="COMPILER-IN-THE-LOOP")`
devuelve esa sección y nada más.
Sin argumentos devuelve el overview; `section="all"` devuelve el manual completo.
Un nombre que no existe devuelve el índice de las 29 secciones.

Coste real de conectar el servidor a un agente que **no** va a usar el RAG:
**~1.024 tokens** (núcleo + nombres de las tools). Si aun así sobra, no lo
quites con `--disallowedTools` —eso bloquea la llamada, no la conexión, y el
contexto se paga igual—: dale a ese agente un `--mcp-config` propio sin
`novus-rag`, con `--strict-mcp-config`.

### No se genera ningún `CLAUDE.md`

`novus-rag sync` **no escribe** un `CLAUDE.md` en los proyectos. Para cambiar o
añadir reglas: **se edita `novus_rules.py` y ya** — si lo que añades es una
regla dura que todo agente debe conocer sin pedirla, va al `CORE_CONTRACT`
respetando el tope; si es procedimiento de detalle, al `AGENT_CONTRACT`.

`novus-rag clean` ya no borra el `CLAUDE.md`: si el proyecto tiene uno, se respeta.

> Un `CLAUDE.md` escrito a mano con reglas **propias de ese repo** sigue siendo
> perfectamente válido y conviven sin pisarse.

`sync` y `update` sí pueden escribir los `.git/hooks/<nombre>` del repo cuando los hooks globales
están instalados; es plomería de git, no ficheros versionados del proyecto.

---

## 🧭 Contrato técnico, skill y memoria opt-in

El contrato neutral es técnico, no una capa de orquestación: las herramientas devuelven evidencia del
índice como `ruta:línea` con un fragmento verificable, estado de frescura del índice y estado de
caché. El cliente controla su propio flujo y sus reintentos: con evidencia suficiente ya entregada no
se hacen llamadas adicionales de recuperación; la lectura de caché (`get_cached_context`) se usa solo
cuando falta evidencia, y `verify_task` es una sonda voluntaria, nunca un paso impuesto.
`review_change(paths, project=None, root=None, probe=None)` ejecuta sus comprobaciones
estáticas completas con raíz validada y sin registro externo; con `probe` o una sonda guardada `__voluntary__`
también ejecuta esa sonda, añade `## Sonda de la tarea` con `✅ SONDA OK` o `❌ SONDA FALLIDA` e
informa cuántos fallos consecutivos hubo (TTL 24 h, por proyecto y sonda o por ficheros sin sonda) sin
tope ni obligación de parar; el cliente decide si reintenta. Informa `REVIEW_INCOMPLETE` cuando se
omitieron, saltaron o fallaron comprobaciones, y un `VERIFY_OK` local es por fichero y nunca aprobación
global. No guarda planes ni registros externos ni escribe memoria. `verify_task(probe=None,
checks=None, project=None, root=None)` es una sonda voluntaria sin plan ni acceso a memoria que
devuelve PASS/FAIL/SKIP o un error exacto; `SKIP` no cuenta como `PASS` y un fallo nunca bloquea
reintentos. Las herramientas de análisis pueden devolver un `context_id`;
`get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` lee secciones/símbolos
guardados dentro de un presupuesto de tokens de toda la respuesta y nunca ejecuta trabajo implícito.
`CACHE_MISS` tiene motivos estables `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`,
`INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`,
`CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` y `BUDGET_TOO_SMALL`; un GAP devuelve la consulta
pendiente exacta sin bucle y sin inventar rutas ni tablas. Cuando una insignia dice que la rama se
movió, no reindexes desde una tarea: avisa a la persona usuaria.

El recurso preferente es la skill `novus-rag`, desde una fuente única versionada en inglés para
la skill, el brief `client-brief.md`, las instrucciones, las descripciones MCP y
`novus_rag_contract` por sección cuando falte o esté desfasada, que se instala por defecto al
configurar clientes compatibles (`codex`, `claude`, `opencode`), sin sobrescribir
personalizaciones ni modificar flujos; las guías humanas siguen en ES/EN y los mensajes a la
persona usuaria en su idioma, y la fuente operativa única evita cargar traducciones duplicadas. Una
skill previa con contenido distinto nunca se sobrescribe: `novus-rag skill install --to <destino>`
exporta la copia exacta a una carpeta de destino nueva. Los clientes sin skills usan
`novus_rag_contract()` como respaldo, y una
versión desfasada entre skill, manual y contrato se detecta como obsoleta.

La instalación y el sync nunca editan `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones
personalizadas de clientes ni tu skill personal, y la instalación de la skill nunca se ejecuta en un
postinstall ni al arrancar el MCP.

La memoria del proyecto es opt-in: `[memory] enabled = false` es el valor por defecto y, mientras
está desactivada, hay acceso cero a Engram (sin lectura, escritura, subproceso, binario ni SQLite);
actívala explícitamente con `[memory] enabled = true`. Los datos antiguos quedan intactos, el
reindexado es independiente, los hooks de memoria no hacen nada mientras está desactivada y el estado
se ve en la CLI y en `doctor`.

Las secciones antiguas `[workflow]` y `[executors]` siguen cargando pero se ignoran sin reactivar
nada y sin reescritura automática; se muestra un aviso visible, la plantilla nueva no las escribe y
se conservan `[llm]`/`[embeddings]` y los modos de consulta. Los límites operativos 15/5/2 y la
delegación pertenecen al cliente o a T3, nunca al MCP ni a la skill NOVUS.

## 🧱 Bloques literales: lo que NO pasa por el summarizer

Tres partes de la respuesta se emiten **tal cual desde el índice**, sin que el
LLM las toque:

| Bloque | Qué trae |
|---|---|
| 🗄️ `ESQUEMA Y ESCRITURAS` | DDL con columnas, tipos, PRIMARY KEY (compuesta incluida) y FKs, más las sentencias SQL reales (`INSERT INTO note_tags (note_id, tag_id) VALUES (?, ?)`) |
| 🛣️ `RUTAS EN ORDEN DE DECLARACIÓN` | Cada endpoint con verbo, path, `fichero:línea`, **la línea literal** (`router.post('/', (req, res) => {`), el handler al que llama y el comentario que lo precede |
| 🔏 `SUPERFICIE DE LOS FICHEROS` | Firmas por fichero, interfaces incluidas — las props de un componente, que es lo que hace falta para tocarlo |

**Por qué no pasan por el summarizer.** Porque medimos que no sobreviven.
Con la lista de rutas en su contexto y la instrucción explícita de no
resumirla, el summarizer devolvía **4 de 17**: filtra por relevancia. Y el
`PRIMARY KEY` compuesto de `note_tags` desapareció entre dos versiones sin
que cambiara nada del índice. Una lista de hechos no es una síntesis: va
literal o no llega.

### La regla que ordena todo esto

> **Cada cosa que quitas de la respuesta y al agente le hace falta reaparece
> como una lectura de fichero.**

Es la métrica que importa, y es barata de medir: cuenta las lecturas de
código en la traza. Un recorte que baja 7 KB la respuesta y añade un `sed` a
un fichero no es un ahorro. Pasó, está medido, y por eso los datos duros van
literales y lo que se recorta es prosa:

| | Antes | Después |
|---|---|---|
| Catálogo de convenciones repetido entero | 2.940 chars | 1.026 |
| Flujo narrado en ASCII | 11.016 | 1.843 |
| Respuesta completa de `analyze_feature` | 37.584 | ~25.000 |
| Lecturas de código del agente en la tarea | 3 | **0** |

> ⚠️ Al medir un cambio que afecta a QUÉ entra en la respuesta, **sube la
> versión en `_version.py`**. Sin el bump, las mediciones salen idénticas al
> carácter porque son respuestas cacheadas — pasó tres veces en una tarde.

---

## 📖 Guía de uso para agentes — cómo usar el RAG correctamente

### Auto-detección de tipo por keywords (cuando `type_filter="auto"`)

El MCP infiere el tipo automáticamente si la query contiene estas palabras:

| Keywords en la query | Tipo inferido |
|---|---|
| `firma` / `signature` / `return type` / `contract` / `interface` / `dto` | `contract` |
| `constructor` / `inject` / `inyecta` / `depends on` / `dependencia` / `deps` | `dependencies` |
| `deuda` / `debt` / `regla 500` / `god service` / `líneas` / `lines` | `health` |
| `tabla` / `table` / `escribe` / `writes` / `columna` / `db` / `save` / `update` | `db_impact` |
| `comunidad` / `community` / `community_id` / `módulo` / `arch` / `flujo` / `flow` | `architecture` |
| `regla` / `business rule` / `fórmula` / `PRD` / `comisión` | `business_rule` |
| Query con keywords de múltiples tipos | sin filtro (busca en todo) |
| Sin match | sin filtro (busca en todo) |

**Cuándo confiar en `auto` vs forzar el tipo:**
- ✅ **Confía en `auto`** cuando tu query contiene las keywords de dominio en inglés.
- ⚠️ **Fuerza el tipo** cuando la query es semántica/conceptual y NO contiene esas keywords.
  - Ejemplo: `"¿qué depende de OrderStatusService?"` → fuerza `type_filter="dependencies"` (no contiene `"inject"`).
  - Ejemplo: `"providers del PaymentsQueueModule"` → fuerza `type_filter="dependencies"` (módulos no tienen keywords de inyección).

### Tabla de referencia rápida — cuándo forzar cada tipo

| Necesito saber... | type_filter | Cuándo forzarlo |
|---|---|---|
| Rol de comunidades/módulos, community_id del grafo | `"architecture"` | Siempre en la call 1 de la ronda inicial |
| Qué inyecta una clase en el constructor | `"dependencies"` | Query sin palabras `inject/constructor` |
| Qué providers/imports tiene un `*.module.ts` | `"dependencies"` | Siempre — módulos no tienen keywords de inyección |
| Firma de métodos, parámetros, tipo de retorno | `"contract"` | Query sin `firma/signature/return type` |
| Cuerpo completo de un método, lógica interna | `"code"` | Query semántica sin nombre exacto del método |
| Resumen de responsabilidad de un archivo | `"summary"` | Rara vez — `auto` lo resuelve |
| Patrones de naming, convenciones del proyecto | `"conventions"` | El MCP lo inyecta automáticamente siempre |
| Tablas DB, métodos que escriben, columnas afectadas | `"db_impact"` | Query sin `tabla/table/save/update` |
| Deuda técnica, God Services, Regla 500 | `"health"` | Query sin `deuda/debt/líneas/lines` |
| Reglas de negocio de los documentos del proyecto (docs/) | `"business_rule"` | Para auditorías código↔negocio |
| Exploración amplia de un flujo completo | `"all"` o sin filtro | Consultas multi-dominio |

### Pipeline de consulta recomendado para agentes

**Caso 0 — tarea del tablero (ticket real, en lenguaje natural):**

```python
project_memory(project="<proyecto>")                                # opcional: solo con memoria activada y si decides usarla
analyze_implementation_task("<texto del ticket>", projects=[...])  # plan de cambio con evidencia
# ... editar ...
review_change(["src/.../archivo.ts", ...])                          # revisión opcional: compilador + patrón de nombres + reglas
remember(kind="task", title="<plan> · S1: <subtítulo>", plan="<plan>", status="done",
         detail="PUNTO DE CONTINUACIÓN\n- Objetivo: ...", files=["src/.../archivo.ts"])  # opcional; solo con [memory] enabled = true
# opcional: project_memory puede mostrar el detail guardado al retomar desde memoria
```

El `pre-commit` de git hace la misma revisión sobre las líneas cambiadas, haga el commit el agente que sea. Cuando `[memory] enabled = true` y decides usar la memoria, `remember` puede guardar una tarea con `plan`, `status` y su `detail`, que queda visible en `project_memory` al retomar en un chat nuevo; usar memoria es opcional y nunca obliga antes de usar shell, planificar ni tras una subtarea.

**Caso A — tarea de feature completa (≥2 secciones del catálogo):**

```python
analyze_feature("<nombre>")  # UNA call, 7 secciones en paralelo (~35s interno)
```

Resultado: el agente recibe business + conventions + architecture + deps +
snippets en un solo reporte y puede empezar a implementar sin más queries
(verificado en benchmarks: cero Ronda 2, cero filesystem).

> Engram en paralelo SÍ permitido: `mem_search #[Proyecto]` puede ir junto con
> la call a `analyze_feature` (es otro servidor MCP, no compite por el stdio
> del MCP novus-rag).

**Caso B — query puntual (1 sola sección, sin contexto adicional):** aplica solo cuando el agente
sabe que necesita EXACTAMENTE una sección. En ese caso usa `search_novus_knowledge` con su intent en
la query.

**Ronda 1 (puntual) — la que depende de otra va después; las independientes pueden ir juntas:**
```
search_novus_knowledge(
  query="show me the snippet of NombreClase.metodo",  # la keyword solo fuerza esta sección
  type_filter="auto"
)
→ Esperar respuesta. Emitir texto al usuario (respiro) antes de la siguiente.
```

**Ronda 2 — solo si Ronda 1 puntual dejó gap específico:**
```
search_novus_knowledge(
  query="[NombreClase] constructor inject dependencies",
  type_filter="dependencies"
)
→ Un GAP de inyección solo es válido si esta búsqueda tampoco retorna el chunk.
```

> **Ronda 2 NO aplica después de `analyze_feature`**. La macro ya ejecutó las 5
> subconsultas con intent estricto interno; una sección vacía significa que esa
> subconsulta no la recuperó: no prueba que el elemento esté sin indexar ni ausente. Confirma con
> `literal=True` sobre una ruta del bundle (o la query exacta) antes de declarar GAP.

> **Regla anti-gap falso**: Nunca declarar un GAP de inyección sin haber lanzado
> una Ronda 2 con `type_filter="dependencies"`. El 90% de los gaps de inyección
> son falsos negativos por queries sin keywords de constructor.

**Anti-patrón explícito :**

```
❌ MAL — pipeline serial viejo (5 calls en serie, ~110s, +30% tokens):
1. search_novus_knowledge("conventions of X")
2. search_novus_knowledge("business rule X")
3. search_novus_knowledge("architecture of X")
4. search_novus_knowledge("deps of X")
5. search_novus_knowledge("snippet of X")

✅ BIEN — macro paralela (1 call, ~20s):
analyze_feature("X")
```

### Fallback automático del MCP

Si con el `type_filter` especificado se obtienen < 5 resultados, el MCP amplía
automáticamente a búsqueda general sin filtro. No es necesario hacer nada — el
agente lo recibe como si hubiera buscado sin filtro.

### Sistema de scoring del triaje (1-5)

| Score | Criterio |
|---|---|
| 5 | Identidad total — método exacto, CONTRACT/DEPS/DB_IMPACT del elemento pedido |
| 4 | Vínculo directo — lógica que consume el contrato, o ARCH MAP cuyos MEMBERS contienen archivos de la query |
| 3 | Mapa necesario — INTENT/ARCH MAP relevante, DEBT de archivo involucrado |
| 2 | Contexto débil — metadatos de archivos periféricos (`architecture` y `dependencies` pasan con score ≥ 2) |
| 1 | Ruido — boilerplate, archivos de otro proyecto, sin relación semántica |

Solo pasan al contexto final los chunks con score ≥ 3. Excepción: `architecture`
y `dependencies` pasan con score ≥ 2 para no perder contexto estructural.

### Pipeline interno de búsqueda

```
query → detect_type_hint() → filtro tipo en LanceDB
      → get_embedding_async() [AsyncOpenAI, no bloquea event loop]
      → asyncio.gather() lanza en paralelo:
          · arch chunks:    vectorial WHERE type='architecture' (top 30)
          · vector_results: vectorial WHERE type != 'architecture' (top 45)
          · fts_results:    FTS     WHERE type != 'architecture' (top 45)
          · conv_chunks:    vectorial WHERE type='conventions' (top 1) — SIEMPRE
      → fallback a búsqueda general si < 5 resultados (en parallel gather)
      → asyncio.gather() lanza en paralelo:
          · triage (LLM rápido, concurrencia acotada; sin plazo para el modelo por defecto)
          · arch scoring (member match exacto contra filenames) — CPU en executor
      → conventions prepended en posición 0 si no llegó por vector
      → Conflict Detector: cruces de comunidad sin EXTERNAL_DEP + violaciones de convención
      → ordenar por prioridad: conventions > arch > contract > deps > db_impact > health > code > summary
      → summarize_with_api_async() [AsyncOpenAI, no bloquea event loop]
      → auto-inject business rules (P3.x) — anexa al final si aplica
      → respuesta: 🚨 CONFLICT (si aplica) + COMUNIDADES + MATRIZ + SNIPPETS + DB + GAPS + 🧠 BUSINESS
```

### Estructura de respuesta del summarizer

```
### 🕸️ COMUNIDADES DEL GRAFO
community_id=12 → MEMBERS: [...] → Orquestación del payout
community_id=7  → MEMBERS: [...] → Proveedor externo

### 🔍 URL DE GUIA
### 🔍 URL DE IMPLEMENTACION
### ⚙️ MATRIZ TÉCNICA
### 📦 SNIPPETS
### 🗄️ TABLAS DB
### ⚠️ GAPS
### 🧠 BUSINESS RULES RELACIONADAS (si auto-inject aplica)
```

> **Regla 9 del Summarizer**: Si el contexto contiene chunks `ARCH MAP: community_id=`, TODOS los `community_id` numéricos se listan explícitamente. Nunca omitidos.
> **Regla 10 del Summarizer**: Si el contexto contiene chunks `DEPS: X depends on [...]`, se usan para resolver si la interacción entre dos servicios es DIRECTA (X inyecta Y en constructor) o INDIRECTA (X → Z → Y). Si el chunk DEPS no está, se declara GAP explícito.

### Formato de chunks de arquitectura

```
ARCH MAP: community_id=12
MEMBERS: completeOrder [src/orders/orders-status.service.ts:142], PaymentService [src/payments/payment.service.ts:8], order-payments.service.ts, order-manage.repository.ts, ...
EXTERNAL_DEPS: payout.service.ts -> payout-provider.service.ts (community 7)
SUMMARY: Este módulo orquesta el ciclo de vida del payout automático...
```

> Cada miembro que el indexer pudo cruzar con su AST trae `[path:line]`. Si el
> símbolo no se localizó (arrow fn asignada a const, alias, nodo del grafo que
> es un archivo) se emite tal cual el label original. El `[path:line]` es
> **información de ubicación**, no autorización para explorar: la regla 1.2 (filesystem solo para
> mutación) prohíbe `Read`/`grep` para entender código. Releer un fichero que la respuesta ya apuntó,
> para confirmar cambios sin commitear antes de editar, es la excepción permitida. Para ver el cuerpo
> del método, lanzar `intent=snippets` al RAG.

---

## 🛡️ Qué garantiza una respuesta (y qué no)

El RAG puede equivocarse. Lo que **no** puede hacer es equivocarse **en
silencio**: cada cosa que una respuesta no sostiene va marcada en el sitio, no
en una nota al pie. Esta es la tabla de marcas y qué hacer con cada una.

| Marca | Qué significa | Qué hacer |
|---|---|---|
| ✅ **RAG FRESCO** | El índice es reciente: eso mide antigüedad, NO que la rama esté al día. | Comprueba el commit de la rama antes de tratar un literal como fuente de verdad. |
| ⚠️ **[FRESCURA NO VERIFICABLE — literal del índice]** | Ese literal no tiene procedencia verificable de HEAD. | No es evidencia del HEAD actual; relee `path:line` antes de editar. |
| ✅ **RAG FRESCO + ✏️ ficheros** | El índice está al día; lo que cambió es tu copia **sin commitear**. | Releer SOLO esos ficheros antes de editarlos. |
| 🌿 **OTRA RAMA** | Estás en una rama distinta de la indexada. La respuesta describe la indexada y es fiel a ella. | Usarla como referencia. No hace falta indexar tu rama. |
| ⛔ **No hay respuesta** (con `stale_policy = "refuse"`) | El tip de la rama se movió (merge/pull/commit) y la reindexación no llegó. Por defecto (`warn`) el RAG responde desde el commit indexado con un aviso que muestra ambos commits. | `novus-rag sync` si fue un merge, `novus-rag update` si solo ficheros. **No** es permiso para ir al filesystem. |
| ⚠️ **[DESMENTIDO POR EL ÍNDICE]** | Una sección declaró ausente algo que el índice **sí** tiene. Cada subquery ve su propio contexto; la macro las pega. | Ignorar el GAP: la marca dice dónde está la prueba. |
| ⚠️ **[FIRMA INCOMPLETA]** | La firma publicada (chunk `contract`) no coincide con el cuerpo real (chunk `code`). | Usar la firma de la marca, no la de la superficie. |
| ⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE]** | Ese bloque **no** lleva puntero a 📎 CUERPOS LITERALES: lo escribió el LLM. | **No copiarlo.** Pedirlo con la query que la propia marca da. |
| ⚠️ **[PUNTERO DESCARTADO]** | Un `[CUERPO LITERAL → path:line]` que no corresponde a ningún literal adjunto. | Pedir el cuerpo por nombre. El `path:line` era inventado. |
| ⚠️ **[RESPUESTA CORTADA POR PRESUPUESTO]** | El summarizer agotó sus tokens; la sección acaba a media frase. | Lo que falta **no** es un hueco del índice: pedir esa parte acotada. |
| ⚠️ **convenciones no indexadas** | El proyecto no tiene chunk `conventions` (Pillar 5). Lo que sigue lo **dedujo** el modelo del código. | `novus-rag sync`. Y no tomarlo por el catálogo real. |

**La regla que ordena todo esto:** *la única prueba de procedencia es el
puntero.* Un cuerpo viene del índice si —y solo si— lleva
`[CUERPO LITERAL → path:line]`. Que el símbolo esté rescatado no basta: la
sustitución se salta a propósito cuando las llaves no cuadran, y entonces lo
que se ve es prosa del LLM. Todo fence sin puntero va marcado, tenga símbolo
reconocible o sea un fragmento suelto.

**La cabecera lleva huella del build** (`V<version>+<short-sha>`, ilustrativo): los 7 primeros del
md5 del módulo. El número de versión sube al cerrar, no en cada arreglo, así
que sin la huella dos respuestas de código distinto se ven iguales — y
comparar pasadas es como se prueba esto.

**Lo que NO está garantizado**, dicho claro:

- **Qué items concretos nombra la prosa varía entre llamadas.** El catálogo de
  convenciones siempre está (va literal); qué ejemplos específicos de la
  feature cita la sección de arriba depende de qué recuperó esa subquery.
- **Los GAPs acotados a un artefacto** (*"no aparece en el DDL, no es
  columna"*) **no se desmienten**, porque suelen ser ciertos. Solo se
  desmiente la negación general.
- **El `Lanzar:` que el modelo escribe en su prosa** puede repetirse entre dos
  temas distintos: lo redacta él, no el motor.

