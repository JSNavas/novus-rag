[← Volver al README](../README.md)

# 🏛️ Arquitectura

Cómo está construido el stack: componentes, tipos de chunk, los 6 pillars de extracción, el pipeline de indexado y el detector de stack.

## 🏛️ Arquitectura del Stack

| Componente | Rol | Por qué |
|---|---|---|
| **LanceDB** | Base vectorial local + FTS híbrida | Serverless (sin Docker), embebida en proceso, Apache Arrow → cero ops. |
| **Embeddings — 2 rutas** | Vectorización de chunks | **Ruta A/B:** `openai/text-embedding-3-small` vía OpenRouter (1536d, ~440ms). **Ruta C ($0):** `nomic-embed-text` local en Ollama (768d, 32,6 txt/s, 325MB) — bake-off 25-nov-2026: paridad de recuperación con el cloud. Ver *Rutas del RAG*. |
| **tree-sitter** | Parser AST de TS/JS/Python/PHP/Rust (y el `<script>` de Vue) | Extrae métodos, clases, contratos sin ejecutar el código. Un solo mapa de extensiones (`LANG_MAP` en `index_project.py`); lo que no tiene parser se trocea por líneas con su línea real. Versiones fijadas: cambios en grammars rompen retro-compatibilidad. |
| **Graphify** | Grafo de dependencias del proyecto (`graph.json`) | Detecta comunidades reales (Louvain) — el "qué se conecta con qué" estructural, no semántico. |
| **Repomix** | Pack del código fuente en XML | Fuente única de verdad para el indexado masivo, evita N reads del filesystem. |
| **OpenRouter** | Gateway de modelos LLM | Embeddings `text-embedding-3-small` por defecto (la ruta C usa nomic local en Ollama). El chat solo cuando **no** hay `NOVUS_LLM_BASE_URL`: Gemini 2.5 Flash Lite (triage + convenciones), GLM 5.3 Flash (síntesis del indexador), Claude Haiku 5.5 (summarizer). |
| **Chat por proxy o directo** | Ruta B: proxy con suscripción (`NOVUS_LLM_BASE_URL`). Ruta C: **OpenCode Go directo** (`NOVUS_LLM_PROVIDER=opencode`, keys `OPENCODE_API_KEY_N`) | Ruta B: **todo** el chat va a `NOVUS_LLM_MODEL` con el thinking apagado. Ruta C: cadena modelo × cuenta (`beam-free` → `deepseek-v4.1-flash`) sin proxy intermedio. Ver *Rutas del RAG*. |
| **FastMCP** | Servidor MCP (stdio) | Expone las herramientas (`analyze_feature`, `analyze_implementation_task`, `review_change`, `search_novus_knowledge`, `novus_contract`, `list_indexed_projects`, `verify_file`) y el contrato del agente a cualquier cliente MCP. |
| **Engram** | Memoria persistente entre sesiones (MCP separado) | El RAG conoce el código de HOY; Engram conoce decisiones, bugs y convenciones de AYER. |

---

## 🧬 Tipos de Vectores

Cada archivo indexado genera múltiples chunks de tipos distintos. El agente
filtra por `type_filter` o deja que el MCP auto-detecte por keywords.

| Tipo | Qué contiene | Ejemplo de texto indexado |
|---|---|---|
| `conventions` | 1 por proyecto. Estándar REAL detectado con CUMPLE/VIOLA: idioma, arquitectura de capas (Service vs Repository), tipado (`any`?), validación (DTOs+class-validator?), enums, Swagger, manejo de errores, naming, shared/, inyección. 13 campos para NestJS. Siempre se inyecta en posición 0 del contexto (prioridad 0, score mínimo 4). | `CONVENTIONS: IDIOMA_VARIABLES: inglés. INYECCION: private readonly en constructor. NAMING_CLASES: PascalCase + sufijo. MANEJO_ERRORES: throw NotFoundException.` |
| `architecture` | 1 chunk por comunidad del grafo (Louvain). Trae `MEMBERS [path:line]`, `EXTERNAL_DEPS` a otras comunidades, `SUMMARY` semántico. Es el "mapa" del proyecto. | `ARCH MAP: community_id=12 MEMBERS: editProduct [src/admin.controller.ts:29], PlayerOverride [src/core/schemas/player-override.schema.ts:12], payout.service.ts EXTERNAL_DEPS: payout.service.ts -> payout-provider.service.ts (community 7) SUMMARY: Módulo de retiros — gestiona estados y auditoría...` |
| `summary` | Resumen LLM de 2 frases por archivo. Captura responsabilidad + patrón de convenciones observado. | `INTENT: OrderStatusService gestiona el ciclo de aprobación/rechazo de retiros manuales. PATRON: inglés, throw BadRequestException, repository inyectado.` |
| `code` | Bloques AST (cuerpos de métodos, clases completas) extraídos por tree-sitter. El **cuerpo real**, no la firma. Múltiples chunks por archivo. | `FILE: src/orders/orders-status.service.ts (Line 42)\nasync completeOrders(ids: number[]) { ... }` |
| `contract` | Firma completa de cada método: nombre, parámetros tipados, tipo de retorno. 1 por método. | `CONTRACT: Method approveManualOrders(orderIds: number[], userId: number) -> Promise<{updatedCount: number}> in OrderStatusService` |
| `dependencies` | Inyecciones del constructor de cada clase. 1 chunk por clase. | `DEPS: PaymentEventsConsumer depends on [AutomaticPaymentsQueueProcessor, AwsSqsService, ConfigService]` |
| `health` | Métricas de deuda técnica por archivo: líneas totales, cantidad de métodos públicos, flag de Regla 500 (>500 líneas = Alto Impacto). | `DEBT: orders-status.service.ts …` o `Violates Regla 500.` |
| `db_impact` | Mapeo método → tabla → columnas. Detecta `@Entity`, `.update()`, `.save()`, `.set({...})`, `createQueryBuilder()`. | `DB_IMPACT: updateOrderStatusBulk writes to table 'retiros' on columns [statusId, paymentDate]` |
| `flow` | Secuencias de control del AST (camino feliz): cadena de llamadas detectadas. Mínimo 2 pasos, máximo 15. | `FLOW: enqueueBatch -> sqs.sendMessage -> persistAuditLog -> finalSummary` |
| `error_path` | Fragmentos de manejo de error: bloques `try/catch/throw/reject` con su contexto. | `ERROR_PATH: catch (e) { throw new BadRequestException(...) } in approveOrder` |
| `cross_call` | Llamadas HTTP outbound entre proyectos del monorepo (verbo + path normalizado con `{id}` en path params). Alimenta la sección 🌉 CROSS-PROJECT CALLS del MAPA multi. | `CROSS_CALL: GET /admin/players/{id} from cache-api.service.ts -> cache-api` |
| `business_rule` | Sección de `B-LOGIC.md` (documento de producto en la raíz del proyecto) por heading `##/###/####`. Conserva breadcrumb jerárquico. | `BUSINESS_RULE: [7. Monetización > 7.1 Microtransacciones > 7.1.2 Tools] Sustituciones (Global+Elite) — $1 / 1.000 LC. Permite hasta 4 cambios extra por fecha...` |

---

## 🔬 Los 6 Pillars de Extracción

### Pillar 1 — Contract Extractor
Firma completa de cada método (nombre, parámetros tipados, retorno). El agente
sabe qué retorna sin abrir el archivo.

**Rutas HTTP.** El mismo pase emite un contrato `ROUTES:` por fichero con los
endpoints **en orden de declaración y con su línea** — `router.post('/x')` de
Express/Fastify y `@Post('x')` de NestJS. El orden importa: en Express una
ruta literal declarada después de una paramétrica no se alcanza nunca, y ese
dato solo estaba en el fichero (medido: el CTO abría `notes.routes.ts` para
verlo).

### Pillar 2 — Dependency Extractor
Inyecciones del constructor de cada clase. El agente sabe qué depende de qué
sin leer el constructor.

> **`Dependencias: 0` no siempre es un fallo.** Este pillar extrae inyección
> por constructor. Un proyecto de funciones de módulo con imports ES (React,
> Node sin DI) no inyecta nada, y el cero es la respuesta correcta — la
> relación entre ficheros la da el grafo (`architecture`), no este pillar.

### Pillar 3 — Health / Debt Auditor
Líneas y métodos por archivo. Marca **God Services > 500 líneas** como Alto
Impacto. El agente trata esos archivos con cuidado especial.

### Pillar 4 — DB Impact Scraper
Emite dos cosas: el **esquema** (`DB_SCHEMA`) y las **escrituras** (`DB_IMPACT`).

El esquema sale del DDL del proyecto (`CREATE TABLE`) con columnas, tipos,
PRIMARY KEY —compuesta incluida— y FKs. Es lo que un agente no puede deducir
sin abrir el fichero, y su ausencia estaba medida: en una sesión real el CTO
hizo `grep note_tags src/server/db.ts` justo para eso.

Las escrituras mapean método → tabla → columnas por dos caminos:

- **ORM**: `@Entity`, `.update()`, `.save()`, `.set({…})`, `createQueryBuilder()`,
  y los equivalentes de Mongoose (`updateOne`, `findOneAndUpdate`, `bulkWrite`…).
- **SQL crudo**: `INSERT INTO` / `UPDATE` / `DELETE FROM` dentro del cuerpo,
  con la tabla sacada del propio SQL. Cubre `better-sqlite3`, `pg`, `mysql2`,
  PDO y compañía.

> El camino SQL no es un extra. Sin él, el pillar salía a **cero** en todo
> proyecto sin ORM: `_file_uses_db` exigía un import de ORM y un repositorio
> importa su propio `./db.js`, no el driver, así que el extractor ni se
> ejecutaba. Un proyecto React + better-sqlite3 pasó de 0 a 15 chunks.

### Pillar 5 — Conventions Extractor
Al final del sync, Gemini Flash Lite analiza una muestra de 10 archivos
representativos y emite **1 chunk `conventions` por proyecto** que detecta el
**estándar REAL** del proyecto con marca **CUMPLE/VIOLA** por regla. En NestJS
emite 13 campos: idioma de variables/métodos, **ARQUITECTURA_CAPAS**
(Controller→Service→Repository: dónde se arman las queries), **TIPADO** (¿hay
`any`/`unknown`?), **VALIDACION** (DTOs + class-validator vs body crudo),
**ENUMS** (nativos vs strings mágicos), DTOs, **SWAGGER** (¿endpoints
decorados?), **MANEJO_ERRORES** (excepciones nativas vs try/catch manual),
interfaces, **SHARED** (lo común en `shared/`/`common/` vs duplicado), naming
de clases/archivos, inyección. Se inyecta en posición 0 de toda respuesta para
que el agente conozca el estándar y la deuda del proyecto antes de escribir
código.

**El presupuesto es grande a propósito.** El modelo no obedece la regla de
brevedad del prompt: medido contra `gemini-2.5-flash-lite`, devuelve 10-35
identificadores por campo aunque se le pidan 3 (con `reasoning_tokens=0` — no
es thinking, es enumeración). Si esa enumeración agota el tope, los campos
restantes **no se escriben** y el chunk sale con 1 campo: roto, pero con
aspecto de válido. Por eso el reintento pide 8000 tokens de completion (~$0.003
en flash-lite) y el recorte a 3 ejemplos por campo se aplica **después**, en
`_recortar`: el tope alto garantiza que la respuesta llegue al último campo sin
engordar el índice. Si aun así falla, el sync **lo dice** y no se tumba — el
proyecto queda sin convenciones y se repara sin re-indexar todo:

```bash
cd <proyecto> && index_project.py --conventions-only
```

### Pillar 6 — Business Logic Extractor
Indexa `B-LOGIC.md` (documento de producto/PRD en la raíz del proyecto) por
headings `##/###/####` con breadcrumb jerárquico. Cada sección queda como chunk
`business_rule` con prefijo `BUSINESS_RULE: [h1 > h2 > h3]`.

**Tres modos de consulta**:

| Modo | Cuándo | Cómo |
|---|---|---|
| **Explícito** (`intent=business`) | Necesitás reglas sobre un tema (top-10 por relevancia, L2<1.15) | `search_novus_knowledge("business rule for fees", type_filter="business_rule")` |
| **Auto-inject** | Lanzaste `intent=architecture/tables/deps/gaps` | El MCP busca chunks `business_rule` en paralelo y los anexa al final del MAPA |
| **Auto-detect** | Tu query contiene `regla`, `fórmula`, `PRD`, `comisión`… | El MCP rutea solo a `type_filter=business_rule` |

> **Por qué dual-query en el auto-inject**: la query del agente suele venir en
> inglés técnico (`"architecture of consumables flow"`) y el doc B-LOGIC.md
> está en español de producto. Una sola búsqueda vectorial deja afuera
> secciones críticas. Solución: el MCP genera una **variante en español** vía
> Gemini Flash Lite, busca con las dos en paralelo, deduplica por
> `path::breadcrumb`, filtra por umbral L2 < 1.40.

---

## 🚀 Pipeline de Indexación (`index_project.py`)

```
repomix-output.xml → parse <file> tags
  → should_ignore? (node_modules, dist, .spec.ts, vendor, test/, jest.config.*)
  → is_swagger_decorator? → skip Intent, solo chunks
  → Intent LLM (modelo de la ruta: Gemini Flash Lite por defecto) — incluye PATRON: convenciones observadas
  → AST chunks via tree-sitter
  → Pillar 1: extract_contracts()
  → Pillar 2: extract_dependencies()
  → Pillar 3: extract_health()
  → Pillar 4: extract_db_impact()
  → embed con el modelo de la ruta activa: text-embedding-3-small vía
    OpenRouter (1536d) o nomic-embed-text local (768d, ruta C — ver *Rutas del RAG*)
  → upsert en LanceDB por path+project
  → Pillar 5: index_conventions() — 1 chunk por proyecto con patrones consolidados
  → Pillar 6: index_business_rules() — si existe B-LOGIC.md en la raíz
  → AUTO-PATCH: detecta archivos del filesystem no indexados por repomix e indexa automáticamente
  → FTS index regenerado
```

**Modo Smart Patch**: `python index_project.py src/auth.service.ts` — indexa solo ese archivo.

**Modo Sync Total**: `python index_project.py` — **limpia todos los vectores del proyecto en LanceDB antes de re-indexar** (slate limpio garantizado), genera conventions, auto-parchea archivos faltantes.

> El reporte final de comunidades arquitectónicas muestra las **comunidades
> reales del grafo** (IDs únicos de Louvain), no los chunks vectorizados.
> Ej: `53 comunidades (406 chunks)`.

> 🔀 Cambiar el modelo de embeddings ya NO exige borrar nada: la DB, los hashes
> y los caches se **namespacan solos** por modelo (`_por_embed`) — la base del
> cloud (`~/.novus_rag_db`) y la de nomic (`~/.novus_rag_db_nomic-embed-text`)
> conviven sin pisarse. Cada base se llena con `novus-rag sync` y borrarla es
> siempre decisión explícita del dueño.

---

## 🎨 Detector de stack determinista

`novus_pack.py` (lo que antes hacía `mix()` en el shell) lee `package.json` / `composer.json` /
`krakend.*` en vez de heurísticas de carpetas. Cubre 12 stacks:

| Stack | Marcador en `package.json` |
|---|---|
| **Monorepo (apps/packages)** | `pnpm-workspace.yaml` / `turbo.json` / `nx.json` / `lerna.json` o `apps/`+`packages/` |
| Laravel | `composer.json` (no es Node) |
| NestJS | `@nestjs/core` |
| Next.js | `next` |
| Remix | `@remix-run/{dev,node,react,serve}` |
| **React Router 7** | `@react-router/{dev,node,serve}` |
| Nuxt | `nuxt` |
| SvelteKit | `@sveltejs/kit` |
| Angular | `@angular/core` |
| Vue (puro) | `vue` (sin nuxt) |
| Svelte (puro) | `svelte` (sin sveltekit) |
| React (Vite/CRA) | `react` o `react-dom` (sin remix/next/react-router) |
| Express / Fastify / Node | `express` / `fastify` / fallback |

**Orden por especificidad**: marcadores más específicos primero (un proyecto
Next tiene `react` también, pero Next es más específico). NestJS antes que
Express, Nuxt antes que Vue, SvelteKit antes que Svelte.

El **monorepo (apps/packages)** se evalúa antes que los stacks de framework
individuales: en un monorepo pnpm el `package.json` raíz no tiene marcador de
framework (solo workspaces), así que sin esta rama caería al fallback total —
que no setea `INCLUDES` y rompe el flujo posterior de Graph-Intelligence.

---



## Resolución de tareas sin LLM (`task_resolver.py`, V11.9.125)

`analyze_implementation_task` resuelve la tarea contra el índice **antes** de llamar a ningún LLM
(< 1 s por tarea), cargando por proyecto (rama más reciente) firmas, rutas, `DB_IMPACT`/`DB_READ`,
`DB_SCHEMA`, `CROSS_CALL`, `TESTS:`, constructores e identidad declarada:

1. **Términos**: palabras de la tarea + vocabulario es→en de software/negocio (de la lengua, no de
   un proyecto) + formas conjugadas/plurales/participios. La **jerga de cada proyecto** se aprende
   de su índice al consultar (`_alias_del_indice`: si "Power Ups" solo vive en textos, su nombre en
   el código sale de las rutas de esos ficheros). Enumeraciones ("A, B, C y D") = un concepto.
2. **Puntuación**: nombre y ruta del símbolo, y el **contenido** de cada chunk ponderado por rareza
   (IDF); verbos genéricos pesan menos; gana quien cubre más conceptos; un DTO que encaja arrastra
   al método que lo recibe; en tareas de tabla/entidad, las entidades que nombran los conceptos.
3. **Proyecto**: por evidencia + identidad declarada (`package.json`, títulos de Swagger, `main.ts`)
   + el sitio que nombra la tarea ("en el monolito", "desde el módulo X"). Clases nombradas en la tarea
   mandan; piezas de framework por su función (scheduler, registro de policies, middleware, global
   scopes); del front al handler por la ruta que llama; cadena de eventos emisor ↔ listeners.
4. **Secciones literales**: glosario, proyectos a tocar, esquema actual, código/config/infra (por
   pieza técnica, con ficheros de configuración y variables de entorno), mapa de propagación
   (⬆️ llamadores→ruta→otros proyectos, ⬇️ tablas y quién más las toca, ➡️ llamadas salientes,
   🔌 constructor, 🧪 tests, ⚡ eventos y su registro, 👁️ observers, 🧩 componentes usados, quién
   LEE cada tabla), tarea vs código, cuerpos literales y reglas por mayoría (por framework).
5. **Comparación**: si la tarea nombra dos proyectos y pide comparar, devuelve cada lado por separado
   y lo que no existe en uno de ellos, sin plan de implementación.

De `analyze_feature` solo se conservan sus bloques literales; la prosa del modelo se omite.
`review_change` usa el mismo módulo para revisar ficheros editados.
