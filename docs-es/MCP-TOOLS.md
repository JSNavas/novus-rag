[← Volver al README](../README.es.md)

# 🧠 Tools del MCP

El servidor expone doce herramientas técnicas neutrales: `search_novus_knowledge`, `novus_latency_summary`,
`novus_rag_contract`, `list_indexed_projects`, `analyze_implementation_task`, `remember`, `forget`,
`project_memory`, `verify_task`, `review_change`, `analyze_feature` y `get_cached_context`, además de sus modos de respuesta,
el catálogo de intents y los tests que las protegen. Las antiguas herramientas de orquestación `register_plan`, `update_subtask` y `plan_status` se retiraron y ya no existen; el MCP es una herramienta técnica, no un orquestador obligatorio.

Cada herramienta declara las cuatro pistas del MCP (`readOnlyHint`, `destructiveHint`,
`idempotentHint`, `openWorldHint`) según su handler real. Una consulta que escribe telemetría o caché
local **no** se anuncia como de solo lectura; `forget` es la única destructiva. Así los directorios
que exigen pistas explícitas pueden listar el servidor.

En latencia: una `search_novus_knowledge` con resumen cuesta ~2 min de mediana (el modelo manda;
la recuperación en LanceDB es ~1 s). Si ya conoces el fichero o el símbolo, pasa `literal=True` para
obtener el texto indexado sin llamar al modelo. Las claves de caché se normalizan para mayúsculas,
acentos y puntuación final, así que pequeñas diferencias de redacción siguen dando *hit*.

## `novus_latency_summary(name=None, project=None, as_text=False)` — medido, no supuesto

Devuelve las muestras locales registradas para las llamadas completadas: milisegundos de
caché/recuperación/triage/proveedor, bytes de respuesta y totales. Solo contiene números, nunca
prompts, rutas ni contenido de ficheros. Un resultado vacío significa que no hay medición,
**no** que el coste sea cero. Úsalo antes de afirmar un ahorro de tokens o latencia; compara la
misma tarea y modelo con y sin índice.

## `analyze_implementation_task(task, projects=None, role=None)` — de la tarea real al plan de cambio

Recibe el texto del ticket tal cual. Devuelve, en este orden:

| Sección | Qué trae |
|---|---|
| 🧠 Memoria del proyecto | lo que Engram recuerda de la tarea (aplazada, hecha, cancelada, pendiente; decisiones) y de sus ficheros; un ⛔ hace que la guía diga "confirmar con el usuario antes de empezar" |
| 🧭 Dónde vive cada concepto | término de la tarea → identificadores reales con `ruta:línea`, rutas HTTP y tablas con su modelo (tienda → `store`; la jerga del proyecto, como "power up" → `consumable`, se aprende de su índice) |
| 🎯 Proyectos a tocar | principal / afectado / débil / sin evidencia, con su identidad declarada y su rol por evidencia |
| 🗄️ Esquema actual | columnas reales de las tablas de la tarea; avisa si una tabla vive en varios proyectos; dice cómo cambia el esquema el proyecto (carpeta de migraciones, la última, cuál crea cada tabla y el nombre de la siguiente) |
| ⚙️ ¿Código, configuración o infra? | por pieza (postgres, redis, cognito, s3, cookie, logs, cloudfront…) y por proyecto |
| 🧭 Entradas, TTL y búsquedas exactas | puntos de entrada alternativos con sus límites, evidencia literal de expiración/TTL (`expireat`, `endDate`, `ttl`…) y la query exacta para cada cuerpo, convención de tests (Jest/e2e) o convención del proyecto que falte |
| 🧷 Atribución de la evidencia | cada operación pertenece al proyecto que la implementa; la configuración, al adaptador que la consume, no al servicio que nombra |
| 🔁 Mapa de propagación | llamadores (anclados a la clase si el nombre es ambiguo), ruta expuesta, quién la llama desde el front del mismo proyecto y de otros (o vía gateway), tablas y quién más las escribe y las **lee**, eventos (emisor, listeners, orden y registro), observers, componentes usados, llamadas salientes, dependencias del constructor, tests |
| 📌 Tarea frente a código | porcentajes y plazos de la tarea frente a las líneas actuales |
| 📄 Cuerpos literales | los métodos a modificar, del índice |
| 🔎 Ocurrencias de contexto (no son declaraciones) | llamadas, palabras clave y palabras en prosa halladas en los snippets; se conservan en el mapa como evidencia, pero nunca se ofrecen como símbolo principal a editar |
| ✍️ Cómo nombrar lo que crees | el patrón de nombres propio del proyecto (métodos, tablas, columnas, ficheros, rutas) y las convenciones del usuario, que mandan |
| 🕰️ Por qué el código es así | commits de los ficheros de la tarea que explican algo (un cuerpo o un porqué; una PR mergeada con squash trae su descripción), leídos de git al consultar |
| 📏 Reglas por mayoría | tipado, logging, capas, errores, DTOs, idioma — medidos sobre todo el proyecto y propios del framework (NestJS, Symfony, Laravel) |
| 🗺️ Plan de 9 puntos | símbolo principal, ficheros, convenciones, impacto, tests, pasos en orden |

```python
analyze_implementation_task(
    "Aplicar un 25% de descuento a los pedidos de clientes frecuentes durante 24 h",
    projects=["orders-api", "orders-cache-api", "admin-cms-api"], role="planner")
```

**Planificador: implementación existente.** Con `role="planner"` (o una pregunta/petición de plan) y
una petición de implementación, la tool comprueba antes si un método de dominio ya la implementa. Para
bloquear, el **nombre** del candidato debe expresar la **acción** pedida (`mostrar`/`get`, `actualizar`,
`ver`…) y entre su nombre y su cuerpo debe cubrir **todos los atributos pedidos** de la tarea, con
evidencia literal del cuerpo. Las familias de acción son pequeñas y del mismo sentido: aprobar no es
rechazar, reembolsar no es cobrar y recibir no es enviar; solo cuenta la **acción principal** de la
tarea, de modo que los sustantivos que también son verbos no la ensanchan. Si no hay acción evidenciada,
la tool avisa y continúa. La comparación es por token exacto: `read` no coincide con `already`. Si
el candidato cubre solo una parte (existe el estado del envío pero no el número de seguimiento pedido),
devuelve un **aviso bilingüe que no bloquea** y la guía se construye igual; si lo implementa todo,
devuelve el símbolo, la evidencia literal y la pregunta *«¿es esto lo que querías o algo adicional?»*
— sin guía. Enseña al usuario la pregunta bloqueante; si es adicional, vuelve a llamar con la parte
que falta como tarea nueva. Con `role="executor"` la guía se construye siempre, porque el ticket ya
está aprobado. El rol explícito manda sobre un ticket en el texto.

**El símbolo a editar debe ser una declaración.** La guía solo recomienda un símbolo principal
cuando un snippet o el índice muestran una declaración real (`def`/`class`, una función/clase/variable
de JS/TS, una función de PHP/Go). Una llamada como `print(...)`, un manejador como `except:`, una
palabra clave o una palabra que solo aparece en prosa se conserva en el mapa como ocurrencia de
contexto: es evidencia sobre el código, no un punto de edición. Los ficheros de otros proyectos y los
de configuración también se conservan como contexto, sin inventar símbolos con ellos.

**Peticiones estratégicas.** Con `role="planner"`, una petición amplia (estrategia, roadmap, trending,
estrellas, plan de lanzamiento) sin fichero concreto ni verbo de implementación devuelve
`🗺️ Contexto para el plan` en lugar del plan de 9 puntos: evidencia y pendientes, sin símbolo de
edición. Estas guías usan su propia clave de caché, así que no reutilizan una guía de edición anterior
para el mismo texto.

**Peticiones documentales declaradas.** Solo una **declaración explícita** convierte la petición
del planificador en `🗺️ Contexto para el plan` sin símbolo de edición: el usuario califica el
encargo como documental («encargo documental», «petición documental», `documentary task`,
`documentary request`). Una cláusula que solo dice que no se pide cambiar código («no se pide
cambiar código», `no code changes requested`) significa que no se edita, no que la intención sea
documental, así que conserva la guía normal incluso con un verbo de corrección. Los nombres, rutas y
extensiones documentales **no** son declaraciones: «MongoDB documents» es dato de dominio y
«config.txt» es entrada del parser, así que ambos siguen la guía normal. Tampoco lo son los verbos
`lee`/`revisa`/`consolida`/`resume` ni sustantivos como planes, notas, memoria o informes. No hace
falta reconocer toda petición documental: ante incertidumbre se usa la guía normal con su
incertidumbre. Una petición que además pide corregir o crear código conserva su símbolo de edición
real. Estas guías también usan una clave de caché propia.

**Planificador: plan ya existente.** Antes de construir la guía de 9 puntos, la tool busca un plan
indexado bajo `docs/` cuyo nombre de fichero termine en `plan`, `roadmap` o `propuesta` y cuya ruta
comparta términos relevantes con la tarea. Si hay uno, responde en segundos (una consulta local,
sin LLM) con la ruta, un resumen y las decisiones abiertas que el plan declara, y pregunta si
trabajar sobre ese plan o generar uno nuevo. Ni guía ni código. Se desactiva con
`NOVUS_PLAN_PREFLIGHT=0`.

**Guía en caché.** El mismo texto de tarea sobre los mismos proyectos y el mismo índice devuelve la
misma guía al instante (`⚡ Guía desde caché … 0 llamadas al LLM`), para cualquier agente: la caché
está en disco y la comparten todos los servidores del RAG. Cualquier reindexado cambia la clave, y la
memoria del proyecto se recalcula siempre. Un planificador pone su llamada exacta en el encargo de
cada subagente, así que todos parten de lo que vio el planificador (medido: 43,9 s la primera vez,
3,5 s la segunda). Cada guía, venga o no de caché, comprueba además que el índice sigue describiendo
la rama: entre un merge y el final del `novus-rag update` en segundo plano, avisa arriba de que el
índice va por detrás y de qué commits difieren, para que el agente relea los ficheros que va a tocar.
Las guías de más de una semana se borran.

**Modo literal para un conjunto de edición conocido.** `search_novus_knowledge(..., literal=True)`
con rutas de fichero explícitas devuelve su texto literal indexado en una sola respuesta y **no
llama al resumidor**: un bloque de contexto pequeño en lugar de varias lecturas de fichero que el
agente conservaría en su contexto. Una consulta literal de símbolo (`body of X`,
`show me the snippet of X`) también se resuelve sin ruta: entrega primero el cuerpo declarante y como
mucho un bloque extra marcado como contexto adicional; si la respuesta se recorta, incluye el comando
exacto de continuación (misma consulta, siguiente offset, bloques y bytes restantes). Nunca inventa
contenido; una consulta literal sin ruta ni símbolo identificable lo dice, y las preguntas abiertas
siguen usando la búsqueda normal.

**La frescura literal se verifica por sello de commit.** Para el proyecto cuya rama se eligió
comparando con el cwd, el `commit_sha` de las filas se compara con el HEAD de esa rama con el mismo
`git rev-parse` que usa el modo normal: no se lee ningún fichero ni se llama al modelo. Si coincide,
emite `✅ FRESCURA VERIFICADA` con el sha corto. Si no coincide, manda `[mcp] stale_policy`: `warn`
(por defecto) responde con las filas indexadas y un aviso que muestra ambos commits, mientras que
`refuse` rechaza con `⛔ [FRESCURA RECHAZADA — La rama se movió]` y ambos commits, y esas filas no
deben usarse como evidencia. Los proyectos sin HEAD comparable (un proyecto foráneo, o una rama de
otro worktree) conservan una nota breve y neutra: `⚠️ [FRESCURA NO VERIFICABLE — literal del índice]`.

**Un solo estado por cuerpo.** Un cuerpo de código se declara incluido (cuerpo literal entregado),
recortado (solo firma, con una query `Lanzar:` exacta), recuperado por nombre exacto o ausente, con
clave (símbolo, `ruta:línea`). Un cuerpo ya entregado nunca se vuelve a listar como omitido y no se
sugiere otra consulta para él; un homónimo en otro fichero conserva su propio estado. La telemetría
local registra por separado caché, recuperación, triage y proveedor, además de los bytes de la
respuesta, con una muestra acotada por llamada; las llamadas canceladas no se registran. No se añade
ningún plazo automático.

**Las guías largas no se cortan en silencio.** Cuando el informe supera el presupuesto del cliente, la
respuesta se compacta y el informe completo se escribe en un fichero temporal cuya ruta va en la
cabecera (`⚠️ Respuesta compacta · Archivo completo: …`), para que el agente pueda continuar sin perder
el resto.

Evalúala con tus propias tareas reales: `test/eval_local_cases.py` (lee
`~/.novus-rag/casos_reales.json`, fuera del repo) o `novus-rag eval`.

### Modo comparación

Si la tarea nombra dos proyectos indexados y pide comparar ("cómo se hacía antes en
`legacy-payments` frente a cómo se procesa ahora en `payments-service`"), la respuesta es una
comparación por proyecto: candidatos, endpoints, tablas y cuerpos literales de cada lado, y los
conceptos **sin rastro** en uno de ellos. No incluye plan de implementación.

## `analyze_feature(feature_name, projects=None, mode="map", sections=None)` — macro en paralelo

La tool por defecto para una tarea de feature. Devuelve las secciones que un agente suele necesitar
antes de implementar.

**Tabla de decisión — elige por coste, no por costumbre:**

| modo | coste | qué da |
|---|---|---|
| `map` (barato) — **DEFAULT** | segundos | el MISMO mapa que `full` pero SIN los modelos: mismas secciones, filas literales del índice con `path:line`, **cero llamadas a `llm.complete`**. Entrega evidencia: NO inventa relaciones entre ficheros. La síntesis cross-file es opcional y tiene coste. |
| `full` (caro) | minutos | el informe actual con resumen por modelo (narrativa cross-file). Solo si pides explícitamente narrativa/map, o para el primer reconocimiento de un repo desconocido. |
| `fast` (rápido) | rápido | EXCLUYE secciones: solo las de `sections=[...]` (o `NOVUS_ANALYZE_SUBQUERIES`). Sí resume esas secciones. |

No confundas los nombres: **barato = `map`** (todas las secciones, sin modelo),
**rápido = `fast`** (subconjunto de secciones), **caro = `full`** (con modelo).
`mode="map"` no es el flag interno `map_only` de la búsqueda multi-proyecto: son mecanismos
distintos. Después de un bundle `map`, NO llames a `search_novus_knowledge` con resumidor sobre una
pregunta amplia: cada una cuesta ~2 min y encadenarlas es el antipatrón. Toma una ruta del bundle y usa
`literal=True` (sin modelo, ~1 s), o pide otra sección con `mode="fast"`. El resumidor (`full` o una
búsqueda normal) solo para narrativa cross-file explícita o el primer reconocimiento de un repo
desconocido. Nadie espera cinco minutos.

| Parámetro | Valores válidos | Descripción |
|---|---|---|
| `feature_name` | string | Nombre del dominio, clase principal o flujo. P. ej. `"inventario"`, `"InventoryService"`, `"credit purchase flow"`, `"password reset"`. |
| `projects` | `None` · `["proj"]` | Omitido → directorio actual. Un nombre → ese proyecto. |
| `mode` | `"map"` · `"full"` · `"fast"` | `map` (barato, default: todas las secciones, filas literales, sin modelo), `full` (caro, opt-in), `fast` (rápido, solo `sections`). |
| `sections` | `None` · lista de nombres | `business`, `conventions`, `architecture`, `deps`, `snippets`, `tables`, `urls`. Acota `fast` (y `map`); sin lista manda `NOVUS_ANALYZE_SUBQUERIES`. |

**Devuelve 7 secciones en orden:**

| Sección | Origen interno | Qué trae |
|---|---|---|
| 🧠 `BUSINESS RULES` | subconsulta `intent=business` | Texto exacto de los documentos de reglas de negocio del proyecto (`docs/`) sobre el tema |
| 📐 `CONVENTIONS` | subconsulta `intent=conventions` | Patrones del proyecto (naming, capas, inyección, errores) |
| 🕸️ `ARCHITECTURE` | subconsulta `intent=architecture` | Comunidades del grafo, matriz técnica, flujo de punta a punta |
| 🔗 `DEPENDENCIES` | subconsulta `intent=deps` | Qué inyecta cada servicio relacionado en su constructor |
| 📦 `SNIPPETS` | subconsulta `intent=snippets` | El método central: firma real del índice + `[CUERPO LITERAL → path:line]`. El código va aparte en 📎 `CUERPOS LITERALES`, byte a byte desde el índice — el summarizer nunca redacta cuerpos |
| 🗄️ `TABLAS DB Y ESQUEMA` | subconsulta `intent=tables` | Tablas con columnas, tipos, PK (compuesta incluida), FKs y qué método escribe cada una |
| 🔍 `ARCHIVOS Y RUTAS` | subconsulta `intent=urls` | Dónde vive cada pieza y los endpoints HTTP implicados |

Las secciones que devuelven `NO_DATA` se omiten. Cada subconsulta mantiene su intent estricto y sus
reglas contra alucinaciones; las secciones nunca se mezclan en un único prompt. En modo `map`
(barato) los mismos encabezados contienen **filas crudas del índice** (`path:line` + texto literal
entre cercos) en vez de prosa del modelo; `full` (caro) y `fast` (rápido) mantienen el formato
resumido que se muestra abajo.

**En `full`/`fast`, el silencio es para la sección vacía, no para la que contesta otra cosa.** Esos
modos llevan en la cabecera la **rama y la fecha del índice** y declaran arriba —una vez— si una
palabra clave de la feature tiene **cero coincidencias** ahí. Una keyword sin coincidencia solo
significa que esa subconsulta no la recuperó: no recuperado no es lo mismo que no indexado, y
tampoco es ausencia comprobada; por sí sola no pide reindexar. Confirma con `literal=True` sobre una
ruta real del bundle antes de declarar GAP. `map` retorna antes: su cabecera trae la rama y el
recuento de filas literales, y `⚠️ Sin filas indexadas para esas secciones; no se inventa contenido.`
significa que no se recuperaron filas, no que el índice esté vacío ni que el elemento falte.

```
🎯 [ANALYZE_FEATURE | project=notes-app | rama=main | indexed=2026-11-02 | feature='note templates' | sections=6/7 | dt=32.0s]
⚠️ Sin coincidencias de keyword para 'templates' en las filas recuperadas (notes-app::main, 577
   chunks); el contexto cercano no es la feature pedida. No recuperado no es lo mismo que no
   indexado ni que ausencia comprobada; confirma con `literal=True` sobre una ruta real del bundle
   antes de declarar GAP.
```

**En `full`/`fast`, cuando no vuelve ninguna fila la respuesta sigue listando los vecinos más
cercanos del índice por similitud vectorial:**

```
🧭 LO MÁS CERCANO QUE SÍ ESTÁ INDEXADO (por similitud, no es una respuesta):
  archivos:    src/client/components/TagPicker.tsx, src/server/tags.repo.ts, …
  símbolos:    setTagsForNote, deleteTag, updateTag, …
  comunidades: 3, 6

  Reformula con uno de esos nombres en vez de abrir ficheros. Ej.:
    search_novus_knowledge("architecture of setTagsForNote", projects=["notes-app"])
```

Por qué: el contrato mantiene al agente fuera del filesystem, y un vecino ofrece una siguiente
consulta barata (un embedding, sin llamada al LLM) en vez de dejarlo sin movimiento legal. `map`
ya trae filas literales con `path:line`, así que esta pista de vecinos corresponde solo a los modos
con resumen.

**`analyze_feature` o `search_novus_knowledge`:**

| Caso | Tool correcta | Por qué |
|---|---|---|
| "Implementa una regla nueva en el flujo de X" | `analyze_feature("X")` (map/barato) | Toca ≥2 secciones; 1 llamada en vez de 5, sin modelo |
| "Muéstrame el snippet del método Y" | `search_novus_knowledge("snippet of Y")` | Una sola sección |
| "Qué tablas escribe Z" | `search_novus_knowledge("tables of Z")` | Una sola sección |
| "Audita el módulo de pagos" | `analyze_feature("payments")` | Necesita business + arquitectura + deps |
| "Refactoriza OrderService" | `analyze_feature("OrderService")` | Necesita convenciones + arquitectura + snippet |

Observado (mismo prompt, 4 corridas): la cadena en serie de 5 búsquedas tardaba
110 s; `analyze_feature` tarda 70 s (**-36%**) con **1** llamada al MCP en vez de 5, al mismo coste
de LLM. La salida de ejemplo de arriba es de un proyecto más pequeño (`dt=32.0s`), así que no son la
misma ejecución.

## `review_change(paths, project=None, root=None, probe=None)` — una revisión independiente tras editar

Independiente y opcional tras una edición; puede llamarse antes de dar una tarea por terminada. Una llamada, cuatro partes:

1. **Compilador / linter** del proyecto sobre cada fichero (`tsc`, `eslint`, `phpstan`, `ruff`, o `mypy` si falta `ruff`):
   `[VERIFY_OK]`, `[VERIFY_FAILED]` con los errores tal cual, o `[VERIFY_SKIP] reason=…` (un
   verificador ausente es un falso verde: instálalo). El veredicto del pre-commit nunca dice `OK`
   sobre un `VERIFY_SKIP`: termina con `SIN VERIFICAR` y te manda a leer `reason=`.
2. **El patrón de nombres del propio proyecto**, medido sobre su índice (uno por lenguaje):
   - métodos: idioma del verbo, verbo al principio o al final (`editarUsuario` vs
     `usuarioEditar`), el verbo que usa para cada acción (`eliminar` vs `borrar`), estilo;
   - tablas y columnas: estilo, plural/singular, idioma, prefijo, claves foráneas (`user_id` /
     `userId` / `id_usuario`), fechas (`created_at` / `fecha_creacion`), booleanas (`is_active` /
     `activo`);
   - nombres de fichero (kebab/camel/Pascal): componentes (`.tsx`/`.jsx`/`.vue`) y scripts/utils
     (`.ts`/`.js`) se miden por separado, para que un util camelCase no se fuerce a PascalCase por
     los componentes; el sufijo de cada carpeta (`dto/` → `*.dto.ts`) y
     los segmentos de las rutas (`/user-balances`).
   Cada nombre nuevo que lo rompe trae el nombre a usar. Los nombres que ya están en el índice no
   se vuelven a juzgar, y solo se juzgan las líneas que tocó el cambio (sin commitear frente a
   `HEAD`, o el último commit si ya está commiteado), igual que el pre-commit.
3. **Reglas por mayoría e impacto:** `any` donde el proyecto tipa fuerte, `console.*` donde manda
   el logger, consultas fuera del repository, acceso a datos en el controller, DTOs sin validación,
   **llamadores** del código cambiado que no se editaron y **tests** sin actualizar.
4. **Higiene, seguridad y operaciones** (`qa_review.py`), también solo sobre las líneas cambiadas:
   - higiene: claves en el código (con la forma de las de cada proveedor, o un nombre de clave con
     un literal largo), un `.env` real en el cambio, una variable de entorno que se lee y no está
     en el `.env.example` del proyecto, una rama con un prefijo que el proyecto no usa;
   - seguridad, por línea: SQL con valores pegados al texto (las plantillas con etiqueta como
     `` sql`…` `` van parametrizadas y pasan), verificación TLS desactivada, `eval` /
     `new Function`, HTML sin escapar en la página (un script en el perfil), comandos de shell
     construidos con variables, el texto del usuario dentro de las instrucciones de sistema de un
     modelo (inyección al chatbot);
   - seguridad, por ruta (sale si cambió cualquier línea de la ruta): un id de la URL buscado sin
     comprobar que es del usuario, un registro que toma el rol del cuerpo o copia el cuerpo entero,
     una ruta `/admin` sin comprobación de rol, un precio o importe que viene del cliente, un webhook
     de pago que no verifica la firma del proveedor, un cupón, saldo o stock que se lee y luego se
     escribe sin transacción (100 peticiones a la vez), un login sin límite de intentos, una subida
     de fichero que ni comprueba el tipo ni lo renombra (una web shell en una "foto");
   - además: un `.env` real que el `.gitignore` no cubre (cuando el cambio toca el `.gitignore` o un
     fichero de entorno), una ruta o una variable que falta en unos docs que sí listan las demás; el
     prefijo de la rama se mira una vez por commit, en el pre-commit;
   - consistencia documental (avisos no bloqueantes, nunca VERIFY_FAILED): un subcomando registrado
     en `novus_cli.py` que `docs/COMMANDS.md` o `docs-es/COMMANDS.md` no mencionan; un `docs/X.md`
     que cambia mientras su contraparte `docs-es/X.md` (o viceversa) existe pero no cambia; un subcomando
     que `novus_help.py` no cubre. Cada comprobación se omite en silencio si el doc no existe.
   - operaciones: restos de depuración (`debugger`, tests enfocados, `dd()` en PHP), un cambio de
     esquema fuera de la carpeta de migraciones del proyecto, una dirección local fija en el código
     de la aplicación, una base de datos borrada o vaciada desde la aplicación (un error, o un
     intruso, y se pierde todo), un error tragado en un `catch` vacío (semanas sin rastro de un fallo).
   El mensaje de commit lo revisa el hook `commit-msg`, contra el estilo de los últimos commits del
   repo (ver [OPERATIONS.md](OPERATIONS.md)).
   Lo que usa cada proyecto (su `.env.example`, su carpeta de migraciones, sus prefijos de rama) se
   lee del repo; si no tiene alguno, esa comprobación no dice nada. El pre-commit corre las mismas.

Cada comprobación se puede quitar, y puedes añadir reglas propias: ver "Tus propias comprobaciones de
la revisión" en [INSTALL.md](INSTALL.md).

`review_change` no necesita registro externo ni plan. Pasa las rutas editadas dentro de la raíz
validada del proyecto (`root`) y, si el nombre es ambiguo, `project`. Las rutas relativas se
resuelven contra esa raíz validada, no pueden escaparse de ella (symlinks incluidos) y corre las
mismas comprobaciones estáticas que el review de la CLI (compilador/linter, patrón de nombres del
proyecto y `[[review.rules]]`, convenciones de Engram cuando la memoria está habilitada, seguridad,
llamadores/tests y documentación). Detecta `[[review.rules]]` y los patrones de nombres del
proyecto aun cuando el compilador pasa. Si se pasa `probe="id"`, o si existe una sonda guardada
`__voluntary__`, `review_change` ejecuta esa sonda guardada de `verify_task` como parte de la misma
revisión, registra el resultado y añade `## Sonda de la tarea` con `✅ SONDA OK` o
`❌ SONDA FALLIDA`, y una sonda fallida cuenta como fallo. Un contador local de fallos consecutivos
(TTL 24 h, por proyecto y sonda o por ficheros si no hay sonda) informa cuántos fallos consecutivos
hubo. Un pase limpio lo reinicia, no tiene tope y nunca bloquea reintentos ni obliga a parar. El
cliente decide si reintenta. Informa `REVIEW_INCOMPLETE` cuando se omitieron, saltaron o fallaron
comprobaciones, y un `VERIFY_OK` local es por fichero y nunca aprobación global. No se envía nada a
un planificador, y los hallazgos vuelven a la sesión que llama. No guarda planes ni registros
externos ni escribe en memoria.

Los mismos patrones salen como **"✍️ Cómo nombrar lo que crees"** en
`analyze_implementation_task` y en las convenciones de `analyze_feature`, para que el agente nombre
bien antes de escribir.

## `verify_task(probe=None, checks=None, project=None, root=None)` — verificación voluntaria

Define y ejecuta una sonda ejecutable opcional sin plan y sin acceso a la memoria del proyecto.
`probe` es un identificador local opcional; sin él, `verify_task` usa el identificador local
reservado `__voluntary__`. Con `checks=[{kind, run, expect}]` guarda la línea base (la primera
ejecución debe fallar), y sin `checks` ejecuta la sonda guardada. Tipos: `command` (salida 0 +
marcador), `index` (respuesta de una query al RAG), `answer` (respuesta de feature sin código del
modelo ni error crítico) y `approval` (solo una persona). Devuelve PASS / FAIL / SKIP o un error
exacto; `SKIP` no cuenta como `PASS` y un fallo nunca bloquea ni impide volver a ejecutar la sonda.
Todo PASS salvo la aprobación humana genuina de una sonda exclusivamente `approval` lleva un aviso:
un FAIL registrado solo dice que una ejecución falló, así que ningún PASS es certeza ni cobertura
por tipo. En frontend se verifica comportamiento (test, loader, action, state), no píxeles: se
rechazan las comparaciones de snapshot/pixel y las sondas solo de build/lint. Define la sonda antes
de trabajar y confirma que falla, o usa una sonda solo de `approval` para un veredicto humano. No
existe el comando CLI `novus-rag verify`: usa `novus-rag task` para la guía y esta tool para la sonda.

La raíz se valida antes de ejecutar: `root` debe existir, ser un directorio, quedar dentro del
espacio permitido y no salir por un symlink. Sin `root`, solo se usa el directorio actual cuando su
nombre coincide con `project`. Los checks `command` corren en esa raíz validada; un workdir guardado
fuera de ella se rechaza sin ejecutar. Un reindex solo vuelve obsoletas las sondas `index`/`answer`;
las de `command` leen el disco y conservan su línea base. Una petición o aviso nunca cae al
directorio del servidor, y `verify_task` nunca crea, actualiza ni lee planes o memoria.

La recuperación también es voluntaria: pasa la raíz existente o un directorio de trabajo explícito
dentro de ella y redefina la sonda con `checks`. Un fallo de `verify_task` nunca bloquea reintentos,
así que redefinir nunca bloquea por intentos; el contador informativo de fallos consecutivos es solo
de `review_change`. Una
sonda legacy sin registro de fallos informa su historial como desconocido en vez de inventarlo, y
una sonda sin raíz válida devuelve un error exacto antes de ejecutar nada. No pongas un recuento
variable en `expect` (`pass 9` deja de existir al añadir un décimo test): asegura el exit 0 o un
marcador estable.

## `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` — lectura de caché local

Lee una entrada de contexto local ya almacenada por su `context_id` (`ctx_...`, devuelto por las
tools de análisis). En un hit devuelve JSON con `status`, `context_id`, `sections`, `symbols`,
`content`, `citations`, `tokens`, `truncated`, `omitted` y `freshness`; los filtros `sections` y
`symbols` seleccionan entradas guardadas y `max_tokens` acota toda la respuesta JSON serializada. Una
entrada, filtro o presupuesto ausente devuelve un `CACHE_MISS` estructurado con `status`, `reason`,
`context_id`, `missing` y `foundation`.

Un `CACHE_MISS` nunca ejecuta trabajo implícito: no genera texto, no llama a modelos ni embeddings, no
indexa, no lee Engram ni ejecuta herramientas externas. Sus motivos estables son `UNKNOWN_CONTEXT`,
`EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`,
`MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` y `BUDGET_TOO_SMALL`.

La caché local es independiente de Engram y solo guarda contenido del índice ya producido; una
respuesta cacheada no es evidencia nueva sobre el código. Un GAP devuelve la consulta pendiente
exacta sin bucle y sin inventar rutas ni tablas.

## Contrato técnico: evidencia, frescura, caché y GAP

La evidencia se cita como `ruta:línea` más el fragmento verificable que el índice devolvió para esa
cita; las conclusiones derivadas son inferencias, no citas. Cada respuesta informa su estado de
frescura del índice y su estado de caché, para que quien llama distinga evidencia fresca de respuesta
cacheada.

La frescura es una insignia o sello de snapshot, no verdad absoluta sobre el árbol actual; si una
insignia o aviso dice que la rama se movió, no lances un reindexado desde una tarea: avisa a la
persona usuaria. El estado de caché distingue un hit, un `CACHE_MISS` con su motivo y una caché no
usada, siempre con el `context_id`.

Lo que el índice no sostiene se declara como GAP con la consulta pendiente exacta, el alcance
probado y la limitación; nunca repitas la consulta en bucle ni inventes rutas, tablas, dependencias
o símbolos. El manual versionado es la skill `novus-rag` o `novus_rag_contract()` para clientes sin
skills: sin argumentos devuelve el overview, un nombre de sección devuelve esa sección y
`section='all'` devuelve el manual completo. El cliente controla su propio flujo y sus reintentos: con
evidencia suficiente ya entregada no se hacen llamadas adicionales de recuperación, la lectura de
caché se usa solo cuando falta evidencia y `verify_task` es una sonda voluntaria.

## `remember(...)` y `project_memory(...)` — la memoria del proyecto

La memoria del proyecto es opt-in: `[memory] enabled = false` es el valor por defecto y, mientras
está desactivada, hay acceso cero a Engram (sin lectura, escritura, subproceso, binario ni SQLite);
`remember`, `forget` y `project_memory` devuelven un aviso. Activarla explícitamente con
`[memory] enabled = true` mantiene intactos los datos antiguos y es independiente del reindexado; los
hooks de memoria no hacen nada mientras está desactivada y el estado se ve en `novus-rag status` y
`novus-rag doctor`.

Ver [ENGRAM.md](ENGRAM.md): lo que decides (tareas, aplazamientos, convenciones, relaciones) vive en
Engram y vuelve en cada chat nuevo; tus convenciones ganan al patrón medido.

`project_memory` muestra el `detail` acotado de cada tarea (hasta 800 caracteres, `…` si se recorta;
sin query, solo las 5 últimas `done`). Los puntos de continuación se guardan como entradas
`kind="task"` con `detail`, `plan` y `status`; `references/memory.md` de la skill `novus-rag` describe
el protocolo cuando `[memory] enabled = true`.

## `search_novus_knowledge(query, type_filter="auto", projects=None)`

Pedir un fichero entero (`"show me the snippet of notes.routes.ts"`) devuelve los bloques de ese
fichero con su línea, hasta un presupuesto; lo que no cabe se declara con la query para pedirlo.
Las preguntas «¿Cómo hace X …?» (detectadas como `flow`) llevan también los cuerpos literales de
código de los símbolos recuperados, con el mismo límite de tres chunks que el modo snippet, para que
la respuesta pueda nombrar el símbolo exacto de implementación y no solo su contrato.

- **Proyecto no indexado:** si el proyecto del directorio actual no tiene índice, la respuesta lista
  los candidatos indexados y pide un `projects=[...]` explícito; no busca en otros proyectos en
  silencio.
- **Las respuestas del modelo no tienen plazo por defecto.** Una cancelación del cliente no se
  disfraza de timeout y los errores del proveedor se informan por su causa. Si quieres un plazo
  finito, define `NOVUS_RAG_QUERY_TIMEOUT` o `[mcp] query_timeout`; véase
  `docs-es/TIMEOUTS.md`.
- **`[CUERPO NO INDEXADO]`:** ahora trae la query exacta de seguimiento. Un cuerpo ausente no es lo
  mismo que un dato ausente; lanza esa query antes de caer al filesystem. Los handlers anónimos
  (`addEventListener('message', …)`) no tienen símbolo que declare: un token literal como
  `TRIGGER_SYNC` también rescata el chunk real, citado con su `path:line`.

**Las preguntas normales son válidas.** No necesitas keyword ni `type_filter` para preguntar en
lenguaje natural: se busca libremente y el tipo detectado decide la sección. La keyword o el
`type_filter` eligen el foco; no garantizan una sección aislada, y la ruta resumida puede incluir
evidencia complementaria. Los tipos resueltos concretos y la ruta literal siguen aplicando. Para un
inventario de rutas o tablas sin explicación, usa
`analyze_feature(mode="map", sections=["urls", "tables"], feature_name=..., projects=...)` — filas
literales del índice con `path:line`, sin llamadas a `llm.complete`. Cuando la pregunta nombra un endpoint (`cron/parlay/tick`)
o un hook largo de ciclo de vida (`onModuleDestroy`), la herramienta lo resuelve al código literal
del handler en vez de resumir tests cercanos. Los docs dicen la lógica que **debería** ser; el
código muestra dónde está **aplicada**: una pregunta de comportamiento va a flujo/código, no a
documentación.

**Peticiones explícitas de definición.** Una consulta que pide explícitamente la definición o
declaración de un símbolo nombrado —`where is the type alias SortOrder defined`, `definition of X`,
`definición de X`— resuelve la declaración exacta de las filas indexadas del proyecto y la rama
seleccionados, con `path:line`, sin llamar al modelo. Los nombres entre comillas o backticks se
aceptan con su caso exacto y sin coincidencias por subcadena. Una palabra suelta `type`/`class` en
prosa (`type safety`, `class diagram`, `return type inference`) NO es esa petición; tampoco lo son
un ProperName suelto ni una pregunta why/how/explain, y siguen con la búsqueda normal, igual que un
`type_filter` explícito no-code y `literal=False`. Una referencia al nombre (por ejemplo un tipo de
parámetro) no es una declaración; si varios ficheros o proyectos la declaran, se listan todos sin
elegir uno, y si ninguno la declara se informa del hueco sin inventar una ruta. Los avisos de hueco
y de ambigüedad siguen el idioma de salida configurado (EN/ES).

| Parámetro | Valores válidos | Descripción |
|---|---|---|
| `query` | string | El lenguaje natural es válido; agrega nombres exactos de clase/método cuando los tengas. Una keyword del catálogo o un `type_filter` explícito elige el foco; no garantiza una sección aislada, y la ruta resumida puede incluir evidencia complementaria. |
| `type_filter` | `auto` · `all` · `architecture` · `summary` · `code` · `contract` · `dependencies` · `health` · `db_impact` · `conventions` · `business_rule` · `flow` · `error_path` · `cross_call` · `urls` · `tables` · `gaps` | Fuerza el tipo de chunk. `auto` (por defecto) lo detecta por keywords. `all` = sin filtro. `urls`/`tables`/`gaps` son filtros de intención que buscan en todos los tipos; no garantizan un bundle único de una sección ni sin modelo. |
| `projects` | `None` · `[]` · `["proj"]` · `["A","B","C"]` | Omitido/vacío → proyecto actual. Un nombre → ese proyecto (rama resuelta sola). ≥2 nombres → MAPA multiproyecto (N consultas en paralelo). Usa `list_indexed_projects()` para los nombres exactos; el nombre indexado no es necesariamente el del repo en GitHub ([PROJECT-NAMES.md](PROJECT-NAMES.md)). |

### Modos de respuesta

| Modo | Cuándo | Contenido | Tamaño típico |
|---|---|---|---|
| **SINGLE (intent estricto)** | un proyecto con **keyword** de intent | Sección enfocada; la ruta resumida puede incluir evidencia complementaria, pero no se garantiza una sección aislada | Variable (presupuesto de salida existente) |
| **SINGLE (pregunta normal)** | un proyecto, sin keyword ni `type_filter` | Búsqueda libre; el tipo detectado decide la sección. Rutas/hooks nombrados se resuelven a código literal del handler | 2–40 KB |
| **MULTI (MAPA)** | `projects=["A","B",...]` | Un bloque por proyecto: comunidades + URLs + matriz + **🗄️ TABLAS DB** + **🌉 LLAMADAS ENTRE PROYECTOS**. Sin snippets ni huecos (salvo que se pidan) | ~7 KB por bloque |

> **Modo compacto por intent:** en multiproyecto, si la consulta trae un intent compacto
> (`snippets`/`deps`/`urls`/`tables`/`gaps`), cada bloque devuelve SOLO esa sección en vez del MAPA;
> la cabecera lo indica con `mode=intent=<X>`.

### 🎯 Catálogo de intents — una consulta, una intención

| Intent | Keywords | Devuelve |
|---|---|---|
| `architecture` | `architecture`, `flow`, `communities`, `modules`, `how connects`, `how works`, `map`, `analyze` | Comunidades + matriz técnica |
| `snippets` | `snippet`, `snippets`, `code of`, `body of`, `show me`, `implementation of`, `source of` | Código real |
| `urls` | `paths`, `files`, `urls`, `where is`, `location`, `routes` | Rutas y ficheros |
| `tables` | `table`, `tables`, `db`, `database`, `mongo`, `schema`, `collection`, `persistence` | Tablas DB (prohibido inventar) |
| `deps` | `deps`, `dependencies`, `injection`, `depends on`, `constructor of`, `who injects` | `X depends on [Y, Z]` |
| `conventions` | `conventions`, `naming`, `stack`, `language`, `decorators` | Convenciones del proyecto |
| `gaps` | `gaps`, `missing`, `incomplete`, `what's missing` | Huecos detectados con sugerencias |
| `business` | `business rule`, `regla de negocio`, `requirement`, `prd`, `formula`, `business logic` | Sección exacta de los documentos de reglas de negocio (camino rápido, sin summarizer) |

**Patrón recomendado:** una consulta, una intención. En vez de "esquema + DTO + controller" en una
sola consulta, lanza 3 `snippet of X` (~2 KB cada una). El cliente no se satura.

### Caché opcional en Engram

Si la memoria del proyecto está activada explícitamente (`[memory] enabled = true`) y [Engram](ENGRAM.md)
está disponible, cada respuesta se guarda también ahí con una etiqueta estable
(`#single-<proj>-<intent>-...`, `#multi-arch-...`) y la misma consulta se responde desde ahí en
~0,3 s. Por defecto (`[memory] enabled = false`) nunca se accede a Engram; si Engram no está o no
responde, el MCP funciona igual sin esa caché.

---

## 🧪 Tests

Los tests viven en `test/`. Ninguno necesita red ni índice:

```bash
python -m pytest test   # solo clon del repo; los usuarios de PyPI ejecutan pytest en su propio entorno
```

| Suite | Qué protege |
|---|---|
| `test_repomix_contract.py` | El XML de repomix se parsea **byte a byte** igual que el disco y `path:line` nunca se desplaza. Corre el repomix instalado contra fixtures hechos para romper el formato. Ejecútalo antes de actualizar repomix. |
| `test_freshness_branch.py` | Los estados de frescura sobre repos git reales: cambios sin commitear, `checkout --`, merges, commits locales, otra rama, índices sin `commit_sha`, sin git. |
| `test_literal_seal_freshness.py`, `test_literal_freshness_notice.py` | Las respuestas literales verifican el sello de commit contra el HEAD de la rama (verificado / movido / foráneo), conservan los bloques y no leen ficheros ni llaman al resumidor. |
| `test_contradictions.py` | Una respuesta nunca se contradice: avisos de "sin coincidencias" que no son huecos reales, y prosa que declara ausente lo que la propia respuesta muestra. |
| `test_verify_tsconfig.py` | El paso de compilador de `review_change` no miente en ninguna dirección: ni errores inventados (ESM, alias `paths`) ni errores que se escapan. |
| `test_embed_cache.py` | La caché de embeddings nunca se carga ni se reescribe entera, y lo viejo de cada proyecto se purga al reindexarlo. |
| `test_chunk_integrity.py` | Ningún chunk queda cortado a mitad de línea o de método. |
| `test_conventions_padding.py` | La plantilla del prompt nunca pasa por respuesta; los campos vacíos vuelven como `NO_DATA`. |
| `test_cache_version.py` | La frescura nunca se juzga con un `commit_sha` viejo. |
| `test_task_resolver.py`, `test_implementation_plan.py`, `test_microservicios.py` | Resolución tarea → código, el plan de cambio y la propagación entre servicios. |
| `test_business_docs.py` | Qué documentos de `docs/` se indexan como reglas de negocio. |
| `test_mcp_health.py` | Salud estructural del servidor, p. ej. ningún nombre de primer nivel definido dos veces. |
| `test_naming.py` | El patrón de nombres propio del proyecto: medido sobre sus métodos, tablas, columnas, ficheros y rutas, y exigido a los nombres nuevos con el nombre a usar. |
| `test_memory.py` | La memoria del proyecto en Engram: las tareas aplazadas o hechas detienen al agente, las convenciones del usuario mandan, y las contradicciones y casi duplicados se rechazan. |
| `test_history.py` | La sección 🕰️ muestra solo commits que explican algo (un cuerpo o un porqué), nunca ruido como "wip" o "fix typo". |
| `test_hooks.py` | Los hooks globales de git se instalan una vez, respetan los hooks propios del usuario y se quitan limpios; solo se juzgan las líneas cambiadas; los merges cierran las tareas que coinciden. |
| `test_i18n.py` | `output.language`: el español no se toca, el inglés traduce la prosa y nunca el código, y solo se traduce la llamada más externa. |
| `test_intent_type_filter.py`, `test_intent_keyword_boundaries.py` | Cada tipo del índice tiene intent, un `type_filter` explícito manda y las subcadenas de identificadores nunca secuestran el intent. |
| `test_single_budget.py`, `test_negation_reconciliation.py` | Lo que no cabe se recorta y se declara con la query para pedirlo; la prosa nunca niega un símbolo que la respuesta lista. |
| `test_language_contracts.py`, `test_arrow_modules.py`, `test_orm_writes.py`, `test_frontend_cross_calls.py` | Extracción por lenguaje: firmas de Python, módulos `export const f = () => {}`, escrituras de ORM y llamadas HTTP del front al back. |
| Suite multi-proyecto | Respuestas multi-proyecto y evidencia de regresiones (anidamiento, aristas invertidas, homónimos, alcance). |
| `test_llm.py`, `test_llm_caido_no_degrada.py` | Enrutado de proveedores y respaldos; un LLM que falla salta el cortacircuitos en vez de degradar el índice. |
| `test_novus_config.py`, `test_novus_setup.py`, `test_novus_help.py`, `test_novus_pack.py` | Configuración por capas, el asistente `init` (incluidas las preguntas de hooks y Engram), la ayuda con cada comando y qué entra al pack por stack. |

## 📊 Resultado típico de un indexado

```
💎 ESTRUCTURA CONSOLIDADA: NOMBRE DEL PROYECTO
  🕸️  Comunidades arquitectónicas  : 53 (406 chunks)
  📝  Intents (cabeceras)          : 223
  📦  Bloques lógicos (AST)        : 654
  🔏  Contratos (firmas)           : 445
  💉  Dependencias (inyecciones)   : 59
  🩺  Salud / deuda técnica        : 244
  🗄️  Impacto DB (escrituras)      : 25
  🌉  Llamadas entre proyectos     : 14
  🧠  Reglas de negocio (docs/)    : 60
  🚀  TOTAL VECTORES EN EL RAG     : 2057
```
