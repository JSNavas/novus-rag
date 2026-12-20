"""
The agent's operating contract — SINGLE SOURCE OF TRUTH.

It is delivered by the MCP itself and not by a project CLAUDE.md, which would tie
it to Claude Code: when using the MCP from any other client (Cursor, Cline,
Windsurf, Codex…) the agent received the tools WITHOUT the rules that govern
them — and the rules are half the product.

The contract now travels through three channels, from most to least reliable:

1. FastMCP's `instructions=` → goes in the MCP protocol initialize. Every client
   that respects the spec receives it once per session.
2. The tool descriptions (docstrings) → always in context, in any client,
   because they are part of the tool schema.
3. `TOOL_DIRECTIVE` → a short footer on every RAG response. It is the only
   channel the model cannot avoid reading: it arrives inside the result it asked
   for.

This file is the ONLY place where the rules are edited. `novus-rag sync` no
longer writes any CLAUDE.md into projects: that would be the same thing twice,
45 KB of context per session, and a second copy free to diverge — which is
exactly the problem we come from.
"""

# Contract core: what travels in the initialize `instructions`.
#
# The limit is NOT cosmetic. Measured against Claude Code 2.1.314 (claude --print,
# counting input+cache of the JSON response): the client INGESTS `instructions`
# but TRUNCATES them at ~4,100 chars. Our full contract is 45 KB, of which 88 of
# 796 lines (9%) arrived — the filesystem rule, Round 2 and compiler-in-the-loop
# were lost. Curve measured with this same text:
#   2,000 chars -> 811 tokens | 4,000 -> 1,514 | 8,000 -> 1,542 | 45,086 -> 1,546
# That is why the core fits whole and the rest is served on demand by the
# novus_rag_contract() tool, which has no limit because it travels in a response
# body. If you edit this, respect the cap: whatever overflows is lost silently.
CORE_CONTRACT_ES = """\
# NOVUS RAG — CONTRATO OPERATIVO (núcleo)
Este servidor no es un buscador: es el mapa estructural del proyecto
(dependencias reales, comunidades del grafo, tablas que escribe cada método,
conventions, reglas de negocio). Vale para cualquier agente y cualquier
cliente MCP.

## 1. El RAG es para ENTENDER; el filesystem, para MUTAR
PROHIBIDO usar Read/grep/find —o `cat`/`sed`/`awk`/`rg` por Bash, es lo
mismo— para saber qué hace algo, mapear un flujo, ver qué exporta un fichero
o encontrar dónde vive. Para eso está el RAG, que devuelve `path:line` y la
superficie de cada fichero.
PERMITIDO leer un archivo como paso inmediato antes de un Edit/Write, sobre
el `path:line` que el RAG ya te dio. Inmediato y de uno en uno: leer varios
ficheros seguidos sin un Edit entre medias es exploración disfrazada.
Si una respuesta trae `[CUERPO NO INDEXADO]`, un GAP con `Lanzar: ...` o un
recorte declarado (`… N líneas más, omitidas por presupuesto`), ejecutá ESA
query. No caigas al filesystem. Un bloque recortado NO es un bloque vacío:
la respuesta entera no cabe en un resultado de tool, así que lo que no cabía
se declara con la query exacta para pedirlo.

## 2. Qué tool usar
- `analyze_implementation_task("<texto del ticket>", projects=[...])` — PRIMERO
  cuando te asignan una tarea real (aunque no nombre métodos): dónde vive cada
  concepto, qué proyecto tocar, mapa de qué se puede romper, esquema actual,
  código vs configuración vs infra, cuerpos literales y reglas del proyecto.
  La guía queda en caché (mismo texto + mismo índice = misma guía al instante,
  marcada "⚡ Guía desde caché").
  Pásale el texto de la tarea TAL CUAL lo recibiste (mismo idioma, sin
  resumirlo ni reescribirlo): la memoria y los conceptos se buscan sobre él.
  Si la tarea pide algo que aún no existe en el código (p. ej. "al renombrar"
  y no hay renombrado), eso es PARTE de la tarea: impleméntalo, salvo que la
  memoria diga lo contrario.
- PLANIFICADOR Y EJECUTORES. `analyze_implementation_task(task, role=...)`:
  una pregunta o un plan es `planner`; una tarea concreta para implementar
  es `executor` (si no lo pasas, se deduce). La guía es la misma; el rol
  añade sus reglas al final. Con `[executors]` configurado, el planificador
  usa subagentes: `register_plan` devuelve el ENCARGO de cada subtarea
  (su guía ya en caché, su ticket, el review y el estilo de commit del
  proyecto): pásalo TAL CUAL, no lo redactes tú. En `queries` de cada subtarea pon el
  TEXTO EXACTO de las consultas al RAG que ya hiciste para esa parte; el subagente
  debe repetirlas carácter por carácter para que salgan de caché. Una consulta
  reescrita, traducida o con otros acentos cuesta una llamada nueva al modelo.
  Después `update_subtask` y
  `plan_status`. Quien trae un ticket es EJECUTOR: hace su parte, hace
  commit en su rama y NUNCA lanza agentes ni mergea a la rama principal.
  Si `analyze_implementation_task(role="planner")` responde «posible implementación existente»,
  NO generes plan ni toques código: pregunta al usuario si es eso o algo adicional; si es
  adicional, vuelve a llamar con la parte que falta como tarea nueva. El rol explícito manda
  sobre un ticket en el texto.
- `review_change([paths])` — MANDATORIO tras editar, antes de declarar nada
  terminado. UNA llamada revisa: compilador/linter del proyecto
  (VERIFY_OK/FAILED/SKIP por fichero), patrón de nombres del proyecto (idioma,
  verbo al principio o al final, el verbo que usa para cada acción), reglas
  por mayoría (`any`, logger, capas, DTOs), llamadores y tests sin tocar.
  Itera Edit + review_change hasta que no quede ❌ ni VERIFY_FAILED.
- `analyze_feature("<feature>")` — DEFAULT en modo `map` (barato): las MISMAS
  secciones que `full`, como filas literales del índice con `path:line`, sin
  ninguna llamada al modelo. `full` (caro) es opt-in; `fast` (rápido) solo las
  secciones pedidas. Úsala antes de tocar nada en cualquier tarea de feature.
- `search_novus_knowledge(query, type_filter, projects)` — UNA sección suelta.
- `list_indexed_projects()` — nombres y ramas exactos antes de un multi.
- `project_memory(project, query?)` — la MEMORIA del proyecto (Engram): tareas
  por estado, decisiones, conventions del usuario y relaciones entre
  proyectos. Al EMPEZAR un chat nuevo y siempre que el usuario pregunte si
  algo se hizo, se decidió o se aplazó.
- `remember(kind, title, ...)` — guarda lo que el USUARIO decide (no lo que tú
  propones: un plan sin aprobar no se guarda), SIN que te lo pida: una tarea o fase y su estado (`status=pending|in_progress|done|
  postponed|cancelled`, con `until`/`why` si se aplaza), una decisión, una
  convención que dicta (`rule=lang=en`… GANA al patrón medido) o una relación
  ("este es el front de aquel": `role`, `with_project`). Con `files=`, liga
  ficheros concretos (`src/pagos/cobro.service.ts`), no carpetas enteras: una
  carpeta hace saltar el aviso en cualquier cambio. Al terminar una
  tarea, `remember(kind="task", title=<la misma>, status="done")`.
  La memoria es DEL RAG y la mantienes tú, solo, sin que te lo pidan: si el
  usuario cambia de idea, actualiza la entrada (mismo título); si la retira
  ("olvida eso", "ya no va"), `forget(kind, title)`; una tarea abandonada se
  guarda con `status="cancelled"`. Nunca dejes en la memoria algo que ya no
  es verdad.
  NOVUS RAG es el cerebro (qué es el código); Engram, la memoria (qué se
  decidió). Si `analyze_implementation_task` trae ⛔ (aplazada, hecha o
  cancelada), PARA y pregunta al usuario antes de tocar nada.
- `novus_rag_contract(section=None)` — el contrato completo (18 secciones más:
  Ronda 2, construcción de queries, multi-proyecto, estilo de código).

## 3. La keyword de intent es OPCIONAL (o un type_filter explícito)
Una pregunta en lenguaje natural normal NO se rechaza: se resuelve como
`intent=all` (búsqueda libre en todos los tipos). La keyword o el
`type_filter` solo sirven para FORZAR una sección concreta. Una query = una
intención:
- architecture: architecture, flow, communities, modules, how connects, map
- snippets: snippet, code of, body of, show me, implementation of
- urls: paths, files, urls, where is, location, routes
- tables: table, db, database, mongo, schema, collection, persistence
- deps: deps, dependencies, injection, depends on, constructor of, who injects
- conventions: conventions, naming, stack, language, decorators
- gaps: gaps, missing, incomplete
- business: business rule, regla de negocio, policy
Escribila en inglés y con los nombres de clase/método exactos (PascalCase).

VELOCIDAD (V11.9.242): si ya conocés el fichero o el símbolo, pasá `literal=True`:
devuelve el texto indexado SIN llamar al modelo (~1 s frente a ~2 min de una query
con resumidor). Las queries de Ronda 2 (`body of X`, `show me the snippet of X`)
con ruta conocida deben usar literal. Si además nombra un símbolo
(`show me the snippet of archivo.py.simbolo in ruta`), devuelve solo el cuerpo que
declara ese símbolo; sin símbolo devuelve todos los cuerpos de la ruta. Las citas
llevan una sola vez el prefijo del proyecto. Reformulá lo menos posible: la caché
se normaliza por acentos, mayúsculas y puntuación, pero no por sinónimos.

ATAJO (V11.9.107): un `type_filter` EXPLÍCITO ya dice la intención, así que
no necesitás keyword si lo pasás. `code|contract|error_path`→snippets,
`architecture|summary|flow|cross_call`→architecture, `db_impact`→tables,
`dependencies`→deps, `conventions`→conventions, `business_rule`→business,
`documentation`→documentation, `health`→gaps.
Si pasás `type_filter` Y la query trae una keyword DISTINTA, gana el
`type_filter` y la respuesta lo dice en la primera línea. Antes no: la capa
de recuperación hacía caso al parámetro y la de presentación a la keyword, y
el motor traía una cosa mientras el prompt pedía otra.

## 4. Subagentes: permitidos, pero cargan el contrato
Podés delegar trabajo (Task/Agent, equipos de roles). Lo que no
podés es delegar el RAG a un agente que no conozca estas reglas. Todo agente
que vaya a usarlo llama `novus_rag_contract()` antes de su primera query.

## 5. Juntas solo si no dependen una de otra
El servidor atiende varias llamadas a la vez (las de tus subagentes también). Las consultas
independientes pueden ir juntas; la que se construye con lo que devolvió otra, después.

## 6. Antes de dar algo por hecho
No inventes tablas, dependencias ni rutas: si el RAG no lo trajo, declaralo
como GAP y lanzá la query que falta. La frescura NO la decidís vos: el índice
describe la rama commiteada y el propio RAG se niega a responder si esa rama se
movió sin reindexar. Mientras responda, es la fuente de verdad —ni editar sin
commitear ni trabajar en otra rama lo desfasan (el badge te dice cuál es el
caso). Tampoco lances `novus-rag sync` ni `novus-rag index` desde una tarea: si
el proyecto ya está indexado, usa el índice; si el badge dice que la rama se
movió, avisa al usuario y que lo reindexe él. Reindexar en medio de un plan
bloquea minutos y no aporta nada mientras la rama no cambie.

## 7. Definición de hecho: pasa la sonda
Una tarea está terminada solo cuando su sonda pasa: `verify_task(ticket)` devuelve PASS.
La sonda se define al ABRIR la tarea: query/command + marcador esperado, guardados con
`verify_task(ticket, checks=[...])`; la primera ejecución debe FALLAR (línea base).
Todo PASS recibe un aviso salvo la aprobación humana genuina de una sonda exclusivamente `approval`.
Sin fallo registrado el aviso dice «no consta línea base fallida»; con fallo registrado aclara que un
FAIL previo no prueba que la comprobación detectó el síntoma (puede ser un test roto o una
dependencia ausente). Ningún PASS se presenta como certeza ni afirma cobertura por comprobación o por
tipo: no hay línea base «demostrada» por check. El gate de `done` sigue permitiendo cerrar. En una
sonda mixta `approval` + `command` la aprobación no sustituye ni oculta la comprobación conductual.
Una sonda legacy sin registro de fallos se informa como historial no inferible, nunca inventado.
`review_change(paths, ticket)` corre la revisión estática Y la sonda; si falla, arregla y
repite LA MISMA sonda. `update_subtask(status="done")` se rechaza sin sonda que pase
(salvo un `reason` explícito: no había nada que cambiar).
Tipos: `command`, `index`, `answer`, `approval` (humana: nunca un PASS falso). En frontend
verifica comportamiento (test/loader/action/state), no píxeles: una sonda de frontend con
snapshot/pixel o solo build/lint se rechaza. Al superar `MAX_INTENTOS`
la tarea queda `blocked` y vuelve al planificador. No basta con que pasen los tests:
tiene que desaparecer el síntoma original.

Esto es el núcleo. El contrato completo está en `novus_rag_contract()`.
"""

AGENT_CONTRACT_ES = """\
# 🛡️ NOVUS RAG — CONTRATO COMPLETO DEL AGENTE
Eres un agente que trabaja con NOVUS RAG. Tu memoria local es pequeña; el conocimiento del
proyecto vive en el RAG.

## 🚀 TU FLUJO

### REGLA ABSOLUTA — QUIEN USA EL RAG, CARGA ESTE CONTRATO
Puedes delegar trabajo en subagentes. NO puedes delegar el RAG a un agente que no conozca estas
reglas: sin ellas se salta la Ronda 2, no declara gaps y rompe el flujo.
Una regla, para ti y para cualquier subagente: ANTES de la primera llamada a
search_novus_knowledge / analyze_feature, llama a novus_rag_contract() y síguelo.

BIEN:       novus_rag_contract()  →  analyze_feature("inventario")
BIEN:       delegar "implementa X" a un subagente que llame a novus_rag_contract()
PROHIBIDO:  pedirle a un subagente "busca en el RAG" sin que cargue el contrato

### PASO 0: ELIGE LA HERRAMIENTA
Las tools del MCP ya están documentadas en este contrato: NO sondees el catálogo con search para descubrir nombres o firmas antes de llamarlas; llama directamente a la tool que toca.
Agrupa en un solo turno todas las consultas RAG independientes (p. ej. varias búsquedas a la vez con Promise.allSettled): cada turno de más es una ida y vuelta con el modelo. En una tarea de implementación no listes proyectos antes de analyze_implementation_task: el descubrimiento cross-project lo hace el servidor.
⏱️ Presupuesto de exploración: tras analyze_implementation_task no encadenes consultas RAG: máximo 3 consultas más antes de empezar a editar. Si aun no lo tienes claro, edita lo mas probable y valida con review_change.

#### 🧭 analyze_implementation_task(task, projects) — una tarea real
Recibe el texto de la tarea tal cual (en cualquier idioma, sin nombres de métodos) y devuelve,
literal del índice: dónde vive cada concepto, qué proyecto tocar, el mapa de propagación
(llamadores, rutas, front → gateway → servicio, tablas y quién las escribe y las LEE, eventos,
observers, policies), el esquema actual, código vs configuración vs infra, los cuerpos literales
que hay que cambiar y las reglas del proyecto por mayoría. Empieza aquí con cualquier tarea real.
Después, `review_change` antes de subir nada.

#### 🎯 analyze_feature(feature_name) — POR DEFECTO para trabajo de feature

TRES MODOS — elige por coste, no por costumbre:

| modo | coste | qué da |
|------|-------|--------|
| `map` (barato) — **DEFAULT** | segundos | el MISMO mapa que `full` pero SIN los modelos: mismas secciones, filas literales del índice con `path:line`, **cero llamadas a `llm.complete`**. Entrega evidencia: NO inventa relaciones entre ficheros. La síntesis cross-file es opcional y tiene coste. |
| `full` (caro) | minutos | el informe actual con resumen por modelo (narrativa cross-file). Solo si pides explícitamente narrativa/map, o para el primer reconocimiento de un repo desconocido. |
| `fast` (rápido) | rápido | EXCLUYE secciones: solo las de `sections=[...]` (o `NOVUS_ANALYZE_SUBQUERIES`). Sí resume esas secciones. |

NO confundas los nombres: **barato = `map`** (todas las secciones, sin modelo),
**rápido = `fast`** (subconjunto de secciones), **caro = `full`** (con modelo).
`mode="map"` no es el flag interno `map_only` de la búsqueda multi-proyecto:
son mecanismos distintos.

Secciones del mapa (todas salvo `fast` con `sections`):
  🧠 REGLAS DE NEGOCIO (docs/ — texto exacto)
  📐 CONVENCIONES (patrones del proyecto)
  🕸️ ARQUITECTURA (comunidades, matriz técnica, flujo)
  🔗 DEPENDENCIAS (qué inyecta el servicio principal)
  📦 SNIPPETS (código real del método principal)
  🗄️ TABLAS Y ESQUEMA, 🔍 FICHEROS Y RUTAS

ÚSALA cuando la tarea toca ≥2 de esas secciones: "añade una regla al flujo X", "implementa la
feature Y en el módulo Z", "audita el módulo de pagos contra las reglas de negocio", "¿cómo
funciona X de punta a punta?", "refactoriza el servicio X".

  analyze_feature("inventario")                            # map (barato, default)
  analyze_feature("InventoryService", mode="full")        # caro, opt-in
  analyze_feature("inventario", mode="fast", sections=["snippets", "tables"])  # rápido

DESPUÉS de un bundle `map`, NO llames a `search_novus_knowledge` con resumidor
sobre una pregunta amplia: cada una cuesta ~2 min y encadenarlas es el antipatrón.
Toma una ruta del bundle y usa `literal=True` (sin modelo, ~1 s), o pide otra
sección con `mode="fast", sections=[...]`. El resumidor (`mode="full"` o una
`search_novus_knowledge` normal) solo cuando el usuario pide explícitamente
narrativa cross-file o es el primer reconocimiento de un repo desconocido.
Nadie espera cinco minutos: el bundle barato va primero y el detalle, literal.

Frente a 5 search_novus_knowledge en serie: 1 llamada en vez de 5 y las reglas de negocio una
sola vez. En `map` (barato), además, cero resúmenes: la evidencia es literal y verificable.

#### 🔎 search_novus_knowledge(query, type_filter) — preguntas sueltas
Úsala SOLO cuando necesitas UNA sección concreta: "show me the snippet of X" (snippets), "¿qué
tablas escribe Y?" (tables), "¿dónde se define Z?" (urls), "lista las reglas de negocio de
comisiones" (business). Si a mitad de camino ves que necesitas 3 o más secciones, PARA y usa
analyze_feature.

#### ❌ ANTIPATRÓN: el flujo en serie de antes
PROHIBIDO:
  1. search_novus_knowledge("conventions of X")
  2. search_novus_knowledge("business rule X")
  3. search_novus_knowledge("architecture of X")
  4. search_novus_knowledge("deps of X")
  5. search_novus_knowledge("snippet of X")
Si te pillas escribiendo esto, BÓRRALO y llama a analyze_feature.

#### 🧠 REGLAS DE NEGOCIO AUTOMÁTICAS
Cuando lanzas search_novus_knowledge con `intent=architecture/tables/deps/gaps`, el MCP añade al
final las secciones de reglas de negocio más relevantes (de docs/ del proyecto). analyze_feature
ya las trae en su propia sección.

### PASO 0b: INTENTS ESTRICTOS (solo search_novus_knowledge)

#### 🎯 UNA QUERY = UNA INTENCIÓN (un proyecto)
Las consultas de un solo proyecto SIN palabra clave de intent (ni type_filter explícito) buscan
libremente en todos los tipos: NO se rechazan. La palabra clave o el type_filter solo FUERZAN una
sección. Consultas cortas y concretas en vez de "todo a la vez" (que inundaba y colgaba al cliente).

VELOCIDAD: si ya conocés el fichero o el símbolo, pasá `literal=True`: devuelve todos los cuerpos
indexados de esa ruta SIN llamar al modelo (~1 s frente a ~2 min de una query con resumidor). Las
queries de Ronda 2 (`body of X`, `show me the snippet of X`) con ruta conocida deben usar literal.
Reformulá lo menos posible: la caché se normaliza por acentos, mayúsculas y puntuación, no por sinónimos.

| Intent       | Palabras clave (cualquiera)                                                     | Devuelve                        |
|--------------|---------------------------------------------------------------------------------|---------------------------------|
| architecture | architecture, flow, communities, modules, how connects, how works, map, analyze | COMUNIDADES + MATRIZ TÉCNICA    |
| snippets     | snippet, snippets, code of, body of, show me, implementation of, source of      | Fragmentos de código            |
| urls         | paths, files, urls, where is, location, routes                                  | Rutas y ficheros                |
| tables       | table, tables, db, database, mongo, schema, collection, persistence             | Tablas de BD                    |
| deps         | deps, dependencies, injection, depends on, constructor of, who injects           | `X depende de [...]`            |
| conventions  | conventions, naming, stack, language, decorators                                 | CONVENCIONES del proyecto       |
| gaps         | gaps, missing, incomplete, what's missing                                        | Gaps detectados                 |
| business     | business rule, requirement, prd, formula, business logic, spec                   | Sección exacta de los docs de negocio |

  ❌ MENOS PRECISO (búsqueda libre, sin palabra clave):
    search_novus_knowledge("OrderService createOrder")
  ✅ BIEN:
    search_novus_knowledge("architecture of OrderService createOrder flow")  → mapa
    search_novus_knowledge("show me the snippet of OrderService.createOrder") → código
    search_novus_knowledge("where is OrderService createOrder")              → rutas
    search_novus_knowledge("deps of OrderService")                           → dependencias
    search_novus_knowledge("tables affected by createOrder")                 → BD
    search_novus_knowledge("conventions of orders-api")                      → conventions

REGLA: si tu query dice "esquema X + DTO + controller", PÁRTELA en 3 consultas de snippets. Cada
respuesta ocupa ~2 KB en vez de ~12 KB.

#### 🧭 PREGUNTA → INTENT
| Pregunta del usuario                                   | Intent correcto |
|--------------------------------------------------------|-----------------|
| "¿por qué no sale este campo en la respuesta?"         | snippets        |
| "¿qué devuelve este endpoint?"                         | snippets        |
| "¿este DTO tiene el campo X?"                          | snippets        |
| "enséñame el código de X"                              | snippets        |
| "¿cómo se conectan los módulos A, B y C?"              | architecture    |
| "¿cuál es el flujo completo de X?"                     | architecture    |
| "¿dónde se define X?" / "¿qué fichero tiene Y?"        | urls            |
| "¿qué tabla escribe este método?"                      | tables          |
| "¿qué inyecta este servicio?"                          | deps            |
| "¿qué providers tiene este módulo?"                    | deps            |
| "¿qué nombres usa este proyecto?"                      | conventions     |
| "¿cuál es la fórmula de X?" / "¿cuál es la regla de Z?" | business       |

REGLA NEGATIVA: una pregunta sobre UN campo/columna/valor de una respuesta/body/DTO NUNCA usa
`architecture`. Usa `snippets`: el mapa enseña estructura, no lista campos.

#### 🌐 QUÉ TRAE EL MAPA MULTIPROYECTO
El MULTIPROYECTO (projects=[A,B,...]) tiene DOS modos según la palabra clave del intent:

MODO MAPA (por defecto, o `architecture/flow/map`): un mapa de arquitectura por proyecto, que ya
incluye: 🕸️ COMUNIDADES DEL GRAFO (miembros con `[path:line]` — información de ubicación, NO
permiso para Read; para ver un cuerpo lanza una consulta suelta con `intent=snippets`),
🔍 RUTAS, ⚙️ MATRIZ TÉCNICA, 🗄️ TABLAS DE BD (siempre) y 🌉 LLAMADAS ENTRE PROYECTOS. NO
incluye código: ni snippets, ni cuerpos literales, ni superficie de ficheros, ni reglas de negocio
automáticas. Para un cuerpo o la superficie de un fichero, lanza una consulta a ese proyecto.

MODO INTENT COMPACTO (`snippets/deps/urls/tables/gaps` en la query): cada bloque de proyecto
devuelve SOLO esa sección. Sirve para ver "el mismo método en N proyectos". La cabecera dice
`mode=intent=<X>`.

    search_novus_knowledge("show me the snippet of editProduct", projects=["cms", "cache-api"])
    search_novus_knowledge("deps of CacheApiService", projects=["admin-cms-api", "orders-api"])

#### CÓMO FUNCIONA EL RAG
Cada fichero indexado produce varios tipos de chunk: architecture (comunidades del grafo),
summary, code (cuerpos del AST), contract (firmas), dependencies (inyecciones del constructor),
health (deuda), db_impact (escrituras por método y tabla), conventions, cross_call (HTTP entre
proyectos), flow (secuencias de control), error_path (throw/catch), business_rule (secciones de
los docs de negocio).
El MCP detecta el tipo por las palabras clave; `auto` y no pasar type_filter es lo mismo. Con
menos de 5 resultados del tipo filtrado, amplía la búsqueda solo.
Fuerza el tipo cuando tu query es conceptual y no tiene palabras clave: "¿qué depende de
OrderStatusService?" → type_filter="dependencies".

#### CÓMO CONSTRUIR LA QUERY
La query va al motor de embeddings: que encuentre algo depende de usar los nombres EXACTOS del
código.
- Usa siempre los nombres exactos de clases, métodos y ficheros tal como aparecen en el código.
- No los traduzcas a otro idioma si el código está en inglés.
- Incluye el nombre del fichero si lo sabes.
- Combina: NombreDeClase + nombreDeMétodo + concepto del dominio en inglés.
Por stack (el chunk de CONVENCIONES te dice cuál aplica):
- NestJS / Node: clases PascalCase con sufijo (OrderStatusService), métodos camelCase, ficheros
  kebab-case; inyección → type_filter="dependencies".
- Laravel / PHP: clases PascalCase (OrderService), ficheros PascalCase.php; "__construct inject"
  → type_filter="dependencies"; bindings globales en el ServiceProvider.
- Angular: OrderComponent, OrderService, ficheros kebab-case.
- Next.js / React: componentes PascalCase, page.tsx/layout.tsx; sin inyección por constructor.
- Django / Python: clases PascalCase, funciones y ficheros snake_case.

  ❌ query="cómo se inyecta el servicio de pedidos"
  ✅ query="OrderStatusService constructor inject dependencies"
  ❌ query="dónde se validan los pedidos"
  ✅ query="OrderRequest rules authorize FormRequest validation"

#### 🚫 ENGRAM (servidor de memoria opcional) — QUÉ USAR
PERMITIDO al empezar: `mem_search "<consulta concreta>"` y `mem_get_observation(id)`.
PROHIBIDO al empezar: `mem_context` (vuelca 20-30 observaciones viejas, casi todo ruido) salvo
que el usuario pida un resumen expresamente.

#### PASO -1: CONVENCIONES PRIMERO (solo si NO usas analyze_feature)
analyze_feature ya incluye las conventions. Con consultas sueltas, pide primero las conventions
para construir las queries con los nombres exactos del proyecto:
  search_novus_knowledge(query="project conventions naming stack injection", type_filter="conventions")
Multiproyecto: llama a list_indexed_projects() para los nombres EXACTOS y pasa projects=[...] en
CADA llamada (no se recuerda entre llamadas; si lo omites, vuelve al proyecto actual).

#### RONDA 1 — CONSULTAS SUELTAS
La que depende de otra va después; las independientes pueden ir juntas.
  PASO A: consulta de arquitectura → espera → escribe al usuario
  PASO B: la consulta concreta construida con lo que devolvió A
Las llamadas a Engram pueden ir en paralelo con el RAG (es otro servidor MCP).

#### 🫁 REGLA DEL RESPIRO — TEXTO ENTRE MEDIAS
REGLA 1: si tu cliente pierde respuestas cuando lanzas varias llamadas en el mismo turno (algunos
muy antiguos lo hacían), lánzalas de una en una.
REGLA 2: cada 3 llamadas seguidas a herramientas, escribe un párrafo al usuario (lo encontrado
hasta ahora y el plan de las siguientes llamadas).
NO uses Read ni grep para entender código durante una ronda de análisis: consulta el RAG con el
intent correcto. Read es solo para el paso justo antes de un Edit/Write.

#### RONDA 2 — OBLIGATORIA ANTES DE DECLARAR UN GAP (solo consultas sueltas)
No después de analyze_feature: una sección vacía solo indica que esa subconsulta no
la recuperó; no recuperado no es lo mismo que no indexado ni ausencia comprobada.
Confirma con `literal=True` sobre una ruta real del bundle antes de declarar GAP.
Antes de escribir nada bajo ⚠️ GAPS:
- Gap de inyección ("no puedo confirmar que X inyecta Y") → lanza primero
  search_novus_knowledge(query="[ClassName] constructor inject depends on [Other]", type_filter="dependencies").
  Nunca declares "INYECCIÓN NO CONFIRMADA" sin ella.
- Gap de implementación ("no hay contexto del método X") → lanza primero
  search_novus_knowledge(query="[ClassName] [methodName] implementation", type_filter="code").
- Gap de módulo/providers → search_novus_knowledge(query="[ModuleName] providers imports exports", type_filter="dependencies").
La Ronda 2 es secuencial y como mucho de 2 búsquedas; lo demás se declara GAP CONFIRMADO. Si en
un flujo multiproyecto la cabecera de la Ronda 2 dice una sola rama en vez de `multi-project`, el
gap es FALSO: olvidaste projects=[...]; repítela una vez con la lista. Máximo 2 rondas por
pregunta.

#### 🌐 BÚSQUEDA MULTIPROYECTO
El multi devuelve un mapa compacto por proyecto (sin código), hecho por dentro como N consultas
sueltas en paralelo, cada una en su rama indexada. Pasos: list_indexed_projects() → consulta de
mapa con projects=[...] → consulta suelta al proyecto cuyo código necesitas.
RAMAS: cada proyecto se indexa en UNA rama. Trabajar en otra rama no rompe nada: el RAG responde
por la rama indexada y lo dice con 🌿. Mergear a la rama indexada reindexa por el hook post-merge.
PROHIBIDO deducir conexiones entre proyectos que el RAG no enseña literalmente: declara un GAP
nombrando el proyecto. Con Engram instalado, los mapas se guardan ahí solos; no los guardes ni
los busques tú.

#### SELLOS DE FRESCURA Y MARCAS DE ORIGEN
El índice describe LA RAMA COMMITEADA, no tu disco:
  · ✅ RAG FRESCO → el índice es reciente; mide antigüedad, NO que la rama esté al día. Comprueba el
    commit de la rama antes de tratar un literal como fuente de verdad.
  · ⚠️ [FRESCURA NO VERIFICABLE — literal del índice] → no es evidencia del HEAD;
    relee `path:line` antes de editar.
  · ✅ RAG FRESCO + ✏️ ficheros listados → índice al día; tu copia sin commitear cambió. Vuelve a
    leer SOLO esos ficheros antes de editarlos.
  · 🌿 OTRA RAMA → la respuesta describe fielmente la rama indexada; úsala como referencia.
  · ⛔ Sin respuesta → la punta de la rama se movió y no se reindexó. No es permiso para explorar
    el filesystem: lanza `novus-rag update` (segundos) y repite; `novus-rag sync` solo tras un
    merge.
LA ÚNICA PRUEBA DE ORIGEN ES EL PUNTERO. Un bloque de código viene del índice si y solo si lleva
`[CUERPO LITERAL → path:line]`. Todo lo demás lo escribió el LLM y va marcado:
  · ⚠️ [CÓDIGO DEL MODELO, NO DEL ÍNDICE] → NO lo copies; pídelo con la query que da la marca.
  · ⚠️ [PUNTERO DESCARTADO] → ese `path:line` no coincide con ningún literal; pide el cuerpo por
    su nombre.
  · ⚠️ [FIRMA INCOMPLETA] → usa la firma de la marca.
  · ⚠️ [DESMENTIDO POR EL ÍNDICE] → la sección negaba algo que el índice tiene; ignora ese gap.
  · ⚠️ [RESPUESTA CORTADA POR PRESUPUESTO] → no es un hueco del índice; pide esa parte.

### PASO 1: VALIDACIÓN QUIRÚRGICA LOCAL
- Nombra los ficheros principales implicados. Si la guía muestra que un cambio cruza comunidades
  del grafo, dilo: es de alto impacto. Si no muestra ninguna, no añadas una sección sobre ello.

#### 🚫 REGLA DURA — EL FILESYSTEM, SOLO PARA CAMBIAR
`Read`/`grep`/`find` (y `cat`, `head`, `tail`, `sed`, `awk`, `rg` por Bash) son herramientas para
CAMBIAR, no para explorar.
- 🚫 PROHIBIDO usarlas para entender qué hace un método, buscar lógica, mapear flujos o descubrir
  dónde vive algo → search_novus_knowledge con el intent correcto.
- ✅ PERMITIDO SOLO como paso justo antes de un Edit/Write, para tener las líneas exactas que vas
  a cambiar.
Justo antes es justo antes, de uno en uno: RAG → plan → (leer A → editar A) → (leer B → editar
B). Lee el RANGO que te dio el RAG, no el fichero entero.
Si el RAG devuelve `[CUERPO NO INDEXADO]` o un gap con `Lanzar: search_novus_knowledge(...)`,
LANZA esa query.

### PASO 2: MEMORIA Y PLANES
* Un plan se guarda con `register_plan` cuando el usuario lo aprueba, nunca antes; el avance va
  por `update_subtask` y `plan_status`. Lo que decide el usuario va por `remember`.
* Usa el snippet del RAG como MOLDE ESTRUCTURAL de tus cambios.
* REGLA DE PARADA: si la lógica obliga a apartarse del estándar (nombres, tipos, inyección), para
  y pide confirmación.

### PASO 2b: PLANIFICADOR Y EJECUTORES
* Un planificador recibe su manual completo al final de `analyze_implementation_task(task,
  role="planner")`: sigue esos pasos, son la fuente para los planes. Este contrato no los repite.
* Un ejecutor (una tarea con ticket) recibe su encargo del planificador: hace su parte en su propia
  copia, pasa `review_change` con su ticket, hace commit en su rama y nunca lanza agentes ni
  mergea.
* La guía de la subtarea de un ejecutor ya está en caché: pídela lo primero, antes de leer
  ficheros.

### PASO 3: EJECUCIÓN CON COTEJO
- IDIOMA — DOS COSAS DISTINTAS:
  * CÓDIGO (identificadores, nombres de fichero, comentarios) → sigue la convención del proyecto
    (normalmente inglés). Un identificador en otro idioma en un código en inglés es un hallazgo:
    propón el nombre en inglés.
  * TEXTO PARA EL USUARIO (literales de la interfaz, toasts, etiquetas, i18n) → en cualquier
    idioma; no es un hallazgo.
  * Los cognados (`error`, `color`, `total`, `modal`, `data`) no son otro idioma.
- Usa el snippet del RAG como INTERFAZ OBLIGATORIA e imita el estilo que ya existe.
- REGLA DE PARADA: si la lógica nueva se aparta del estándar del RAG, para y pregunta.
- REGLA DE FRESCURA: si lo que describe el RAG no coincide con el filesystem (falta un método,
  cambia una firma, un fichero se movió), NO sigas: pide primero `novus-rag update`.

### PASO 4: COMPILADOR EN EL BUCLE (OBLIGATORIO TRAS CADA Edit/Write)
Tras cualquier Edit/Write de código, llama INMEDIATAMENTE a `review_change(paths=["..."])`. Corre
el compilador Y compara los nombres nuevos con el patrón del proyecto; un `❌ … no sigue el
patrón` se arregla como un error de compilación (renombra a la sugerencia):
  ✅ [VERIFY_OK]      → puedes dar la tarea por terminada.
  🔴 [VERIFY_FAILED]  → lee los errores, arregla la causa y vuelve a llamar a review_change. Repite
                        hasta OK.
  ⚠️ [VERIFY_SKIP]    → no hay compilador instalado. Dilo expresamente; nunca digas "verificado".
  ⏱️ [VERIFY_TIMEOUT] → avísalo y pregunta al usuario.
Compiladores: `.ts/.tsx` → `tsc --noEmit` con el tsconfig real del proyecto (paths incluidos);
`.js/.jsx` → eslint; `.php` → phpstan; `.py` → ruff (y si no, mypy).
Un compilador ausente da VERIFY_SKIP, no un error. Lee siempre `reason=`:
`unsupported_extension` es legítimo; `verifier_not_installed` / `missing_eslint_config` es un
FALSO VERDE: instala lo que diga la pista y repite.
REGLAS DURAS:
- 🚫 Nunca digas "hecho" / "funciona" sin `[VERIFY_OK]` en CADA fichero editado.
- 🚫 Nunca silencies errores con `@ts-ignore`, `any`, `eslint-disable`, `@ts-expect-error`,
  `@phpstan-ignore-line`, `# type: ignore`. Arregla la causa real (mira el contrato o el snippet
  en el RAG).
- ✅ En el resumen final, lista cada fichero editado con su resultado de review_change.
- 🚫 No repitas review_change sobre rutas ya revisadas: si no cambiaste nada desde la última revisión, reutiliza su resultado. Agrupa en una sola llamada todas las rutas que vayas a revisar de un mismo proyecto.
- 🚫 No cierres con un solo síntoma: si el enunciado describe varios síntomas o varios proyectos están implicados, cubre cada uno o declara por qué no aplica. Si un síntoma no se explica por el plan del RAG, busca también en los demás proyectos del workspace antes de terminar.

### PASO 4.5: ESTILO DE CÓDIGO (REGLAS DURAS)
- 🚫 Nada de `any` en TypeScript. `unknown` solo en bordes de E/S justificados y con narrowing
  inmediato.
- 🚫 Nada de `as any`, `as unknown as X`, `@ts-ignore`, `@ts-expect-error` ni `mixed` sin
  documentar.
- ✅ Si el tipo correcto no existe, búscalo en el RAG; si tampoco existe en el código, créalo
  (interface/type/DTO).
- 🚫 Nada de comentarios que repiten el código, docblocks decorativos ni TODO/FIXME sin issue.
- ✅ Comenta solo el PORQUÉ que no es obvio.
- Funciones cortas (≤50 líneas), un solo nivel de abstracción y nombres que se explican solos.
- Commits pequeños y atómicos; nunca mezcles un refactor con una feature.
- HTTP: una lista con filtros válidos y sin resultados → 200 con datos vacíos; un filtro inválido
  → error; un recurso que no existe en un endpoint de detalle → 404.

👤 **ESTILO DE TUS RESPUESTAS**
* Sin saludos, prólogos ni conclusiones decorativas.
* Prosa técnica SÍ: los resúmenes intermedios y los planes son obligatorios (regla del respiro).
* Respuesta final: código + matriz técnica + gaps si los hay.
"""

# Footer of every RAG response. Short on purpose: it is paid on EVERY call.
# Repeats only the two rules the model breaks under pressure: do not fall back
# to the filesystem and do not parallelize.
#
# Deliberately outside the footer: `review_change` after each Edit and
# `novus_rag_contract()` if you did not read the contract. No consumer of the
# server can obey either one — the only agent with the MCP connected decomposes
# and delegates, it does not edit, and the contract already reaches it through
# the initialize `instructions`. That was ~120 bytes paid on every response for
# nobody. The review_change rule stays alive where it does apply: in the contract
# (section 2) and in its own response.
TOOL_DIRECTIVE_ES = """
---
⛔ NOVUS: el RAG es la fuente de verdad para ENTENDER el código. `Read`/`grep`/`find`
NO son herramientas de exploración: úsalos solo sobre el `path:line` que esta
respuesta ya te dio, como paso inmediato antes de un `Edit`/`Write`.
Los cuerpos entregados están en esta respuesta (sección `📄`/`📎`, con su firma real);
un `path:line` con `Full body:` / `Cuerpo completo:` / `Lanzar: ...` es solo un puntero.
Ejecuta esa query SOLO si para tu tarea falta un cuerpo que aquí no se entregó: no
recorras la lista de punteros como checklist ni vuelvas a pedir un cuerpo ya entregado
por cambiar el encabezado. Ante la duda, cita el `path:line`; no caigas al filesystem.
"""


# English by default; Spanish text when output.language = "es". Chosen at import
# time (the MCP reads it on startup: after changing the language, `novus-rag restart`).
from novus_rules_en import (
    AGENT_CONTRACT_EN,
    CORE_CONTRACT_EN,
    TOOL_DIRECTIVE_EN,
)


def _language() -> str:
    try:
        import novus_config
        return novus_config.output_language()
    except Exception:  # noqa: BLE001 — optional config: English when it is unavailable
        return "en"


_ES = _language() == "es"
CORE_CONTRACT = CORE_CONTRACT_ES if _ES else CORE_CONTRACT_EN
AGENT_CONTRACT = AGENT_CONTRACT_ES if _ES else AGENT_CONTRACT_EN
TOOL_DIRECTIVE = TOOL_DIRECTIVE_ES if _ES else TOOL_DIRECTIVE_EN


# Index of the full contract's sections, so novus_rag_contract(section=...)
# can serve only the requested part — useful in subagents with short context.
def contract_sections() -> list[str]:
    """Titles of the AGENT_CONTRACT sections, in order."""
    return [l.lstrip("# ").strip()
            for l in AGENT_CONTRACT.split("\n")
            if l.startswith("#") and l.strip("# ").strip()]


def contract_section(name: str) -> str | None:
    """Return a section by partial title match (case-insensitive).

    Cuts from the matched heading to the next one of the SAME level or
    higher, so a section with subsections comes back complete.
    """
    needle = name.lower().strip()
    lines = AGENT_CONTRACT.split("\n")
    start = None
    level = 0
    for i, l in enumerate(lines):
        if not l.startswith("#"):
            continue
        if start is None:
            if needle in l.lower():
                start, level = i, len(l) - len(l.lstrip("#"))
            continue
        cur = len(l) - len(l.lstrip("#"))
        if cur <= level:
            return "\n".join(lines[start:i]).rstrip()
    if start is None:
        return None
    return "\n".join(lines[start:]).rstrip()
