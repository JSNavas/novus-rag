"""Idioma de salida de la guía (es | en) 

El motor arma la guía en español y la parsea por sus encabezados; la traducción se aplica AL FINAL,
sobre la respuesta ya completa, salvo que `output.language = "es"` (o NOVUS_OUTPUT_LANGUAGE=es).
Por defecto la salida va en inglés: es un producto público. Se traducen encabezados y etiquetas
fijas; el código, las rutas y los cuerpos literales no se tocan.
"""
from __future__ import annotations

import contextvars
import functools
import re

_ES_EN = [
    ("Guía de implementación", "Implementation guide"), ("Comparación — ", "Comparison — "),
    ("**Tarea:**", "**Task:**"), ("**Pregunta:**", "**Question:**"), ("**Rol del proyecto:**", "**Project role:**"),
    ("**Preparación:**", "**Readiness:**"), ("LISTO PARA EMPEZAR", "READY TO START"),
    ("🧭 Dónde vive cada concepto de la tarea (literal del índice)", "🧭 Where each concept of the task lives (literal from the index)"),
    ("_Usa estos nombres: el código está en inglés y lo nuevo sigue el vocabulario existente._",
     "_Use these names: the code is in English and new code follows the existing vocabulary._"),
    ("Sin rastro en el código (lógica nueva o palabra de la descripción)", "No trace in the code (new logic or a word of the description)"),
    ("(en el código:", "(in the code:"), ("🎯 Proyectos a tocar (por evidencia, no por el orden de la consulta)",
     "🎯 Projects to touch (by evidence, not by query order)"),
    ("— **principal**", "— **primary**"), ("— **afectado**", "— **affected**"), ("relación débil (verificar)", "weak relation (verify)"),
    ("Señales de selección", "Selection signals"), ("señales de selección", "selection signals"),
    ("🗄️ Esquema actual de las tablas de la tarea (entidades, literal)", "🗄️ Current schema of the task's tables (entities, literal)"),
    ("⚙️ ¿Código, configuración o infraestructura?", "⚙️ Code, configuration or infrastructure?"),
    ("🔁 Mapa de propagación del cambio (qué más se toca o se puede romper)", "🔁 Change propagation map (what else is touched or may break)"),
    ("_⬆️ quién lo usa · ⬇️ qué datos toca y quién más los toca · ➡️ a quién llama · 🧪 tests._",
     "_⬆️ who uses it · ⬇️ what data it touches and who else does · ➡️ what it calls · 🧪 tests._"),
    ("Lo llaman (literal)", "Called by (literal)"), ("Expuesto en", "Exposed at"), ("también la tocan", "also touched by"),
    ("la LEEN (cambiar su forma o sus valores les afecta)", "is READ by (changing its shape or values affects them)"),
    ("Escucha el evento", "Listens to event"), ("lo emite", "emitted by"), ("también lo escuchan", "also listened by"),
    ("Registro de listeners del evento", "Event listener registration"), ("Tests: ninguno registrado para este fichero (crear).",
     "Tests: none registered for this file (create them)."), ("recibe por constructor (literal)", "receives via constructor (literal)"),
    ("📌 Lo que pide la tarea frente a lo que hace hoy el código", "📌 What the task asks vs what the code does today"),
    ("📄 Cuerpos literales de los puntos de cambio (del índice, byte a byte)", "📄 Literal bodies of the change points (from the index, byte for byte)"),
    ("(medidas sobre todo el proyecto: la mayoría manda)", "(measured over the whole project: the majority rules)"),
    ("## 📏 Reglas de", "## 📏 Rules of"), ("🗺️ Plan de implementación", "🗺️ Implementation plan"),
    ("**1. Resumen:**", "**1. Summary:**"), ("**2. Símbolo principal a editar:**", "**2. Main symbol to edit:**"),
    ("**3. Archivos a modificar:**", "**3. Files to modify:**"), ("**4. Archivos a crear:**", "**4. Files to create:**"),
    ("**5. Convenciones a seguir:**", "**5. Conventions to follow:**"), ("**6. Lógica a implementar / reutilizar:**",
     "**6. Logic to implement / reuse:**"), ("**7. Impacto y regresiones:**", "**7. Impact and regressions:**"),
    ("**8. Tests sugeridos:**", "**8. Suggested tests:**"), ("**9. Pasos en orden:**", "**9. Steps in order:**"),
    ("## Contexto de feature", "## Feature context"), ("## Tests existentes localizados", "## Existing tests found"),
    ("## Reutilización y colaboradores existentes", "## Reuse and existing collaborators"),
    ("## Casos de prueba sugeridos desde el código literal", "## Test cases suggested from the literal code"),
    ("## Relaciones e impacto entre proyectos", "## Cross-project relations and impact"),
    ("⚖️ Comparación entre proyectos (cada lado por separado, literal del índice)",
     "⚖️ Comparison between projects (each side separately, literal from the index)"),
    ("Sin rastro en", "No trace in"), ("Endpoints:", "Endpoints:"), ("Tablas:", "Tables:"),
    ("capa:", "layer:"), (" — el cambio principal.", " — the main change."),
    # Prosa de la guía (frases fijas del motor; el código y los nombres no se tocan)
    ("Rol no clasificable con confianza a partir del nombre del proyecto.", "Role cannot be classified with confidence from the project name."),
    ("(literal del proyecto)", "(literal from the project)"), ("Se declara: «", "Declares itself: «"),
    ("; no hay tests indexados para esta tarea, añadirlos antes de cerrar.", "; no tests indexed for this task, add them before closing."),
    ("No se localizaron tests hermanos para este fichero en el índice; créalos siguiendo la convención TESTS del proyecto.",
     "No sibling tests for this file were found in the index; add them following the project's TESTS convention."),
    ("Créalos o actualízalos junto al símbolo.",
     "Add or update them next to the symbol."),
    ("créalos siguiendo la convención TESTS del proyecto.",
     "add them following the project's TESTS convention."),
    ("no se localizaron tests para este símbolo (el índice sí registra su convención TESTS); créalos antes de cerrar",
     "no tests were localized for this symbol (the index does record its TESTS convention); add them before closing"),
    ("no se localizó evidencia de tests en el índice; créalos antes de cerrar",
     "no test evidence was localized in the index; add them before closing"),
    ("Usa solo las referencias literales del reporte; los bloques de modelo no son código fuente.",
     "Use only the literal references of the report; model blocks are not source code."),
    ("(evidencia ", "(evidence "), ("— se declara «", "— declares «"), ("— expone ", "— exposes "),
    ("; lo llama `", "; called by `"), ("; llama a `", "; calls `"), ("(modelo `", "(model `"),
    ("rutas `", "routes `"), ("tablas `", "tables `"),
    ("dominio/aplicación (lógica de negocio)", "domain/application (business logic)"),
    ("eventos/colas (listeners, observers, jobs, notificaciones)", "events/queues (listeners, observers, jobs, notifications)"),
    ("adapter-in (HTTP/entrada)", "adapter-in (HTTP/input)"), ("adapter-out (persistencia/externo)", "adapter-out (persistence/external)"),
    ("dto/contrato", "dto/contract"), ("llama esta ruta desde `", "calls this route from `"),
    ("⚡ Emite `", "⚡ Emits `"), ("` → lo escuchan `", "` → listened by `"),
    ("**Tipado:**", "**Typing:**"), ("ficheros usan `any`", "files use `any`"),
    ("Regla: **tipado fuerte, sin `any`**; los que lo usan son deuda — no imitar.",
     "Rule: **strong typing, no `any`**; files that use it are debt — do not copy them."),
    ("logger del proyecto en ", "project logger in "), (" ficheros, `console.*` en ", " files, `console.*` in "),
    ("Regla: usar el **logger del proyecto**; `console.*` es deuda.", "Rule: use the **project logger**; `console.*` is debt."),
    ("**Capas:**", "**Layers:**"), (" servicios no arman queries.", " services do not build queries."),
    ("Varios servicios arman queries; seguir el patrón del módulo que se toca.",
     "Several services build queries; follow the pattern of the module you touch."),
    (" sin acceso a datos. Regla: nada de repositorios ni queries en el controller.",
     " without data access. Rule: no repositories or queries in the controller."),
    ("**Errores:**", "**Errors:**"), ("Exception` en ", "Exception` in "), (" ficheros, `try/catch` en ", " files, `try/catch` in "),
    ("Regla: lanzar las excepciones del proyecto y dejar el filtro global; try/catch solo para recursos externos.",
     "Rule: throw the project's exceptions and let the global filter handle them; try/catch only for external resources."),
    ("con class-validator. Regla: todo DTO de entrada valida con decoradores `@Is*` y documenta con `@ApiProperty`.",
     "with class-validator. Rule: every input DTO validates with `@Is*` decorators and documents with `@ApiProperty`."),
    ("- **Swagger:** no se detectó `@ApiProperty`/`@ApiOperation`/`@nestjs/swagger` en ningún fichero TS/JS indexado; no añadir decoradores Swagger si el proyecto no los usa.",
     "- **Swagger:** no `@ApiProperty`/`@ApiOperation`/`@nestjs/swagger` was detected in any indexed TS/JS file; do not add Swagger decorators if the project does not use them."),
    ("**Idioma:**", "**Language:**"),
    (" identificadores en inglés. Regla: **nombres en inglés**, usando el vocabulario existente (ver glosario).",
     " identifiers in English. Rule: **English names**, using the existing vocabulary (see glossary)."),
    ("Ninguno obligatorio: el símbolo principal ya existe. Un endpoint/DTO/test nuevo va junto a sus homólogos de la lista anterior.",
     "None required: the main symbol already exists. A new endpoint/DTO/test goes next to its peers in the list above."),
    ("La lógica va en la capa **dominio/aplicación**; el adapter-in (controlador) solo delega y la persistencia va en el adapter-out (repositorio).",
     "The logic goes in the **domain/application** layer; the adapter-in (controller) only delegates and persistence goes in the adapter-out (repository)."),
    ("Llamadas existentes visibles en el método objetivo: ", "Existing calls visible in the target method: "),
    ("Preserva sus contratos y reutilízalas si la nueva lógica cubre el mismo comportamiento; confirma cada implementación antes de alterar su semántica.",
     "Keep their contracts and reuse them if the new logic covers the same behavior; check each implementation before changing its semantics."),
    ("Nivel 1 — llamadas literales a ", "Level 1 — literal calls to "), ("(confianza: literal del índice, sin LLM)", "(confidence: literal from the index, no LLM)"),
    ("Consumidores en OTROS proyectos del endpoint de ", "Consumers in OTHER projects of the endpoint of "),
    ("(literal del índice: llamadas HTTP y rutas de gateway)", "(literal from the index: HTTP calls and gateway routes)"),
    (" — llama directo a `", " — calls directly `"),
    ("NO_DATA: no hay tests indexados para esta tarea; créalos junto al símbolo principal.",
     "NO_DATA: no tests indexed for this task; create them next to the main symbol."),
    ("NO_DATA: no se localizaron tests para este símbolo; el índice sí registra la convención TESTS del proyecto.",
     "NO_DATA: no tests were localized for this symbol; the index does record the project's TESTS convention."),
    ("NO_DATA: no se localizó evidencia de tests en el índice para esta tarea; créalos junto al símbolo principal.",
     "NO_DATA: no test evidence was localized in the index for this task; create them next to the main symbol."),
    ("El fichero principal NO tiene tests hermanos (verificado en el sync): ",
     "The main file has NO sibling tests (verified at sync time): "),
    ("Ejercitar el camino de error que lanza `", "Exercise the error path that throws `"),
    ("Si altera la forma de la respuesta, mantén compatibilidad hasta migrar a sus consumidores.",
     "If it changes the response shape, keep compatibility until its consumers migrate."),
    ("(llamada HTTP indexada): adaptarlo después y desplegarlo cuando el contrato nuevo esté publicado.",
     "(indexed HTTP call): adapt it afterwards and deploy it once the new contract is live."),
    ("— consume `", "— consumes `"),
    ("_De `analyze_feature` solo se conservan sus bloques literales; la prosa del modelo se omite (lo verificado va arriba)._",
     "_Only the literal blocks of `analyze_feature` are kept; the model's prose is omitted (what is verified is above)._"),
    ("### Puntos de edición y evidencia de ejecución", "### Edit points and execution evidence"),
    ("para ver el cuerpo completo antes de editar.", "to see the full body before editing."),
    ("RECORTADO: faltan las líneas", "CUT: missing lines"), (". Antes de dar algo por inexistente en este símbolo, lee ese tramo exacto.", ". Before judging something absent from this symbol, read that exact range."), ("Pide `show me", "Ask `show me"),
    ("<símbolo> in <archivo>", "<symbol> in <file>"),
    ("ESQUEMA, ESCRITURAS Y LECTURAS (literal del índice)", "SCHEMA, WRITES AND READS (literal from the index)"),
    ("_DDL y sentencias SQL tal cual, para copiarlas sin abrir el fichero. El `WHERE=` de una lectura es su contrato: dice qué filas NO devuelve._",
     "_DDL and SQL statements as they are, to copy them without opening the file. A read's `WHERE=` is its contract: it says which rows it does NOT return._"),
    ("RUTAS EN ORDEN DE DECLARACIÓN (literal del índice)", "ROUTES IN DECLARATION ORDER (literal from the index)"),
    ("_El orden importa: una ruta literal declarada después de una paramétrica no se alcanza. Lista completa, sin filtrar._",
     "_Order matters: a literal route declared after a parametric one is never reached. Full list, unfiltered._"),
    ("SUPERFICIE DE LOS FICHEROS (literal del índice)", "FILE SURFACE (literal from the index)"),
    ("_Firmas indexadas por fichero — completo para los ficheros listados. No hace falta `grep \"^export\"`._",
     "_Indexed signatures per file — complete for the files listed. No need to `grep \"^export\"`._"),
    ("_Firmas completas solo de los ficheros que esta respuesta nombra. De los otros ", "_Full signatures only for the files this answer names. For the other "),
    (" va el path (su superficie está indexada): pedirlas con ", " only the path is given (their surface is indexed): ask for them with "),
    ("NO_DATA: el fichero principal no tiene tests registrados en el índice (ver el punto 8 del plan).",
     "NO_DATA: the main file has no tests registered in the index (see point 8 of the plan)."),
    ("No se encontró una relación HTTP directa entre este proyecto y los demás proyectos indexados. Esto no demuestra que no existan relaciones por eventos, colas, gRPC, configuración no indexada o código dinámico.",
     "No direct HTTP relation was found between this project and the other indexed projects. That does not prove there are no relations through events, queues, gRPC, unindexed configuration or dynamic code."),
    ("➜ atiende ", "➜ serves "), ("(llama directo a `", "(calls directly `"),
    ("<fichero>", "<file>"),
    ("Constructor literal del índice; parámetros de entrada, no consumidores:",
     "Constructor, literal from the index; input parameters, not consumers:"),
    ("Consumidores confirmados por parámetro de constructor (impacto al cambiar el contrato):",
     "Consumers confirmed by constructor parameter (impact when the contract changes):"),
    ("Operaciones declaradas por el índice para el método pedido:", "Operations declared by the index for the requested method:"),
    ("Valores de campos presentes en el cuerpo literal del mismo método:", "Field values present in the literal body of the same method:"),
    ("Las condiciones de lectura de los repositorios requieren sus cuerpos; este bloque no afirma cubrir efectos transitivos ni transacciones.",
     "Repository read conditions need their bodies; this block does not claim to cover transitive effects or transactions."),
    ("Archivos de la identidad solicitada:", "Files of the requested identity:"),
    ("Referencias indexadas al símbolo (nombre coincidente; comprobar contrato antes de asumir despacho dinámico):",
     "Indexed references to the symbol (matching name; check the contract before assuming dynamic dispatch):"),
    ("Rutas literales que mencionan el símbolo:", "Literal routes that mention the symbol:"),
    ("No se recuperó una ruta HTTP directa para este símbolo; no se infiere desde la convención de nombres.",
     "No direct HTTP route was found for this symbol; none is inferred from naming conventions."),
    ("NO_DATA — el extractor no rellenó este campo (no es el patrón del proyecto: era la plantilla de la pregunta)",
     "NO_DATA — the extractor did not fill this field (it is not the project's pattern: it was the question's template)"),
    ("tipado fuerte, sin any", "strong typing, no any"), ("strings mágicos", "magic strings"),
    (" | rama=", " | branch="), (" bloque literal)", " literal block)"), (" bloques literales)", " literal blocks)"),
    ("📚 Proyectos indexados:", "📚 Indexed projects:"), ("[rama: ", "[branch: "),
    ("[rama más reciente: ", "[latest branch: "), ("⚠️ índice escaso", "⚠️ sparse index"),
    ("Error listando proyectos:", "Error listing projects:"),
    ("POSIBLE REGRESIÓN", "POSSIBLE REGRESSION"), ("quedó HECHA (commit", "was DONE (commit"),
    ("y la tarea dice que falla. Investiga tú qué cambió desde entonces con", "and the task says it fails. Investigate yourself what changed since then with"),
    ("y explica qué lo rompió.", "and explain what broke it."),
    ("[rama activa: ", "[active branch: "), ("también indexada: ", "also indexed: "),
    ("  ejecutores    modo ", "  executors     mode "), (" a la vez", " at a time"),
    ("mode multi, hasta ", "mode multi, up to "), ("mode solo, hasta ", "mode solo, up to "),
    ("  cadena prim.  ", "  chain primary "), ("  cadena resp.  ", "  chain fallback "),
    ("todas activas (", "all on ("), ("desactivadas: ", "disabled: "), ("cuenta(s) de OpenCode", "OpenCode account(s)"),
    ("❌ Sin proyectos indexados.", "❌ No indexed projects."), ("Ejecuta `novus-rag sync` en un proyecto.", "Run `novus-rag sync` in a project."),
    # analyze_feature / search_novus_knowledge: textos fijos, marcas y encabezados del pipeline
    (" subqueries en paralelo ", " subqueries in parallel "),
    ("### 🕸️ COMUNIDADES DEL GRAFO", "### 🕸️ GRAPH COMMUNITIES"), ("### ⚙️ MATRIZ TÉCNICA", "### ⚙️ TECHNICAL MATRIX"),
    ("### 🔗 FLUJO", "### 🔗 FLOW"), ("### 🔗 DEPENDENCIAS", "### 🔗 DEPENDENCIES"), ("### 🗄️ TABLAS DB", "### 🗄️ DB TABLES"),
    ("## 🗄️ TABLAS DB Y ESQUEMA", "## 🗄️ DB TABLES AND SCHEMA"), ("## 🔍 ARCHIVOS Y RUTAS", "## 🔍 FILES AND ROUTES"),
    ("### 🔍 ARCHIVOS Y ENDPOINTS", "### 🔍 FILES AND ENDPOINTS"), ("### 🔍 URL DE IMPLEMENTACION", "### 🔍 IMPLEMENTATION PATHS"),
    ("### 🔍 URL DE GUIA", "### 🔍 GUIDE PATHS"), ("### 📐 CONVENCIONES DEL PROYECTO", "### 📐 PROJECT CONVENTIONS"),
    ("BUSINESS RULES RELACIONADAS", "RELATED BUSINESS RULES"), ("### 📋 RESPUESTA", "### 📋 ANSWER"),
    ("### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ", "### 🧩 BODIES OF THE MATRIX FILES"),
    ("_Todo fichero que la MATRIZ TÉCNICA nombra tiene cuerpo aquí si SNIPPETS no lo trajo: la matriz dice dónde se toca, y para tocarlo hace falta el código, no la firma._",
     "_Every file the TECHNICAL MATRIX names has its body here if SNIPPETS did not bring it: the matrix says where to change, and changing it needs the code, not the signature._"),
    ("📎 CUERPOS LITERALES", "📎 LITERAL BODIES"), ("(literal del índice)", "(literal from the index)"),
    ("Mapa de evidencia directa. La pertenencia a una comunidad no demuestra una llamada.",
     "Map of direct evidence. Belonging to a community does not prove a call."),
    ("Las siguientes relaciones son parámetros de constructor, no secuencias de ejecución.",
     "The following relations are constructor parameters, not execution sequences."),
    ("| Origen | Tipo | Destino | Parámetro | Evidencia |", "| Source | Type | Target | Parameter | Evidence |"),
    ("cuerpos relacionados; acota archivo o símbolo para profundizar.", "related bodies; narrow by file or symbol to go deeper."),
    ("Mostrando ", "Showing "),
    ("candidatos evaluados", "candidates evaluated"),
    ("pasaron el corte", "passed the cutoff"),
    ("entraron al contexto", "entered the context"),
    ("quedaron fuera", "were left out"),
    ("Ampliá con", "Widen with"),
    ("INYECCIÓN NO CONFIRMADA — falta chunk DEPS de", "INJECTION NOT CONFIRMED — missing DEPS chunk of"),
    ("INYECCIÓN NO CONFIRMADA", "INJECTION NOT CONFIRMED"),
    ("[CUERPO LITERAL →", "[LITERAL BODY →"), (", código en 📎", ", code in 📎"), ("[CUERPO NO INDEXADO]", "[BODY NOT INDEXED]"),
    ("sin resumidor", "no summarizer"),
    ("🌿 rama indexada: ", "🌿 indexed branch: "),
    ("⚠️ [NOVUS RAG LITERAL] Sin ruta explícita en la query.", "⚠️ [NOVUS RAG LITERAL] No explicit path in the query."),
    ("⚠️ [NOVUS RAG LITERAL] No hay filas indexadas para esas rutas en los proyectos indicados; no se inventa contenido.",
     "⚠️ [NOVUS RAG LITERAL] No indexed rows for those paths in the given projects; nothing is invented."),
    ("El cuerpo que declara ", "The body declaring "),
    (" existe pero no cabe en el límite de respuesta; pide menos rutas.",
     " exists but does not fit the response limit; ask for fewer paths."),
    ("Ningún cuerpo indexado declara ", "No indexed body declares "),
    (" en las rutas indicadas; no se inventa contenido. "
     + "Pide la ruta sin el símbolo para ver el archivo completo.",
     " in the given paths; nothing is invented. "
     + "Ask for the path without the symbol to see the whole file."),
    # ROUTES provenance (candidate `4da8342`): a rejected/uncertain contract is
    # not absence. These fixed fragments are translated by the existing i18n
    # layer; the dynamic counts and file:line stay byte-identical in both languages.
    ("Rutas no recuperadas del índice (procedencia del parse)", "Routes not recovered from the index (parse provenance)"),
    ("contrato ambiguo: no se recuperaron rutas", "ambiguous contract: routes not recovered"),
    ("no se inventan ítems", "no items guessed"),
    ("enumerador=", "enumerator="),
    ("anotación incierta en", "uncertain annotation at"),
    (": handler no recuperado", ": handler not recovered"),
    ("CUERPO NO RECUPERADO", "BODY NOT RECOVERED"), ("CUERPO NO DISPONIBLE — solo se indexó la firma.", "BODY NOT AVAILABLE — only the signature was indexed."),
    ("traído por nombre exacto", "recovered by exact name"), ("recuperado por nombre exacto", "recovered by exact name"),
    ("⚠️ Los planes de Novus están desactivados ([workflow] plans). Usa tu planificador o activa `novus-rag config set workflow.plans true`.",
     "⚠️ Novus plans are disabled ([workflow] plans). Use your planner or run `novus-rag config set workflow.plans true`."),
    ("⚠️ review_change está desactivado ([workflow] reviews). Usa tu revisor o activa `novus-rag config set workflow.reviews true`.",
     "⚠️ review_change is disabled ([workflow] reviews). Use your reviewer or run `novus-rag config set workflow.reviews true`."),
    ("⚠️ Las sondas están desactivadas ([workflow] probes). Usa tus pruebas o activa `novus-rag config set workflow.probes true`.",
     "⚠️ Probes are disabled ([workflow] probes). Use your tests or run `novus-rag config set workflow.probes true`."),
    ("⚠️ La escritura de memoria está desactivada ([workflow] memory). Usa tu memoria o activa `novus-rag config set workflow.memory true`.",
     "⚠️ Memory writes are disabled ([workflow] memory). Use your memory or run `novus-rag config set workflow.memory true`."),
    ("⚠️ [Frescura multi-proyecto: verificada solo para", "⚠️ [Multi-project freshness: verified only for"),
    ("los demás proyectos no se pueden verificar aquí. Relee `path:line` antes de editar.]",
     "the other projects cannot be verified here. Re-read `path:line` before editing.]"),
    ("⚠️ [Frescura multi-proyecto no verificable: ninguno de los proyectos consultados es el worktree actual. Relee `path:line` antes de editar.]",
     "⚠️ [Multi-project freshness unverifiable: none of the queried projects is the current worktree. Re-read `path:line` before editing.]"),
    ("⚠️ [Frescura no verificable:", "⚠️ [Freshness unverifiable:"),
    ("El índice puede describir otro commit; relee `path:line` antes de editar.]",
     "The index may describe another commit; re-read `path:line` before editing.]"),
    ("Lanzar: ", "Run: "), ("RESPUESTA CORTADA POR PRESUPUESTO", "ANSWER CUT BY BUDGET"),
    ("DESMENTIDO POR EL ÍNDICE", "CONTRADICTED BY THE INDEX"), ("FIRMA INCOMPLETA", "INCOMPLETE SIGNATURE"),
    ("CÓDIGO DEL MODELO, NO DEL ÍNDICE", "MODEL CODE, NOT FROM THE INDEX"), ("CÓDIGO DEL MODELO", "MODEL CODE"),
    ("PUNTERO DESCARTADO", "POINTER DISCARDED"),
    ("[RAG FRESCO — fuente de verdad | fecha de indexado desconocida]", "[FRESH RAG — source of truth | indexing date unknown]"),
    ("[ANTIGÜEDAD NO JUZGABLE — no se puede juzgar la antigüedad del índice: ",
     "[AGE NOT JUDGEABLE — the index age cannot be judged: "),
    ("no hay chunks con `indexed_at` legible", "no chunks with a readable `indexed_at`"),
    (" y falta el estado de indexación", " and the indexing state is missing"),
    (". No afirmes que está al día.]", ". Do not claim it is up to date.]"),
    ("[CONVENCIONES NO INDEXADAS — convenciones no indexadas: ", "[CONVENTIONS NOT INDEXED — conventions not indexed: "),
    ("la fase falló", "the phase failed"),
    ("no se generó el chunk `conventions` (sin fase completada)", "the `conventions` chunk was not generated (no completed phase)"),
    ("rehacer con `novus-rag sync` (o `index_project.py --conventions-only`)", "rerun with `novus-rag sync` (or `index_project.py --conventions-only`)"),
    ("CONVENTIONS NO INDEXADAS | project=", "CONVENTIONS NOT INDEXED | project="),
    ("NO_DATA — no hay chunk `conventions` indexado para este proyecto+rama; no se deducen convenciones del código.",
     "NO_DATA — no indexed `conventions` chunk for this project+branch; conventions are not deduced from code."),
    ("[RAG FRESCO — fuente de verdad |", "[FRESH RAG — source of truth |"), ("[RAG FRESCO — conventions]", "[FRESH RAG — conventions]"),
    ("[Esto mide la antigüedad del índice, no la rama: verifica el commit antes de fiarte del literal.]",
     "[This measures index age, not the branch: verify the commit before trusting the literal.]"),
    ("[RAG FRESCO — rama '", "[FRESH RAG — branch '"), ("' al día]", "' up to date]"),
    ("[OTRA RAMA — verificado contra el índice, no contra tu disco]", "[OTHER BRANCH — verified against the index, not your disk]"),
    ("⛔ NOVUS RAG no puede responder desde este índice.", "⛔ NOVUS RAG cannot answer from this index."),
    # _refuse_stale_answer (novus_mcp.py): the header alone used to be translated,
    # leaving the explanation and the recovery steps in Spanish. Every literal of
    # the rejection needs a pair; markers (⛔/🔴/❔), SHA prefixes and file paths
    # are data interpolated by f-strings and are never matched by this table.
    # These pairs go before the generic " comunidades" rule below so the whole
    # step is translated instead of only one word inside it.
    ("La rama se movió desde el indexado: ", "The branch moved from the indexed commit: "),
    ("Un merge, un pull o un commit cambiaron la realidad commiteada, así que el índice ya no describe esta rama.",
     "A merge, a pull or a commit changed the committed reality, so the index no longer describes this branch."),
    ("Estos ficheros cambiaron en disco después de indexarse (verificado por hash, no por fecha):",
     "These files changed on disk after being indexed (verified by hash, not by date):"),
    ("No se pudo verificar la frescura de ", "Could not verify the freshness of "),
    (" fichero(s) dentro del presupuesto:", " file(s) within the budget:"),
    ("  … y ", "  … and "), ("(acotá la query)", "(narrow the query)"),
    (" más", " more"),
    ("Qué hacer, en este orden:", "What to do, in this order:"),
    ("  1. Si solo cambiaron ficheros (lo habitual): `novus-rag update`. Y repetir la query.",
     "  1. If only files changed (the usual case): `novus-rag update`. Then repeat the query."),
    ("  2. Solo si hubo un merge o cambio la estructura (el grafo y las comunidades tambien cambian): `novus-rag sync`.",
     "  2. Only if there was a merge or the structure changed (the graph and communities change too): `novus-rag sync`."),
    ("  3. O acotar la query a una zona que no toque esos ficheros.",
     "  3. Or narrow the query to an area that does not touch those files."),
    ("Esto NO es permiso para ir al filesystem a explorar: una respuesta construida sobre un índice que no describe el disco es peor que no tener respuesta, porque el agente actúa sobre ella.",
     "This is NOT permission to go to the filesystem to explore: an answer built on an index that does not describe the disk is worse than having no answer, because the agent acts on it."),
    ("Sin coincidencias para ", "No matches for "), ("en el índice", "in the index"),
    ("LO MÁS CERCANO QUE SÍ ESTÁ INDEXADO (por similitud, no es una respuesta)", "THE CLOSEST THINGS THAT ARE INDEXED (by similarity, not an answer)"),
    ("Reformulá con uno de esos nombres en vez de abrir ficheros.", "Rephrase with one of those names instead of opening files."),
    # Convenciones (los nombres de campo los interpreta el código en español; se traducen al mostrar)
    ("CONVENTIONS: Patrones del proyecto ", "CONVENTIONS: Project patterns of "),
    ("IDIOMA_VARIABLES:", "VARIABLE_LANGUAGE:"), ("IDIOMA_METODOS:", "METHOD_LANGUAGE:"), ("IDIOMA_FUNCIONES:", "FUNCTION_LANGUAGE:"),
    ("ARQUITECTURA_CAPAS:", "LAYERED_ARCHITECTURE:"), ("TIPADO:", "TYPING:"), ("VALIDACION:", "VALIDATION:"),
    ("MANEJO_ERRORES:", "ERROR_HANDLING:"), ("NAMING_CLASES:", "CLASS_NAMING:"), ("NAMING_ARCHIVOS:", "FILE_NAMING:"),
    ("NAMING_COMPONENTES:", "COMPONENT_NAMING:"), ("INYECCION:", "INJECTION:"),
    # review_change + naming pattern (naming.py)
    ("# Revisión del cambio — ", "# Change review — "), ("fichero(s) contra las reglas del proyecto ", "file(s) against the project's rules "),
    ("(medidas sobre todo el índice) y su mapa de impacto.", "(measured over the whole index) and their impact map."),
    ("## Compilación / linter", "## Compiler / linter"), ("## Patrón y reglas del proyecto", "## Project pattern and rules"),
    ("⚠️ No leídos: ", "⚠️ Not read: "), ("⚠️ No se pudo leer ninguno de los ficheros indicados: ", "⚠️ None of the given files could be read: "),
    ("- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes.", "- ✅ No findings against the project's rules and no pending callers."),
    ("no está indexado: no hay reglas contra las que revisar.", "is not indexed: there are no rules to review against."),
    ("no sigue el patrón: ", "does not follow the pattern: "), ("verbo en inglés; el proyecto nombra en español", "English verb; the project names in Spanish"),
    ("verbo en español; el proyecto nombra en inglés", "Spanish verb; the project names in English"),
    ("` donde el proyecto usa `", "` where the project uses `"), ("el verbo va al principio", "the verb goes first"),
    ("el verbo va al final", "the verb goes last"), ("; el proyecto usa ", "; the project uses "),
    (" (traduce también el resto del nombre)", " (translate the rest of the name too)"),
    ("**Patrón de nombres", "**Naming pattern"), ("(medido sobre ", "(measured over "), (" métodos): verbo ", " methods): verb "),
    ("al principio (", "first ("), ("al final (", "last ("), ("verbos en español", "Spanish verbs"), ("verbos en inglés", "English verbs"),
    ("Ejemplos: ", "Examples: "), ("**Verbo para cada acción** (usa este, no un sinónimo): ", "**Verb for each action** (use this one, not a synonym): "),
    ("(p. ej. ", "(e.g. "), (", el del módulo que tocas", ", the one of the module you touch"),
    ("usa `any`; el proyecto tipa fuerte (la mayoría no usa `any`).", "uses `any`; the project is strongly typed (most files do not use `any`)."),
    ("usa `console.*`; el proyecto usa su logger.", "uses `console.*`; the project uses its logger."),
    ("acceso a datos en el controller; va en service/repository.", "data access in the controller; it belongs in the service/repository."),
    ("query en el service; en este proyecto las queries van en el repository.", "query in the service; in this project queries go in the repository."),
    ("DTO sin validación `@Is*` (el proyecto valida los DTOs de entrada).", "DTO without `@Is*` validation (the project validates input DTOs)."),
    ("lo llaman también: ", "is also called by: "), (" — revisa que sigan funcionando con el cambio.", " — check they still work with the change."),
    ("y no se tocaron: actualízalos para cubrir el cambio.", "and were not touched: update them to cover the change."),
    ("tiene tests (", "has tests ("),
    ("## ✍️ Cómo nombrar lo que crees en ", "## ✍️ How to name what you create in "),
    ("(patrón medido en su propio código)", "(pattern measured on its own code)"),
    ("- Cada método nuevo sigue este patrón; `review_change` lo comprueba y señala el que no.",
     "- Every new method follows this pattern; `review_change` checks it and flags the ones that do not."),
    ("### ✍️ Cómo nombrar lo que crees ", "### ✍️ How to name what you create "),
    ("las tablas del proyecto van en minúsculas", "the project's tables are lowercase"),
    ("las tablas del proyecto van en ", "the project's tables are in "), ("las columnas del proyecto van en ", "the project's columns are in "),
    ("los ficheros del proyecto van en ", "the project's files are in "), ("las rutas del proyecto van en ", "the project's routes are in "),
    ("que llevan las tablas del proyecto", "that the project's tables carry"), ("que llevan los ficheros de ", "that the files in "),
    ("tabla `", "table `"), ("columna booleana `", "boolean column `"), ("columna `", "column `"), ("fichero `", "file `"), ("ruta `", "route `"),
    ("fecha con otro nombre; el proyecto usa ", "date with another name; the project uses "),
    ("clave foránea como `", "foreign key as `"), ("el proyecto las nombra sin prefijo", "the project names them without a prefix"),
    ("el proyecto las nombra con prefijo ", "the project names them with the prefix "), ("nombre en ", "name in "),
    ("sin el sufijo `", "without the suffix `"), ("sin el prefijo `", "without the prefix `"),
    ("en singular", "singular"), ("en plural", "plural"), ("en inglés", "English"), ("en español", "Spanish"),
    ("**Tablas** (medido sobre ", "**Tables** (measured over "), ("**Columnas** (medido sobre ", "**Columns** (measured over "),
    ("claves foráneas ", "foreign keys "), ("fechas ", "dates "), ("prefijo `", "prefix `"),
    ("**Columnas booleanas:** ", "**Boolean columns:** "), ("sin prefijo", "no prefix"), ("**Ficheros", "**Files"),
    ("**Sufijo por carpeta:** ", "**Suffix per folder:** "), ("**Rutas HTTP:** segmentos en ", "**HTTP routes:** segments in "),
    (", p. ej. ", ", e.g. "),
    # project memory (memory.py)
    ("## 🧠 Memoria del proyecto (Engram: lo que decidió el usuario)", "## 🧠 Project memory (Engram: what the user decided)"),
    ("_Lo decidido por el usuario manda sobre lo que se deduce del código._", "_What the user decided wins over what the code suggests._"),
    ("` está APLAZADA**", "` is POSTPONED**"), (" hasta el ", " until "), ("(decidido el ", "(decided on "),
    ("Esa fecha ya llegó: confirma con el usuario que ya se puede hacer.", "That date has arrived: confirm with the user that it can be done now."),
    ("Pregunta al usuario antes de empezar: ¿seguro que se hace ya?", "Ask the user before starting: are you sure it is done now?"),
    ("` ya está HECHA** (", "` is already DONE** ("),
    ("Comprueba con el usuario si se pide otra vez o es un cambio sobre lo hecho.", "Check with the user whether it is asked again or is a change on what was done."),
    ("` se CANCELÓ** (", "` was CANCELLED** ("), ("Pregunta antes de retomarla.", "Ask before resuming it."),
    ("** está en curso (desde ", "** is in progress (since "), ("** está pendiente (desde ", "** is pending (since "),
    (" Motivo: ", " Reason: "), ("- 📌 Decisión: ", "- 📌 Decision: "),
    ("# 🧠 Memoria de `", "# 🧠 Memory of `"), ("## Tareas", "## Tasks"), ("**🔵 En curso**", "**🔵 In progress**"),
    ("**🟡 Pendiente**", "**🟡 Pending**"), ("**⛔ Aplazado**", "**⛔ Postponed**"), ("**✅ Hecho**", "**✅ Done**"),
    ("**🚫 Cancelado**", "**🚫 Cancelled**"), ("## 📌 Decisiones", "## 📌 Decisions"),
    ("## ✍️ Convenciones del usuario (mandan)", "## ✍️ The user's conventions (they win)"),
    ("## 🔗 Relaciones entre proyectos", "## 🔗 Relations between projects"),
    ("_Sin memoria para `", "_No memory for `"), ("se guarda con `remember`._", "is saved with `remember`._"),
    (". Lo que el usuario decida (tareas, aplazamientos, conventions, relaciones entre proyectos) ",
     ". What the user decides (tasks, postponements, conventions, relations between projects) "),
    ("🧠 Guardado en la memoria de `", "🧠 Saved in the memory of `"), ("⚠️ No se guardó: ", "⚠️ Not saved: "),
    ("⚠️ Engram no está instalado: no hay memoria entre chats. ", "⚠️ Engram is not installed: there is no memory between chats. "),
    ("Posible relación: ", "Possibly related: "),
    ("Compruébalo con el código antes de preguntar al usuario.", "Check it against the code before asking the user."),
    ("⛔ CONFIRMAR CON EL USUARIO ANTES DE EMPEZAR (ver la memoria del proyecto) — ", "⛔ CONFIRM WITH THE USER BEFORE STARTING (see the project memory) — "),
    (" (convención del usuario)", " (the user's convention)"), ("(convención del usuario)", "(the user's convention)"),
    ("convención del usuario", "the user's convention"),
    ("🧠 Olvidado de la memoria de `", "🧠 Forgotten from the memory of `"), ("⚠️ No se pudo forget: ", "⚠️ Could not forget: "),
    ("⚠️ No hay nada en la memoria de `", "⚠️ There is nothing in the memory of `"), ("` que se parezca a (", "` that resembles ("),
    ("🧠 NOVUS RAG — revisión de ", "🧠 NOVUS RAG — review of "), (" fichero(s))", " file(s))"),
    ("✅ OK: compilador y patrones del proyecto.", "✅ OK: compiler and the project's patterns."),
    ("⚠️ SIN VERIFICAR: hay VERIFY_SKIP; el cambio NO está verificado. Lee reason= en el detalle antes de continuar.",
     "⚠️ NOT VERIFIED: there is a VERIFY_SKIP; this change is NOT verified. Read reason= in the details before continuing."),
    ("⛔ Commit bloqueado por NOVUS RAG. Corrige lo de arriba (cada ❌ trae el nombre a usar). Emergencia: git commit --no-verify",
     "⛔ Commit blocked by NOVUS RAG. Fix what is above (each ❌ comes with the name to use). Emergency: git commit --no-verify"),
    (" error(es) previos del compilador/linter fuera de tus líneas (no bloquean): líneas ",
     " earlier compiler/linter error(s) outside your lines (not blocking): lines "),
    ("⚠️ No se guardó: contradice la memoria de `", "⚠️ Not saved: it contradicts the memory of `"),
    (" Pregunta al usuario cuál vale; si es la nueva, vuelve a llamar con replace=True.",
     " Ask the user which one holds; if it is the new one, call again with replace=True."),
    ("` contradice `", "` contradicts `"), ("ya existe una entrada casi igual: «", "an almost identical entry already exists: «"),
    ("usa ese mismo título para actualizarla", "use that same title to update it"),
    ("## 📌 Lo que decidiste sobre los ficheros de esta tarea", "## 📌 What you decided about this task's files"),
    ("- 📌 Decisión sobre ", "- 📌 Decision about "), ("- ✍️ Convención del usuario sobre ", "- ✍️ The user's convention about "),
    ("- 🟡 Tarea abierta sobre ", "- 🟡 Open task about "), ("- 🔗 Relación sobre ", "- 🔗 Relation about "),
    ("ficheros: ", "files: "),
    ("## 🕰️ Por qué el código es así (historial de git de estos ficheros)", "## 🕰️ Why the code is like this (git history of these files)"),
    ("_Commits que explican algo (cuerpo o un porqué), no todos. Si un cambio contradice uno de estos motivos, pregunta antes._",
     "_Commits that explain something (a body or a reason), not all of them. If a change contradicts one of these reasons, ask first._"),
    ("` cambia el esquema con **migraciones** en `", "` changes its schema with **migrations** in `"),
    ("; la última `", "; the last one `"), (". Tablas de la tarea: ", ". Tables of the task: "),
    (". **Un cambio de columnas lleva una migración nueva** (", ". **A column change needs a new migration** ("),
    (") además de la entidad.", ") besides the entity."), ("con el mismo formato de fecha en el nombre", "with the same date format in the name"),
    ("con el mismo formato de nombre", "with the same name format"),
    ("- ⛔ Tarea aplazada sobre ", "- ⛔ Postponed task about "), ("🪝 hooks in ", "🪝 hooks in "),
    ("⚡ [Guía desde caché: la misma consulta y el mismo índice que la anterior; 0 llamadas al LLM]",
     "⚡ [Guide from cache: the same query and the same index as before; 0 LLM calls]"),
    ("⚠️ [Índice por detrás: `", "⚠️ [Index behind: `"), ("` está indexado en `", "` is indexed at `"),
    ("` ya está en `", "` is already at `"),
    (". Si acaba de entrar un merge, se está reindexando en segundo plano. Relee los ficheros que vayas a tocar antes de editarlos, o espera a que termine `novus-rag update`.]",
     ". If a merge just landed, it is being re-indexed in the background. Re-read the files you are about to touch before editing them, or wait for `novus-rag update` to finish.]"),
    ("🧭 Plan **", "🧭 Plan **"), ("** registrado en la memoria de `", "** saved in the memory of `"),
    ("⚠️ No se registró el plan: ", "⚠️ Plan not saved: "), ("⚠️ No se actualizó: ", "⚠️ Not updated: "),
    ("` actualizada", "` updated"), (" subtareas hechas.**", " subtasks done.**"), (" Modelos: ", " Models: "),
    ("| Subtarea | Estado | Modelo | Hilo | Commit |", "| Subtask | State | Model | Thread | Commit |"),
    ("**Pendiente:** ", "**Left:** "), ("**Plan completo.**", "**Plan complete.**"),
    ("_No hay un plan `", "_There is no plan `"),
    ("⛔ **Límite de intentos (", "⛔ **Attempt limit ("), ("**: deja de editar. ", "**: stop editing. "),
    ("Devuelve estos hallazgos al planificador: la subtarea queda bloqueada en la memoria.",
     "Hand these findings back to the planner: the subtask is blocked in the memory."),
    ("Pregunta al usuario cómo seguir con estos hallazgos.", "Ask the user how to go on with these findings."),
    ("_Intento ", "_Attempt "),
    # Implementation guide: fixed labels and prose still seen in English output
    ("Respuesta acotada", "Bounded response"), ("entregados de", "delivered of"),
    ("un resultado de tool no puede llevarla entera", "a tool result cannot carry the whole answer"),
    ("Lo que falta está en el índice, no en un fichero local: se pide con las consultas de abajo.",
     "What is missing is in the index, not in a local file: request it with the queries below."),
    ("sin rutas ni llamadas indexadas", "no indexed routes or calls"),
    ("Cuerpo completo:", "Full body:"), ("Restricción literal", "Literal constraint"),
    ("Expiración y TTL", "Expiry and TTL"),
    ("NO_DATA: no se recuperó evidencia directa de expiración.", "NO_DATA: no direct expiry evidence was found."),
    ("Ningún otro chunk de código de ", "No other code chunk of "),
    (": si es un endpoint, su consumidor es externo (ver relaciones entre proyectos).",
     ": if it is an endpoint, its consumer is external (see cross-project relations)."),
    ("evidencia débil: solo verificar, probablemente no se toca (ver 🎯 Proyectos a tocar y el mapa de propagación).",
     "weak evidence: verify only, probably not touched (see 🎯 Projects to touch and the propagation map)."),
    ("Regla: **las queries van en el repository**; el service orchestrator; el controller solo recibe el DTO y delega.",
     "Rule: **queries belong in the repository**; the service orchestrates; the controller only receives the DTO and delegates."),
    ("La lógica va en la capa **dominio/aplicación**; el adapter-in (controlador) solo delega y la persistencia va en el adapter-out (repositorio).",
     "Logic goes in the **domain/application** layer; the adapter-in (controller) only delegates and persistence goes in the adapter-out (repository)."),
    ("No se recuperó fichero de dominio: no metas lógica de negocio en el controlador sin confirmarlo.",
     "No domain file was recovered: do not put business logic in the controller without confirming it."),
    ("Tests existentes: ", "Existing tests: "),
    ("NO_DATA: no hay tests indexados para esta tarea; créalos junto al símbolo principal.",
     "NO_DATA: no tests are indexed for this task; create them next to the main symbol."),
    ("Mostrando ", "Showing "), (" comunidades", " communities"),
    (" de este bloque, omitidas por presupuesto de tamaño (la respuesta entera no cabe en un resultado de tool). Están en el índice.",
     " lines of this block, omitted for size budget (the whole answer does not fit in a tool result). They are in the index."),
    ("sección «", "section «"), ("» — search_novus_knowledge", "» — search_novus_knowledge"),
    ("Rol: Este módulo NestJS", "Role: This NestJS module"),
    # Literal-mode provenance notice (novus_mcp.py): the mark and every prose
    # fragment need an English pair; project names are data and stay untouched.
    ("FRESCURA NO VERIFICABLE", "FRESHNESS NOT VERIFIABLE"),
    ("— literal del índice]", "— literal from the index]"),
    ("Procedencia no verificable:", "Provenance not verifiable:"),
    ("el índice no identifica el repositorio físico de estas filas.",
     "the index does not identify the physical repository these rows came from."),
    ("No afirmo que estén al día ni que estén desfasados; relee `path:line` antes de editar.",
     "I do not claim they are current or stale; re-read `path:line` before editing."),
    ("La rama de ", "The branch of "),
    (" se eligió comparando el nombre del proyecto con la rama del cwd; eso no identifica el repositorio físico: dos repos con el mismo nombre no se distinguen.",
     " was selected by comparing the project name with the cwd branch; that does not identify the physical repository: two repos with the same name are indistinguishable."),
    (" es la última indexada, sin usar la rama del cwd; el nombre del proyecto no identifica el repositorio físico.",
     " is the latest indexed one, without using the cwd branch; the project name does not identify the physical repository."),
    ("Estas filas no son evidencia del HEAD actual.",
     "These rows are not evidence of the current HEAD."),
    ("Proyectos: ", "Projects: "),
    # Incomplete literal selection (novus_mcp.py): name every skipped project
    # and the reason. Project names are data; the prose needs an English pair.
    ("SELECCIÓN LITERAL INCOMPLETA — rama no resoluble",
     "INCOMPLETE LITERAL SELECTION — unresolvable branch"),
    ("Proyectos omitidos: ", "Omitted projects: "),
    # " Motivo: " is already mapped to " Reason: " above; this pair starts
    # after that prefix so the reason text still translates under EN.
    ("no se pudo resolver su rama; no se seleccionaron filas de ellos para no mezclar ramas. No afirmo que no tengan filas indexadas.",
     "their branch could not be resolved; no rows were selected from "
     + "them, to avoid mixing branches. I do not claim they have no indexed rows."),
    # Ambiguous bare stem (novus_mcp.py): a kebab token is declared as a
    # possible file, never selected. Candidate paths are data and stay as-is.
    ("STEM AMBIGUO, NO INCLUIDO", "AMBIGUOUS STEM, NOT INCLUDED"),
    ("  La query nombra ", "  The query names "),
    ((" sin extensión. No los he tratado como rutas: son prosa o símbolos "
      "ambiguos y no han aportado ningún cuerpo.\n"
      "  El índice contiene estas rutas con ese stem exacto (proyecto/ruta):"),
     (" without an extension. I did not treat them as paths: they are prose or "
      "ambiguous symbols and contributed no body.\n"
      "  The index has these paths with that exact stem (project/path):")),
    ("  Omitidas por el límite: ", "  Omitted by the cap: "),
    (" ruta(s) más con el mismo stem; no afirmo que falten en el índice.",
     (" more path(s) with the same stem; I do not claim they are missing "
      "from the index.")),
    (("  No afirmo que el token se refiera a alguna de ellas: cita la que quieras "
      "con extensión para traer su cuerpo literal."),
     ("  I do not claim the token refers to any of them: cite the one you want "
      "with an extension to bring its literal body.")),
]


def traducir(texto: str, idioma: str) -> str:
    if idioma != "en" or not texto:
        return texto
    for a, b in _ES_EN:
        texto = texto.replace(a, b)
    texto = re.sub(r"^(  \S+ \S+) en (\S+:\d+  ::)", r"\1 in \2", texto, flags=re.MULTILINE)   # rutas literales
    texto = re.sub(r"(_LANGUAGE: )inglés\b", r"\1English", texto)
    texto = re.sub(r"(_LANGUAGE: )español\b", r"\1Spanish", texto)
    texto = re.sub(r"(_LANGUAGE: )mixto\b", r"\1mixed", texto)
    texto = re.sub(r"\(\+(~?\d+) más\)", r"(+\1 more)", texto)
    texto = re.sub(r"\bCUMPLE\b", "COMPLIES", texto)
    texto = re.sub(r"\bVIOLA\b", "VIOLATES", texto)
    texto = re.sub(r"\b(\d+) de (\d+)\b", r"\1 of \2", texto)        # "0 de 9 ficheros"
    texto = re.sub(r"(`[^`\n]+`) en (`[^`\n]+`)", r"\1 in \2", texto)  # "`cancelOrder` en `src/...`"
    texto = re.sub(r"\) en (`[^`\n]+`):", r") in \1:", texto)
    return texto


_PROFUNDIDAD = contextvars.ContextVar("novus_i18n_profundidad", default=0)


def in_language(fn):
    """Decorador para herramientas async que devuelven texto: traduce al final según la config.

    Solo traduce la llamada MÁS externa: una tool que llama a otra (analyze_implementation_task →
    analyze_feature) analiza su salida por las marcas en español, y traducirla a medias la rompía."""
    @functools.wraps(fn)
    async def envuelta(*args, **kwargs):
        token = _PROFUNDIDAD.set(_PROFUNDIDAD.get() + 1)
        try:
            out = await fn(*args, **kwargs)
        finally:
            _PROFUNDIDAD.reset(token)
        if _PROFUNDIDAD.get() > 0:
            return out
        try:
            import novus_config
            return traducir(out, novus_config.output_language()) if isinstance(out, str) else out
        except (ImportError, AttributeError, ValueError):
            return out
    return envuelta


# ── Mensajes de la CLI y del pack (frases fijas; las partes variables quedan igual) ──────────────
CLI_ES_EN = [
    ("NOVUS RAG — configuración efectiva", "NOVUS RAG — effective configuration"),
    ("(no existe: valores por defecto)", "(missing: using defaults)"), ("(no existe)", "(missing)"),
    # Context-specific: the path and the suffix after the colon are user data.
    ("(no existe ", "(missing "),
    ("  claves        ", "  keys          "), ("  herramientas  ", "  tools         "), ("  idioma        ", "  language      "),
    ("[rama activa: ", "[active branch: "), ("también indexada: ", "also indexed: "),
    ("  ejecutores    modo ", "  executors     mode "), (" a la vez", " at a time"),
    ("mode multi, hasta ", "mode multi, up to "), ("mode solo, hasta ", "mode solo, up to "),
    ("  cadena prim.  ", "  chain primary "), ("  cadena resp.  ", "  chain fallback "),
    ("todas activas (", "all on ("), ("desactivadas: ", "disabled: "), ("cuenta(s) de OpenCode", "OpenCode account(s)"),
    ("repomix, graphify y git presentes", "repomix, graphify and git present"), ("FALTAN: ", "MISSING: "),
    ("Eliminado: ", "Removed: "), ("Ya existe ", "Already exists: "), (": no se toca.", " (left untouched)."),
    ("# Si el cliente no hereda tu shell, añade las variables NOVUS_* de tu entorno a su registro.",
     "# If the client does not inherit your shell, NOVUS reads ~/.novus-rag/ on its own; NOVUS_* vars in the registration win."),
    ("✅ Sin regresiones.", "✅ No regressions."), ("❌ Hay fallos: no des el cambio por bueno.", "❌ Failures: do not accept the change."),
    ("clientes: ", "clients: "), ("uso: ", "usage: "), ("seccion.clave valor", "section.key value"), ("seccion.clave", "section.key"),
    ("(desde la carpeta del proyecto)", "(from the project folder)"),
    ("ℹ️ No había MCP corriendo para el cliente", "ℹ️ No MCP running for client"), ("ℹ️ No había MCP corriendo", "ℹ️ No MCP was running"),
    ("Esto BORRA la base activa", "This DELETES the active base"),
    ("y sus caches; después hay que reindexar todos los proyectos.", "and its caches; every project must be reindexed afterwards."),
    ("Repite con --yes para confirmarlo.", "Repeat with --yes to confirm."),
    ("Error: La indexación falló. Se mantienen los archivos locales para revisión.", "Error: indexing failed. Local files are kept for review."),
    ("graphify no está instalado: se indexa sin comunidades del grafo.", "graphify is not installed: indexing without graph communities."),
    ("✅ Creado ", "✅ Created "), ("Entorno RAG-Ready. Archivos locales purgados.", "RAG-ready. Local files purged."),
    ("Mapa expuesto en la raíz: ./graph.json", "Graph exposed at the root: ./graph.json"),
    ("caches eliminados. El índice", "caches removed. The index"), ("quedó intacto: no hace falta reindexar.", "is intact: no reindex needed."),
    ("Nada que limpiar. El entorno ya estaba impecable.", "Nothing to clean."), ("No había caches que limpiar.", "No caches to clean."),
    ("La base activa es remota", "The active base is remote"), ("no se borra desde la CLI.", "it is not deleted from the CLI."),
    ("No hay repomix-output.xml aquí (genéralo con `novus-rag pack`).", "No repomix-output.xml here (create it with `novus-rag pack`)."),
    ("No se pudo detectar la rama. ¿Estás en un repo git?", "Could not detect the branch. Are you in a git repo?"),
    (" líneas", " lines"), ("MCP detenido", "MCP stopped"), ("Se relanza solo en la próxima consulta.", "It restarts on the next query."),
    ("Extrayendo mapa de: ", "Extracting graph from: "), ("Proyecto: ", "Project: "), ("Rama: ", "Branch: "),
    ("Rehaciendo grafo y comunidades", "Rebuilding graph and communities"),
    ("Hashes limpiados para re-indexación forzada", "Hashes cleared to force a reindex"),
    ("Summarizer cache eliminado (respuestas LLM del índice anterior).", "Summarizer cache removed (LLM answers from the previous index)."),
    ("y caches eliminados. Indexa de nuevo con `novus-rag sync` en cada proyecto.", "and caches removed. Reindex each project with `novus-rag sync`."),
    ("🗑️ Base ", "🗑️ Base "), ("Eliminando rastros locales (Transferred to RAG)...", "Removing local artifacts (transferred to the RAG)..."),
    ("Iniciando Sincronización Total: ", "Starting full sync: "), ("Indexando Grafo y Código...", "Indexing graph and code..."),
    ("Iniciando purga de artefactos locales...", "Purging local artifacts..."),
    ("(menos plans/, logs/ y demas descartes)", "(minus plans/, logs/ and other exclusions)"),
    ("ficheros de codigo, hermano de uno ya incluido", "code files, sibling of an included one"), ("ficheros de codigo", "code files"),
    ("omitido: el manifiesto de la raiz lo declara dependencia", "skipped: the root manifest declares it a dependency"),
    ("!= esperado", "!= expected"), ("verifica con ", "verify with "), ("Pack listo: ", "Pack ready: "),
    ("repomix fallo", "repomix failed"), ("No se indexa un pack a medias.", "A partial pack is not indexed."),
    ("repomix no está instalado", "repomix is not installed"),
    ("Documentacion del proyecto (se indexa como type=documentation):", "Project documentation (indexed as type=documentation):"),
    ("Autodetectados directorios de codigo fuera de la plantilla del stack:", "Auto-detected code directories outside the stack template:"),
    ("Detectando firma tecnológica del proyecto...", "Detecting the project's tech stack..."),
    ("Falta configurar: ", "Not configured yet: "), (" y embeddings", " and embeddings"),
    ("Ejecuta `novus-rag init` para elegir proveedor y save la clave (en ", "Run `novus-rag init` to pick a provider and save the key (in "),
    ("Estructura: ", "Structure: "), ("sin package.json identificable", "no identifiable package.json"), (" Detectado", " detected"), ("Empaquetando lógica vital (Inclusión Forzada): ", "Packing (forced includes): "),
    ("Sin plantilla de stack conocida; empaquetando todo el repo con exclusiones...", "No known stack template; packing the whole repo with exclusions..."),
    ("(sin plantilla de stack: fallback total)", "(no stack template: whole repo)"), ("(todo el repo menos las exclusiones)", "(whole repo minus exclusions)"),
    # Demo-facing CLI: sync, doctor and bounded-answer lines
    ("Purga completada. ", "Purge complete. "), (" artefacto eliminado.", " artifact removed."),
    (" artefactos eliminados.", " artifacts removed."),
    ("graph.json cambió: reindexando comunidades...", "graph.json changed: reindexing communities..."),
    ("[Graphify] falló: el grafo no se actualizó", "[Graphify] failed: the graph was not updated"),
    ("(no hay graph.json: se indexa sin comunidades).", "(no graph.json: indexing without communities)."),
    ("Se indexa sin refrescar el grafo; el resto del sync continúa.",
     "Indexing without refreshing the graph; the rest of the sync continues."),
    ("HOME proceso", "process HOME"), ("Home NOVUS", "NOVUS home"), ("DB efectiva", "effective DB"),
    ("modelo/dim.", "model/dim."),
    ("Cobertura del índice no disponible", "Index coverage not available"),
    ("Evidencia estructural:", "Structural evidence:"), ("archivos publicados", "files published"),
    ("Código (archivos)", "Code (files)"), ("Código (chunks)", "Code (chunks)"),
    ("INTENT (archivos)", "INTENT (files)"), ("Snapshot LanceDB", "LanceDB snapshot"),
    ("Dimensión incompatible: índice", "Incompatible dimension: index"),
    ("Modelo del índice: hay registros heredados sin identificador de modelo.",
     "Index model: there are legacy records without a model identifier."),
    ("preparando…", "preparing…"),
    ("Respuesta acotada", "Bounded response"), ("entregados de", "delivered of"),
    ("un resultado de tool no puede llevarla entera", "a tool result cannot carry the whole answer"),
    ("Lo que falta está en el índice, no en un fichero local: se pide con las consultas de abajo.",
     "What is missing is in the index, not in a local file: request it with the queries below."),
    ("sin rutas ni llamadas indexadas", "no indexed routes or calls"),
    ("Cuerpo completo:", "Full body:"), ("Restricción literal", "Literal constraint"),
    ("Ningún otro chunk de código de", "No other code chunk of"),
    (": si es un endpoint, su consumidor es externo (ver relaciones entre proyectos).",
     ": if it is an endpoint, its consumer is external (see cross-project relations)."),
    ("evidencia débil: solo verificar, probablemente no se toca (ver 🎯 Proyectos a tocar y el mapa de propagación).",
     "weak evidence: verify only, probably not touched (see 🎯 Projects to touch and the propagation map)."),

    # ── Runtime CLI/index messages that used to be translated only by the
    #    demo-wheel patch. They are now translated by the product itself via
    #    print_i18n()/cli(). Every pair is a full human-readable phrase (or an
    #    explicitly invoked value); no blanket single-word substitution of
    #    identifiers, paths, model names or index content is intended.
    ("✅ Pack nativo listo: ", "✅ Native pack ready: "), (" ficheros.", " files."),
    # Anchored at the printed prefix so a user path/file named "Añadido" or
    # "Eliminado" stays exactly as the user wrote it.
    ('✅ Añadido "', '✅ Added "'), ('✅ Eliminado "', '✅ Removed "'),
    ('" a [index] exclude en ', '" to [index] exclude in '),
    ('" de [index] exclude en ', '" from [index] exclude in '),
    ("No se pudo actualizar ", "Could not update "),
    ("   (no había nada que cambiar: ya estaba en el estado pedido)",
     "   (nothing to change: already in the requested state)"),
    ("📦 pack nativo: ", "📦 native pack: "), (" ficheros, ~", " files, ~"),
    (" tokens (estimado)", " tokens (estimated)"),
    ("  (o: pipx install graphifyy; ./install.sh lo hace solo)",
     "  (or: pipx install graphifyy; ./install.sh does it)"),
    ("Comprobaciones de review_change y del pre-commit:",
     "review_change and pre-commit checks:"),
    ("  🚦 Milestone: completo — todo queryable.",
     "  🚦 Milestone: complete — everything queryable."),
    ("  🚦 Milestone: listo para programar — el resto continúa en segundo plano.",
     "  🚦 Milestone: ready to code — the rest continues in the background."),
    ("  🧠 Cobertura del último checkpoint: ", "  🧠 Last-checkpoint coverage: "),
    (" chunks vectorizados)", " vectorized chunks)"),
    ("  ⏳ ETA estimado: ", "  ⏳ Estimated ETA: "),
    (" — solo núcleo seleccionado; el resto se consulta por código",
     " — selected core only; the rest is searched through code chunks"),
    ("calculando… (aún sin muestras suficientes)",
     "calculating… (not enough samples yet)"),
    (" vía ", " via "),
    # The status line prints "(sin modelo)" without quotes; keep the whole
    # marker so a model identifier containing it is never rewritten.
    ("(sin modelo)", "(no model)"),
    ("  servidor      ", "  server        "), ("max_concurrent libre",
     "max_concurrent free"),
    (" exclusiones propias", " custom exclusions"),
    ("graphify y git presentes", "graphify and git present"),
    ("  telemetría    ", "  telemetry     "),
    ("llamadas al RAG, ", "RAG calls, "),
    ("señales de FS, ratio review/edit ", "FS signals, review/edit ratio "),
    ("no available (", "unavailable ("),
    ("telemetría: no se pudo registrar staged_review:",
     "telemetry: could not record staged_review:"),
    # The telemetry value follows the already-translated "  telemetry     "
    # prefix above. Translate the full "label + value" phrase, never the bare
    # word: "libre", "activa" and "desactivada" may be parts of a user path,
    # branch or model identifier and must survive verbatim.
    ("telemetry     activa", "telemetry     active"),
    ("telemetry     desactivada", "telemetry     inactive"),
    ("READY — listo para programar | cobertura semántica: ",
     "READY — ready to code | semantic coverage: "),
    ("(cobertura semántica ", "(semantic coverage "),
    ("LLM no available: se indexa sin resumenes (solo AST).",
     "LLM not available: indexing without summaries (AST only)."),
    ("LLM no available: no hay OPENCODE_API_KEY configurada.",
     "LLM not available: no OPENCODE_API_KEY configured."),
    ("   Indexado abortado para no degradar el indice.",
     "   Indexing aborted to avoid degrading the index."),
    ("   Añade una key en ~/.novus-rag/.env (OPENCODE_API_KEY=...) o usa --progressive para fase AST-only.",
     "   Add a key to ~/.novus-rag/.env (OPENCODE_API_KEY=...) or use --progressive for AST-only."),
    ("Error listando proyectos:", "Error listing projects:"),
    ("💾 Base de datos:", "💾 Database:"),
    # Exact template/value aliases from the CLI source, kept so the runtime
    # regression audit can prove coverage of the old demo-patch strings. They
    # are literal pairs, never general word substitutions.
    (" vía {emb_url}", " via {emb_url}"),
    ("NOVUS_MAX_CONCURRENT libre", "NOVUS_MAX_CONCURRENT free"),
    (" (Enter = conservar)", " (Enter = keep)"),
    ("Clave OPENCODE_API_KEY_{n} — se crea en OpenCode: Settings → Account → Personal API keys (no se muestra)",
     "OPENCODE_API_KEY_{n} key — create it in OpenCode: Settings → Account → Personal API keys (hidden)"),
    # cmd_eval preflight: full phrases so the install commands (paths, flags and
    # model ids) are never partially rewritten. Written in Spanish, translated
    # by print_i18n() like every other CLI message.
    ("❌ novus-rag eval necesita un checkout con las fuentes: el wheel no incluye test/.",
     "❌ novus-rag eval needs a source checkout: the wheel does not include test/."),
    ("❌ novus-rag eval necesita pytest (extra dev), que no es dependencia de release.",
     "❌ novus-rag eval needs pytest (dev extra), which is not a release dependency."),
    ("Ejecútalo desde un checkout con las fuentes: uv sync --extra dev && uv run novus-rag eval (o: pip install -e '.[dev]' && novus-rag eval)",
     "Run it from a source checkout: uv sync --extra dev && uv run novus-rag eval (or: pip install -e '.[dev]' && novus-rag eval)"),
    # Deliberately NOT in this table: bare "archivos", "patrones",
    # "no instalado" and "pendiente". They used to be global replacements, so a
    # user path, branch or model id containing those words was rewritten in
    # English. The call sites that print them as standalone literals now call
    # cli_value() explicitly (see below).
]


# Exact standalone CLI values, translated only when a call site passes the
# known literal. Never used as a substring replacement on arbitrary output.
CLI_VALUES_ES_EN = {
    "archivos": "files",
    "patrones": "patterns",
    "no instalado": "not installed",
    "pendiente": "pending",
}


def cli_value(valor: str) -> str:
    """Translate a known CLI value without ever rewriting user data.

    ``cli()`` runs over whole formatted lines, which may contain paths, model
    ids, branches or check names supplied by the user. A bare word in that
    table is therefore unsafe. Call this only for a literal the code itself
    chose (``cli_value("patrones")``), never for a value read from disk or from
    the user.
    """
    try:
        import novus_config
        if novus_config.output_language() == "es":
            return valor
    except (ImportError, AttributeError, ValueError):
        return CLI_VALUES_ES_EN.get(valor, valor)
    return CLI_VALUES_ES_EN.get(valor, valor)


def cli(texto: str) -> str:
    """Traduce un mensaje de la CLI al idioma configurado (por defecto inglés)."""
    try:
        import novus_config
        if novus_config.output_language() == "es":
            return texto
    except (ImportError, AttributeError, ValueError):
        return texto
    for a, b in CLI_ES_EN:
        texto = texto.replace(a, b)
    return texto


def print_i18n(*args, **kwargs):
    import builtins
    builtins.print(*(cli(a) if isinstance(a, str) else a for a in args), **kwargs)
