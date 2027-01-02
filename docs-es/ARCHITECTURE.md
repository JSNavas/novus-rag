[← Volver al README](../README.es.md)

# 🏛️ Arquitectura

Cómo está construido: componentes, tipos de chunk, los seis pilares de extracción, el pipeline de
indexado y la detección de stack.

## Componentes

| Componente | Función | Por qué |
|---|---|---|
| **LanceDB** | Base vectorial local + búsqueda full-text híbrida | Sin servidor (sin Docker), embebida en el proceso, Apache Arrow: cero operación. |
| **Embeddings** | Vectorización de chunks | **Por defecto:** OpenCode Go `gemini-embedding-2` por `/zen/v1` (3072d) cuando hay una clave de OpenCode configurada; sin clave cae a `nomic-embed-text` en Ollama (768d). **Gratis/offline:** `nomic-embed-text` en Ollama (768d; preset `nomic-local`). **Nube:** `text-embedding-3-small` por OpenRouter (1536d). `[embeddings]` (o `NOVUS_EMBED_*`) puede sobrescribir el modelo y la dimensión del preset, por ejemplo `bge-m3` (1024d) en Ollama; cada modelo resuelto tiene su propia base y hashes (solo el histórico `text-embedding-3-small` conserva la ruta sin sufijo), así las dimensiones nunca se mezclan. **Política de cuentas:** con `[accounts] pinned`, todas las llamadas (LLM y embeddings) usan esa cuenta, incluso sobre `NOVUS_EMBED_API_KEY`; en `auto` se prueban las cuentas configuradas en orden numérico y se cambia en el primer error de cuota/auth sin `sleep`, pausando la cuenta agotada para las siguientes llamadas (una `NOVUS_EMBED_API_KEY` explícita conserva su comportamiento de clave única en `auto`). |
| **tree-sitter** | Parser AST de TS/JS/Python/PHP/Rust (y el `<script>` de Vue) | Extrae métodos, clases y contratos sin ejecutar el código. Un solo mapa de extensiones (`LANG_MAP` en `index_project.py`); lo que no tiene parser se trocea por líneas con su número real. Versiones fijadas: los cambios de gramática rompen la compatibilidad. |
| **[graphify](https://github.com/Graphify-Labs/graphify)** | Grafo de dependencias del proyecto (`graph.json`) | Encuentra comunidades reales (Louvain): lo que está conectado estructuralmente, no lo que se parece. Corre sobre el AST local, sin claves. |
| **Empaquetador nativo** | Pack en memoria (sin Node/XML) | Fuente del sync y del indexado masivo; evita N lecturas del filesystem. El parser XML de Repomix solo queda como compatibilidad interna si el módulo nativo no está disponible. |
| **LLM** | Resúmenes cortos, triage, convenciones y síntesis de respuestas | **Por defecto:** OpenCode Go, solo de pago: `hy4-flash` → `deepseek-v4.1-flash`, rotando entre tus cuentas en `/zen/go/v1`. La cadena propia del RAG es solo de pago: no se usan modelos free para triage, resúmenes ni subconsultas; la elección de modelos de subagentes pertenece al cliente. **Otros proveedores:** OpenRouter o cualquier endpoint compatible con Anthropic (`[llm] base_url`). El modelo nunca escribe código, esquemas ni rutas: salen literales del índice. |
| **FastMCP** | Servidor MCP (stdio) | Expone las 9 tools neutrales (`search_novus_knowledge`, `novus_latency_summary`, `novus_rag_contract`, `list_indexed_projects`, `get_cached_context`, `analyze_implementation_task`, `verify_task`, `review_change`, `analyze_feature`), la caché local de contexto y el manual versionado de la skill a cualquier cliente MCP. |

---

## 🧬 Tipos de chunk

Cada fichero indexado genera varios chunks de tipos distintos. El agente filtra con `type_filter` o
deja que el MCP detecte el intent por keywords.

| Tipo | Qué contiene | Ejemplo de texto indexado |
|---|---|---|
| `conventions` | Uno por proyecto. El estándar REAL detectado, con CUMPLE/VIOLA: idioma, arquitectura por capas (Service vs Repository), tipado (`any`?), validación (DTOs + class-validator?), enums, Swagger, manejo de errores, naming, código compartido, inyección. Siempre se inyecta primero. | `CONVENTIONS: IDIOMA_VARIABLES: inglés. INYECCION: private readonly en constructor. NAMING_CLASES: PascalCase + sufijo. MANEJO_ERRORES: throw NotFoundException.` |
| `architecture` | Un chunk por comunidad del grafo (Louvain), con `MEMBERS [path:line]`, `EXTERNAL_DEPS` a otras comunidades y un `SUMMARY`. El mapa del proyecto. | `ARCH MAP: community_id=12 MEMBERS: editProduct [src/admin.controller.ts:29], payout.service.ts EXTERNAL_DEPS: payout.service.ts -> payout-provider.service.ts (community 7) SUMMARY: Módulo de pagos a terceros — gestiona estados y auditoría…` |
| `summary` | Resumen de dos frases por fichero: responsabilidad + patrón de convenciones observado. | `INTENT: OrderStatusService gestiona el ciclo de aprobación/rechazo de pedidos manuales. PATRON: inglés, throw BadRequestException, repository inyectado.` |
| `code` | Bloques AST (cuerpos de métodos, clases enteras) extraídos por tree-sitter. El **cuerpo real**, no la firma. | `FILE: src/orders/orders-status.service.ts (Line 42)\nasync completeOrders(ids: number[]) { ... }` |
| `contract` | Firma completa de cada método: nombre, parámetros tipados, tipo de retorno. | `CONTRACT: Method approveManualOrders(orderIds: number[], userId: number) -> Promise<{updatedCount: number}> in OrderStatusService` |
| `dependencies` | Inyecciones del constructor de cada clase. | `DEPS: PaymentEventsConsumer depends on [PaymentsQueueProcessor, SqsService, ConfigService]` |
| `health` | Deuda técnica por fichero: líneas totales, número de métodos públicos, la marca de 500 líneas (alto impacto). | `DEBT: orders-status.service.ts … Violates the 500-line rule.` |
| `db_impact` | Método → tabla → columnas. Detecta `@Entity`, `.update()`, `.save()`, `.set({...})`, `createQueryBuilder()` y SQL directo. | `DB_IMPACT: updateOrderStatusBulk writes to table 'orders' on columns [statusId, paymentDate]` |
| `flow` | Secuencias de control del AST (camino feliz): la cadena de llamadas detectada, de 2 a 15 pasos. | `FLOW: enqueueBatch -> sqs.sendMessage -> persistAuditLog -> finalSummary` |
| `error_path` | Fragmentos de manejo de errores: `try/catch/throw/reject` con su contexto. | `ERROR_PATH: catch (e) { throw new BadRequestException(...) } in approveOrder` |
| `cross_call` | Llamadas HTTP salientes entre proyectos (verbo + path normalizado con `{id}`). Alimenta la sección 🌉 LLAMADAS ENTRE PROYECTOS. | `CROSS_CALL: GET /admin/players/{id} from cache-api.service.ts -> cache-api` |
| `business_rule` | Una sección (`##/###/####`) de un documento de reglas de negocio de `docs/`, con su ruta de títulos. | `BUSINESS_RULE: [Devoluciones > Aprobación > Límites] Una devolución de más de 30 días debe aprobarla un responsable…` |

---

## 🔬 Los seis pilares de extracción

### Pilar 1 — Contratos
Firma completa de cada método (nombre, parámetros tipados, retorno). El agente sabe qué devuelve sin
abrir el fichero.

**Rutas HTTP.** El mismo paso emite un contrato `ROUTES:` por fichero con los endpoints **en orden de
declaración y con su línea**: `router.post('/x')` de Express/Fastify y `@Post('x')` de NestJS. El
orden importa: en Express una ruta literal declarada después de una con parámetro nunca se alcanza, y
ese dato solo estaba en el fichero.

### Pilar 2 — Dependencias
Inyecciones del constructor de cada clase. El agente sabe qué depende de qué sin leer el constructor.

> **`Dependencias: 0` no siempre es un fallo.** Este pilar extrae inyección por constructor. Un
> proyecto de funciones de módulo con imports ES (React, Node sin DI) no inyecta nada, y cero es la
> respuesta correcta: la relación entre ficheros la da el grafo (`architecture`).

### Pilar 3 — Salud / deuda
Líneas y métodos por fichero. Marca los **servicios de más de 500 líneas** como alto impacto, para que
el agente los trate con más cuidado.

### Pilar 4 — Impacto en DB
Emite el **esquema** (`DB_SCHEMA`) y las **escrituras** (`DB_IMPACT`).

El esquema sale del DDL del proyecto (`CREATE TABLE`, migraciones) con columnas, tipos, PRIMARY KEY
(compuesta incluida) y FKs: lo que un agente no puede deducir sin abrir el fichero.

Las escrituras relacionan método → tabla → columnas por dos caminos:

- **ORM**: `@Entity`, `.update()`, `.save()`, `.set({…})`, `createQueryBuilder()`, los equivalentes de
  Mongoose (`updateOne`, `findOneAndUpdate`, `bulkWrite`…) y Eloquent/Doctrine.
- **SQL directo**: `INSERT INTO` / `UPDATE` / `DELETE FROM` dentro del cuerpo, con la tabla sacada del
  propio SQL. Cubre `better-sqlite3`, `pg`, `mysql2`, PDO y compañía.

> Sin el camino SQL, el pilar salía a **cero** en todo proyecto sin ORM: un repository importa su
> propio `./db.js`, no el driver. Un proyecto React + better-sqlite3 pasó de 0 a 15 chunks.

### Pilar 5 — Convenciones
Al final del sync, el LLM analiza una muestra de ficheros representativos y emite **un chunk
`conventions` por proyecto** con el **estándar real** del proyecto, marcado CUMPLE/VIOLA por regla. En
NestJS emite 14 campos, empezando por el **PROPOSITO** (qué es el proyecto y para quién, deducido al
indexarlo): idioma de variables/métodos, **ARQUITECTURA_CAPAS** (Controller → Service →
Repository: dónde se arman las consultas), **TIPADO** (`any`/`unknown`?), **VALIDACION** (DTOs +
class-validator frente a body crudo), **ENUMS**, DTOs, **SWAGGER**, **MANEJO_ERRORES**, interfaces,
código **SHARED**, naming de clases/ficheros e inyección. Se inyecta primero en cada respuesta para que
el agente conozca el estándar y la deuda antes de escribir código.

**El presupuesto es grande a propósito.** Los modelos no obedecen la regla de brevedad del prompt:
devuelven 10-35 identificadores por campo aunque se les pidan 3. Si eso agota el tope, los campos
restantes **no se escriben** y el chunk sale con 1 campo: roto pero con aspecto de válido. Por eso el
reintento pide una respuesta grande y el recorte a 3 ejemplos por campo se hace **después**. Si aun así
falla, el sync **lo dice** y continúa; las convenciones se pueden rehacer sin reindexar:

```bash
cd <proyecto> && index_project.py --conventions-only
```

### Pilar 6 — Reglas de negocio
Lee los documentos Markdown de la carpeta **`docs/`** del proyecto (solo esa) que parecen lógica de
negocio: por su nombre (`business`, `rules`, `requisitos`, `prd`, `policy`, `dominio`…) o por su
contenido (reglas, requisitos, políticas, criterios de aceptación, "debe"/"nunca"…). Las guías
técnicas (README, CHANGELOG, INSTALL, CONTRIBUTING…) se saltan, y si ningún documento encaja el pilar
simplemente se salta. Un `B-LOGIC.md` en la raíz se sigue leyendo. Cada sección `##/###/####` se
convierte en un chunk `business_rule` con su ruta de títulos: `BUSINESS_RULE: [h1 > h2 > h3]`.

**Tres formas de consultarlas:**

| Modo | Cuándo | Cómo |
|---|---|---|
| **Explícito** (`intent=business`) | Necesitas las reglas de un tema | `search_novus_knowledge("business rule for fees", type_filter="business_rule")` |
| **Auto-inject** | Pediste `architecture/tables/deps/gaps` | El MCP busca chunks `business_rule` en paralelo y los añade al final |
| **Auto-detect** | Tu consulta contiene `regla`, `fórmula`, `PRD`, `comisión`… | El MCP enruta solo a `type_filter=business_rule` |

> **Por qué dos consultas en el auto-inject:** la consulta del agente suele venir en inglés técnico
> (`"architecture of consumables flow"`) y los documentos pueden estar en otro idioma. Una sola
> búsqueda vectorial deja fuera secciones clave, así que el MCP busca también con una variante
> traducida, une por `path::títulos` y filtra por distancia.

---

## 🚀 Pipeline de indexado (`index_project.py`)

```
pack nativo (`novus_pack.pack_files`) → lista de ficheros en memoria
  → (solo compatibilidad interna) repomix-output.xml → parseo de las etiquetas <file>
  → should_ignore? (node_modules, dist, .spec.ts, vendor, test/, …)
  → resumen corto del LLM por fichero (intent + convenciones observadas)
  → chunks AST con tree-sitter
  → Pilar 1: extract_contracts()
  → Pilar 2: extract_dependencies()
  → Pilar 3: extract_health()
  → Pilar 4: extract_db_impact()
  → embeddings con el modelo resuelto (p. ej. gemini-embedding-2 3072d, nomic-embed-text 768d, bge-m3 1024d o text-embedding-3-small 1536d)
  → upsert en LanceDB por path + proyecto
  → Pilar 5: index_conventions() — un chunk por proyecto
  → Pilar 6: index_business_rules() — documentos de reglas de negocio en docs/
  → AUTO-PATCH: indexa los ficheros del disco que el pack no trajo
  → índice full-text regenerado
```

`novus-rag sync` necesita un LLM y embeddings (configurados con `novus-rag init`); si falta alguno se detiene antes de indexar y dice cuál es. Añade un proveedor y ejecuta `sync` otra vez.

**Modo parche**: `python index_project.py src/auth.service.ts` indexa solo ese fichero.

**Sync completo**: `python index_project.py` sustituye los vectores del proyecto en esa rama (el
índice anterior se conserva hasta que el nuevo está completo), genera las convenciones y parchea los
ficheros que falten.

**READY y luego COMPLETE**: los chunks estructurales se escriben primero con un vector provisional,
así que el índice se puede usar al momento (símbolos, rutas, tablas, FTS); los embeddings reales, los
resúmenes y el grafo llegan después, y `novus-rag status` muestra la cobertura semántica hasta el 100 %.

> Cambiar de modelo de embeddings NO obliga a borrar nada: la base, los hashes y las cachés se
> **separan por modelo**, usando el último segmento del nombre del modelo resuelto, así que p. ej.
> las bases de `gemini-embedding-2` (`~/.novus_rag_db_gemini-embedding-2`), `nomic-embed-text`
> (`~/.novus_rag_db_nomic-embed-text`) y `bge-m3` (`~/.novus_rag_db_bge-m3`) conviven; solo el
> histórico `text-embedding-3-small` conserva la ruta sin sufijo `~/.novus_rag_db`, con los hashes
> en `~/.novus_rag_hashes_<slug>.json` (`~/.novus_rag_hashes.json` para ese modelo histórico).
> Cada una se llena con `novus-rag sync`, y borrar una es siempre una decisión explícita.

---

## 🎨 Detección de stack determinista

`novus_pack.py` / `index_project.py` leen los manifiestos del proyecto (`go.mod`, `package.json`,
`composer.json`, `krakend.*`, `requirements.txt`, `pyproject.toml`, …) en vez de adivinar por
carpetas (qué significa cada nivel de soporte: [STACKS.md](STACKS.md)):

| Stack | Marcador |
|---|---|
| **KrakenD / API Gateway** | `krakend-flexible-config.tmpl`, `krakend.tmpl`, `krakend.json` o `krakend.yaml` |
| **Monorepo (apps/packages)** | `pnpm-workspace.yaml` / `turbo.json` / `nx.json` / `lerna.json` o `apps/` + `packages/`; también directorios `backend/`, `frontend/` o `api/` |
| Laravel | `composer.json` (+ `app/` y `routes/`) |
| Symfony | `composer.json` + `src/`, `config/` y `templates/` |
| NestJS | `@nestjs/core` (o `nest-cli.json` / `nestjs.json`) |
| Next.js Pages Router (`nextjs`) | `next` (o `next.config.js` / `.mjs` / `.ts`) sin `layout` ni `page` en `app/` o `src/app/` |
| Next.js App Router (`nextjs-app`) | Mismos marcadores de Next.js más un archivo `layout` o `page` en `app/` o `src/app/` |
| Remix | `@remix-run/{dev,node,react,serve}` |
| **React Router 7** | `@react-router/{dev,node,serve}` |
| Nuxt | `nuxt` |
| SvelteKit | `@sveltejs/kit` |
| Angular | `@angular/core` (o `angular.json`) |
| Vue | `vue` (sin nuxt) |
| Svelte | `svelte` (sin sveltekit) |
| React (Vite/CRA) | `react` o `react-dom` (sin remix/next/react-router) |
| Express / Fastify / Node | `express` / `fastify` / fallback |
| **Gin (Go)** | `go.mod` con `github.com/gin-gonic/gin` |
| Django | `requirements.txt` / `pyproject.toml` con `django` |
| **Python / FastAPI / Flask (genérico)** | `requirements.txt` / `pyproject.toml` (FastAPI y Flask comparten el extractor `python` genérico; `setup.py` / `setup.cfg` también marcan el pack) |
| Genérico | sin manifiesto ni marcador de framework reconocible |

**Orden por especificidad**: un proyecto Next también tiene `react`, pero Next es más específico.
NestJS antes que Express, Nuxt antes que Vue, SvelteKit antes que Svelte. Gin (`go.mod` +
`github.com/gin-gonic/gin`) se comprueba antes que los stacks JS/Python, y Django antes que Python
genérico. El monorepo se evalúa primero: su `package.json` raíz no tiene marcador de framework,
solo workspaces.

---

## Resolución de tareas sin LLM (`task_resolver.py`)

`analyze_implementation_task` resuelve la tarea contra el índice **antes** de llamar a ningún LLM
(menos de 1 s por tarea), cargando por proyecto (rama más reciente) firmas, rutas,
`DB_IMPACT`/`DB_READ`, `DB_SCHEMA`, `CROSS_CALL`, `TESTS:`, constructores e identidad declarada:

1. **Términos**: las palabras de la tarea + un vocabulario español→inglés de software (de la lengua,
   no de un proyecto) + formas conjugadas/plurales. **La jerga de cada proyecto** se aprende de su
   índice al consultar (si "Power Ups" solo vive en textos, su nombre en el código sale de las rutas de
   esos ficheros). La coincidencia es **insensible a acentos**: `transacción` en la tarea encuentra
   código que escribe `transacción`, sin entrada de glosario por palabra. Un rótulo de UI que vive
   en un solo componente («Sincronizando 1 transacción...») también da alias, y un candidato cuyo
   nombre o ruta contiene ese alias gana sobre una mención puntual con más peso. Las enumeraciones
   ("A, B, C y D") son un solo concepto.
2. **Puntuación**: nombre y ruta del símbolo, y el **contenido** de cada chunk ponderado por rareza
   (IDF); los verbos genéricos pesan menos; gana quien cubre más conceptos; un DTO que encaja arrastra
   al método que lo recibe.
3. **Proyecto**: por evidencia + identidad declarada (`package.json`, títulos de Swagger, `main.ts`) +
   el sitio que nombra la tarea ("en el monolito", "desde el módulo X"). Las clases nombradas en la
   tarea mandan; las piezas de framework por su función (scheduler, registro de policies, middleware,
   global scopes); del front al handler por la ruta que llama; cadenas de eventos emisor ↔ listeners.
4. **Secciones literales**: glosario, proyectos a tocar, esquema actual, código/config/infra, mapa de
   propagación (llamadores → ruta → otros proyectos, tablas y quién más las toca, llamadas salientes,
   constructor, tests, eventos y su registro, observers, componentes usados, quién LEE cada tabla),
   tarea frente a código, cuerpos literales y reglas por mayoría (por framework).
5. **Comparación**: si la tarea nombra dos proyectos y pide comparar, cada lado vuelve por separado,
   más lo que no existe en uno de ellos, sin plan de implementación.

`review_change` usa el mismo módulo para revisar ficheros editados.
