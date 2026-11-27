[← Volver al README](../README.md)

# 🧠 Tools del MCP

Las 5 herramientas del servidor (`analyze_feature`, `search_novus_knowledge`, `list_indexed_projects`, `verify_file`, `novus_contract`), sus modos de respuesta, el catálogo de intents y los tests que los defienden.

## 🧠 Motor RAG MCP (`novus_mcp.py`)

### `analyze_feature(feature_name, projects=None)` — macro paralela (V11.9.42+)

Tool default para tareas de feature completa. Ejecuta 7 subqueries en paralelo
con `asyncio.gather` y devuelve un reporte unificado con las secciones que un
agente típicamente necesita antes de implementar.

| Parámetro | Valores válidos | Descripción |
|---|---|---|
| `feature_name` | string | Nombre del dominio, clase principal o flujo. Ej: `"inventario"`, `"InventoryService"`, `"credit purchase flow"`, `"password reset"`. |
| `projects` | `None` · `["proj"]` | Omitido → cwd. 1 nombre → ese proyecto. ≥2 nombres NO soportado todavía (la macro corre sobre 1 proyecto a la vez para no explotar costo×N). |

**Devuelve 7 secciones en orden:**

| Sección | Origen interno | Qué trae |
|---|---|---|
| 🧠 `BUSINESS RULES` | subquery `intent=business` | Texto exacto de B-LOGIC.md sobre el tema |
| 📐 `CONVENTIONS` | subquery `intent=conventions` | Patrones del proyecto (naming, capas, inyección, errores) |
| 🕸️ `ARCHITECTURE` | subquery `intent=architecture` | Comunidades del grafo, matriz técnica, flujo end-to-end |
| 🔗 `DEPENDENCIES` | subquery `intent=deps` | Qué inyecta cada service relacionado en su constructor |
| 📦 `SNIPPETS` | subquery `intent=snippets` | El método core: firma real del índice + `[CUERPO LITERAL → path:line]`. El código va aparte, en 📎 `CUERPOS LITERALES`, byte a byte desde el índice — el summarizer no redacta cuerpos (ver V11.9.49–V11.9.58) |
| 🗄️ `TABLAS DB Y ESQUEMA` | subquery `intent=tables` | Tablas con columnas, tipos, PK (compuesta incluida), FKs y qué método escribe cada una |
| 🔍 `ARCHIVOS Y RUTAS` | subquery `intent=urls` | Dónde vive cada pieza y los endpoints HTTP implicados |

> Las dos últimas se añadieron tras ver trabajar a un agente real: con las
> otras cinco en la mano seguía haciendo `grep` del esquema y `sed` del
> fichero de rutas. El índice sí los tenía — la macro no los pedía. Cuestan
> 2 subqueries más (7 en paralelo, ~35s en vez de ~20s).

Secciones que devuelven `NO_DATA` se omiten en silencio. Cada subquery preserva
su intent estricto y reglas anti-alucinación (P2.19) — no se mezclan secciones
en un super-prompt.

**El silencio es para la sección vacía, no para la que contesta otra cosa.** La
cabecera lleva la **rama y la fecha del índice** que se consultó, y declara
arriba —y una vez— si una palabra clave de la propia feature tiene **cero
coincidencias** en él:

```
🎯 [ANALYZE_FEATURE V11.9.60 | project=notes-app | rama=main | indexed=2026-11-02 | feature='note templates' | sections=6/7 | dt=32.0s]
⚠️ Sin coincidencias para 'templates' en el índice (notes-app::main, 577 chunks): ni fichero, ni símbolo, ni tabla.
   Lo que sigue es el contexto más cercano, NO la feature pedida. Antes de
   planificar sobre esto: comprobá que el código exista en la rama indexada
   (git branch / list_indexed_projects) y re-indexá si vive en otra.
```

**Si no hay NADA, el RAG no deja al agente en el aire.** Cuando las subqueries
vienen vacías (y también en el camino single), la respuesta incluye los vecinos
más cercanos del índice por similitud vectorial:

```
🧭 LO MÁS CERCANO QUE SÍ ESTÁ INDEXADO (por similitud, no es una respuesta):
  archivos:    src/client/components/TagPicker.tsx, src/server/tags.repo.ts, …
  símbolos:    setTagsForNote, deleteTag, updateTag, …
  comunidades: 3, 6

  Reformulá con uno de esos nombres en vez de abrir ficheros. Ej:
    search_novus_knowledge("architecture of setTagsForNote", projects=["notes-app"])
```

El porqué: el contrato le prohíbe al agente caer al filesystem, así que un
vacío sin pista lo deja sin movimiento legal — y en la práctica abre `cat`.
Con los vecinos, el movimiento barato vuelve a ser otra query. Cuesta un
embedding, no una llamada al LLM.

**Cuándo usar `analyze_feature` vs `search_novus_knowledge`:**

| Caso | Tool correcta | Por qué |
|---|---|---|
| "Implementá una nueva regla en el flujo de X" | `analyze_feature("X")` | Toca ≥2 secciones; 1 call vs 5 |
| "Mostrame el snippet del método Y" | `search_novus_knowledge("snippet of Y")` | 1 sola sección |
| "Qué tablas escribe Z" | `search_novus_knowledge("tables of Z")` | 1 sola sección |
| "Audita el módulo de pagos" | `analyze_feature("payments")` | Necesita business + arch + deps |
| "Refactor del OrderService" | `analyze_feature("OrderService")` | Necesita conventions + arch + snippet |

**Benchmark V11.9.42 (prompt idéntico × 4 corridas sobre el mismo proyecto):**

| Métrica | Pipeline serial viejo (5 calls) | `analyze_feature` (1 call) | Δ |
|---|---|---|---|
| Wall-clock | 110s | 70s | **-36%** |
| Tool calls MCP | 5 | 1 | **-80%** |
| Costo MCP Haiku | $0.043 | $0.046 | +7% (paridad) |
| Costo agente cliente | ~$0.017 | ~$0.014 | -17% (menos round-trips) |
| Duplicación B-LOGIC | ~280 líneas | 0 | ✅ Fix #2 |
| Calidad subjetiva del agente | "5 calls, cero gaps" | "1 call, cero gaps, cero Ronda 2, cero filesystem" | ≥ baseline |

Internamente la macro:

1. Lanza las 7 subqueries vía `_search_novus_knowledge_inner` con `asyncio.gather`
2. Pasa `suppress_auto_inject_business=True` a las subqueries de architecture/deps
   para evitar duplicar B-LOGIC (ya viene en su propia sección)
3. Construye templates de query enriquecidos con keywords obligatorias para
   forzar el intent correcto (ej. `"who injects in {f} depends on constructor"`
   evita colisión con intent=conventions)
4. Strippea el header del MCP de cada subquery y emite UN solo header global

```python
# Llamada típica desde el agente
analyze_feature(feature_name="inventario")

# Header de la respuesta
🎯 [ANALYZE_FEATURE V11.9.43 | project=orders-api |
    feature='consumibles' | sections=7/7 | dt=35.0s]
⚙️ 7 subqueries en paralelo (business + conventions + architecture + deps + snippets + tables + urls).
```

### `analyze_implementation_task(task, projects=None)` — de la tarea real al plan de cambio (V11.9.125)

Recibe el texto del ticket tal cual. Devuelve, en este orden:

| Sección | Qué trae |
|---|---|
| 🧭 Dónde vive cada concepto | término de la tarea → identificadores reales con `ruta:línea`, rutas HTTP y tablas con su modelo (tienda→`store`; la jerga del proyecto, como power up→`consumable`, se aprende de su índice) |
| 🎯 Proyectos a tocar | principal / afectado / débil / sin evidencia, con su identidad declarada y su rol por evidencia |
| 🗄️ Esquema actual | columnas reales de las tablas de la tarea; avisa si la tabla está en varios proyectos |
| ⚙️ ¿Código, configuración o infra? | por pieza (postgres, redis, cognito, s3, cookie, logs, cloudfront…) y por proyecto |
| 🔁 Mapa de propagación | llamadores (anclados a la clase si el nombre es ambiguo), ruta expuesta, quién la llama en el front del mismo proyecto y en otros (o vía gateway), tablas y quién más las escribe y las **lee**, eventos (emisor, listeners, orden y registro), observers, componentes usados, llamadas salientes, dependencias del constructor, tests |
| 📌 Tarea vs código | porcentajes y plazos de la tarea frente a las líneas actuales |
| 📄 Cuerpos literales | los métodos a modificar, del índice |
| 📏 Reglas por mayoría | tipado, logging, capas, errores, DTOs, idioma — medidos sobre todo el proyecto y propios del framework (NestJS, Symfony, Laravel) |
| 🗺️ Plan de 9 puntos | símbolo principal, archivos, convenciones, impacto, tests, pasos en orden |

```python
analyze_implementation_task(
    "Aplicar un 25% de descuento a los pedidos de clientes frecuentes durante 24 h",
    projects=["orders-api", "orders-cache-api", "admin-cms-api"])
```

Evaluación con tus propias tareas reales: `test/eval_casos_locales.py` (lee `~/.novus/casos_reales.json`,
fuera del repo) o `novus-rag eval`.

#### Modo comparación
Si la tarea nombra dos proyectos indexados y pide comparar ("cómo se hacía antes en `legacy-payments`
frente a cómo se procesa ahora en `payments-service`"), la respuesta es una comparación por
proyecto: candidatos, endpoints, tablas y cuerpos literales de cada lado, y los conceptos **sin rastro**
en uno de ellos. No incluye plan de implementación.

### `review_change(paths, project=None)` — revisión antes de subir (V11.9.125)

Lee los ficheros editados y devuelve hallazgos con `ruta:línea`: `any` donde el proyecto tipa
fuerte, nombres en español, queries fuera del repository, acceso a datos en el controller, DTO sin
`@Is*`, `console.*` donde manda el logger, **llamadores** del código cambiado que no se editaron y
**tests** del fichero sin actualizar. Las reglas salen de la mayoría del proyecto, no de un ejemplo.

### `search_novus_knowledge(query, type_filter="auto", projects=None)`

| Parámetro | Valores válidos | Descripción |
|---|---|---|
| `query` | string | Búsqueda en inglés con nombres de clase/método exactos (PascalCase). Debe contener una keyword del catálogo de intents. |
| `type_filter` | `auto` · `all` · `architecture` · `summary` · `code` · `contract` · `dependencies` · `health` · `db_impact` · `conventions` · `business_rule` · `flow` · `error_path` · `cross_call` | Fuerza el tipo de chunk. `auto` (default) detecta por keywords. `all` / omitido = sin filtro. |
| `projects` | `None` · `[]` · `["proj"]` · `["A","B","C"]` | Omitido/vacío → single del cwd. 1 nombre → single explícito (rama auto-resuelta). ≥2 nombres → multi en MAPA (N singles paralelos). Usa `list_indexed_projects()` para nombres exactos. |

### Modos de respuesta

| Modo | Cuándo | Contenido | Tamaño típico |
|---|---|---|---|
| **SINGLE (intent estricto)** | `projects=None` / `[]` / `["uno"]` con **keyword** en query | SOLO la sección pedida (snippet / architecture / urls / tables / deps / conventions / gaps / business_rule) | 1.5–2.5 KB |
| **SINGLE (sin keyword)** | query sin keyword | **REJECT** en 0.00s — no llama al RAG. Devuelve catálogo de intents | 1 KB (error educativo) |
| **MULTI (MAPA)** | `projects=["A","B",...]` | Bloque por proyecto: comunidades + URLs + matriz + **🗄️ TABLAS DB (siempre)** + **🌉 CROSS-PROJECT CALLS**. **SIN snippets. SIN GAPS** (salvo keyword `gaps`/`missing`). | ~7 KB/bloque (max_tokens 2000) |

> **Modo compacto por intent (V11.9.107):** en multi, si la query trae un intent
> compacto (`snippets`/`deps`/`urls`/`tables`/`gaps`), cada bloque devuelve SOLO
> esa sección (con cuerpos si es snippets) en vez del MAPA: el header lo declara
> con `mode=intent=<X>`. Sin intent → MAPA (sin cuerpos).

### 🎯 Catálogo de intents — una query = una intención

Toda query single DEBE incluir una de estas keywords (inglés). Si no, el MCP rechaza con error explícito:

| Intent | Keywords | Devuelve |
|---|---|---|
| `architecture` | `architecture`, `flow`, `communities`, `modules`, `how connects`, `how works`, `map`, `analyze` | COMUNIDADES + MATRIZ TÉCNICA |
| `snippets` | `snippet`, `snippets`, `code of`, `body of`, `show me`, `implementation of`, `source of` | Código real con `# Reason:` |
| `urls` | `paths`, `files`, `urls`, `where is`, `location`, `routes` | Lista de rutas/archivos |
| `tables` | `table`, `tables`, `db`, `database`, `mongo`, `schema`, `collection`, `persistence` | Tablas DB (regla 13: prohibido inventar) |
| `deps` | `deps`, `dependencies`, `injection`, `depends on`, `constructor of`, `who injects` | `X depends on [Y, Z]` de chunks DEPS |
| `conventions` | `conventions`, `naming`, `stack`, `language`, `decorators` | CONVENTIONS del proyecto |
| `gaps` | `gaps`, `missing`, `incomplete`, `what's missing` | Faltantes detectados con sugerencias |
| `business` | `business rule`, `regla de negocio`, `requisito`, `prd`, `fórmula`, `business logic` | Sección exacta de B-LOGIC.md (fast-path sin summarizer) |

**Multi-proyecto está exento del intent estricto** — sin intent devuelve MAPA;
con intent compacto, esa sección por proyecto (V11.9.107). Para ver código de un
proyecto específico tras un multi, el agente lanza un single enfocado.

**Patrón recomendado**: una query = una intención. En lugar de pedir "schema + DTO + controller" en una sola query, hacer 3 queries `snippet of X` (cada una ~2 KB). El cliente no se satura.

### Cache automático en Engram

Toda respuesta (multi y single) se guarda en Engram con un tag estable:

- Multi: `#multi-arch-<projs ordenados>-type-<filter>-q-<hash>-v-<version>`
- Single: `#single-<proj>-<intent>-<type_filter>-<q_hash>-v-<version>`

En la siguiente llamada con la misma key, el MCP devuelve la respuesta cacheada en ~0.3s sin tocar el RAG. El agente también puede recuperarla manualmente vía `mem_search` + `mem_get_observation`. Si Engram falla o no responde (timeout 10s), el MCP funciona igual sin caché.

---

## 🧪 Tests

Los tests viven en `test/` y ninguno necesita red ni toca el índice. El único lento es `test_multi_project.py` (consulta proyectos reales y llama al summarizer): ~2 min con el summarizer rápido de la ruta pagada, y puede pasar de 10 min con la ruta free (el presupuesto de query por defecto sube a 150s y las queries anchas lo usan). Todos se corren
con el python del venv:

```bash
cd ~/NOVUS-STACK
for t in test_repomix_contract test_freshness_branch test_verify_tsconfig \
         test_contradicciones test_embed_cache test_chunk_integrity \
         test_mcp_health; do \
  ./venv_v9/bin/python test/$t.py; done
./venv_v9/bin/python test/test_multi_project.py   # ~2 min, gasta tokens
```

| Suite | Qué defiende | Cuándo es obligatorio |
|---|---|---|
| `test_repomix_contract.py` | Que el XML de repomix se parsee **byte a byte** igual que el disco, y que los `path:line` no se desplacen. Corre el repomix instalado contra 6 fixtures hechos para romper el formato. | **Antes de cada subida de versión de repomix.** Encontró un bug real: un fichero que contenía el literal `</file>` se indexaba truncado en silencio. |
| `test_freshness_branch.py` | Los 13 estados de frescura, sobre repos git de verdad (`git init`, commits, merges): editar sin commitear, `checkout --`, merge, commit local, otra rama, índice viejo sin `commit_sha`, sin git, y los fast-path. | Al tocar `_validate_answer_files`, `_rama_se_movio` o el flujo de ramas. |
| `test_contradicciones.py` | Que una respuesta no se contradiga a sí misma: avisos de "sin coincidencias" que no son huecos reales, y prosa que declara ausente lo que el índice sí tiene (y la propia respuesta muestra más abajo). Incluye el corte de los bloques literales (que se tragaba la prosa de después), las firmas recortadas que parecen enteras y el orden del rescate de cuerpos, que es presupuesto. | Al tocar `analyze_feature`, el aviso de keywords o los bloques literales. |
| `test_verify_tsconfig.py` | Que `verify_file` no mienta **en ninguna de las dos direcciones**: ni errores inventados (ESM, alias `paths`, el paquete broma `tsc`) ni errores que se escapan. Incluye integración con el `tsc` real. | Al tocar cualquier verificador. |
| `test_embed_cache.py` | Que el cache de embeddings no se cargue ni se reescriba entero (fue el cuello de botella: un JSON de 5,8 GB) y que lo viejo de cada proyecto se purgue al reindexarlo, sin tocar el de los demás. | Al tocar `EmbeddingCache` o la purga. |
| `test_chunk_integrity.py` | Que ningún chunk quede cortado a mitad de línea o de método. | Al tocar el chunkeado del indexador. |
| `test_conventions_relleno.py` | Que la plantilla del prompt no pase por respuesta: el portón cuenta campos **rellenos**, los vacíos salen `NO_DATA`, y el detector de castellano reconoce 10 identificadores españoles sin dar **ni un** falso positivo en 44 ingleses (es lo que evita que el veredicto se vaya al otro extremo). El caso [1] es el chunk real que el RAG servía. | Al tocar el Pilar 5, las plantillas por stack o `_es_castellano`. |
| `test_cache_version.py` | Que la frescura no se juzgue con un `commit_sha` viejo: que el caché de filas se tire cuando cambia la versión del dataset LanceDB, y que `resellar_rama()` selle la **rama entera** sin filtrar por `path`. Es el par del bug que bloqueaba el RAG tras cada commit. | Al tocar `_get_table`, `_lancedb_cache` o el sellado del indexador. |
| `test_mcp_health.py` | Salud estructural del servidor: ningún nombre top-level definido dos veces, entre otras. | Siempre: es el más barato. |
| `test_multi_project.py` | El contrato multi-proyecto: un bloque por proyecto, cero scope mezclado, cada uno con su rama. | Al tocar la resolución de proyecto/rama o el reparto del wrapper. |

## 📊 Resultado típico de indexación

```
💎 ESTRUCTURA CONSOLIDADA: PROJECT NAME
  🕸️  Comunidades Arquitectónicas : 53 (406 chunks)
  📝  Intents (Headers Semánticos) : 223
  📦  Bloques Lógicos (AST Chunks) : 654
  🔏  Contratos (Firmas + Retornos): 445
  💉  Dependencias (Inyecciones)   : 59
  🩺  Salud / Deuda Técnica        : 244
  🗄️  Impacto DB (Escrituras)      : 25
  🌉  Cross-Project Calls (HTTP)   : 14
  🧠  Business Rules (B-LOGIC.md)  : 60
  🚀  TOTAL VECTORES EN RAG        : 2057
```

---
