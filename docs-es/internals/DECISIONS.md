[← Volver al README](../../README.es.md)

# 🎯 Decisiones clave (los porqués no obvios)

Por qué cada pieza es como es, con las mediciones que lo sostienen. Conviene leerlo antes de tocar
nada: casi cada línea se pagó con un bug real.

### ¿Por qué la frescura se mide contra el commit y no contra el disco?

Porque el índice no describe tu árbol de trabajo: describe **la rama commiteada**. Alguien saca su
rama de `main`, edita 20 ficheros y pregunta al RAG: la respuesta correcta sigue siendo la de `main`,
porque esos cambios aún no son la realidad de ninguna rama (un `git checkout --` los deshace y no
cambia nada para nadie más). Una versión anterior leía y hasheaba hasta 200 ficheros del disco y, al
encontrarlos distintos, **se negaba a responder**: el RAG se apagaba justo mientras programabas.

Ahora cada chunk guarda `commit_sha` y la comprobación es **un `git rev-parse <rama>`**: si el tip no
se movió, el índice es fiel.

> **El sello es de la rama, no del chunk.** La columna vive en cada chunk, pero el valor es el mismo
> para toda la rama: `resellar_rama()` la reescribe al cerrar cada indexado, también el incremental.
> Antes, un `novus-rag update` dejaba los ficheros no tocados con el sha de su último indexado y la
> comprobación comparaba un sello histórico contra HEAD: rechazos tras cada commit. Si lees esta
> columna, el invariante es **un sha por rama indexada**.

- **Se acabaron las negativas falsas.** Editar, aunque sea mucho, no apaga el RAG.
- **Es más barato**: una llamada a git en vez de hasta 200 `open()` + md5.
- **Un tip movido avisa**: el tip se movió (merge, pull, commit) y no se reindexó. Por defecto
  (`[mcp] stale_policy = "warn"`) el RAG responde desde el commit indexado con un aviso que muestra
  ambos commits; `refuse` mantiene la negativa anterior. Es el caso en que una respuesta podría
  mandarte a un `path:line` que ya no existe.

Los cambios sin commitear no se ignoran, se **degradan a aviso**: la respuesta trae la lista de
ficheros que tienes tocados, para que el agente los relea antes de editar. Los índices viejos sin la
columna `commit_sha` caen a la comprobación por hash de disco: no se invalida nada ya indexado.

### ¿Por qué un hook `post-merge` y no un watcher?

Porque lo que hay que detectar es un evento concreto —*un merge aterrizó en la rama indexada*— y un
watcher solo sabe de ficheros que cambian: tendría que consultar `git rev-parse` en bucle para
enterarse de algo que git ya anuncia. Detalles no obvios:

- **`post-push` no existe.** Git solo tiene `pre-push`, que corre *antes* de saber si el push se
  aceptó. `post-merge` cubre `git merge` y `git pull`, justo cuando cambia el contenido de la rama.
- **Lanza `update` y luego rehace el grafo**, porque un merge mueve estructura y solo `graphify`
  regenera el grafo de dependencias.
- **Es global y no depende del repo.** Con `core.hooksPath` apuntando a una carpeta global, git
  **ignora `.git/hooks` en todos los repos**, así que un hook por proyecto nunca se dispararía. El
  hook global decide al vuelo preguntando al fichero de hashes si esa rama de ese proyecto está
  indexada, y si no, se calla.

### ¿Por qué `intent` es opcional en consultas de un proyecto?

En consultas de un proyecto, las preguntas en lenguaje natural son válidas: `intent` es opcional.
Sin keyword ni `type_filter`, la consulta se ejecuta como búsqueda libre y el tipo detectado decide
la sección. Una keyword o un `type_filter` explícito elige el foco cuando quieres una sección
concreta, pero no garantiza una sección aislada; la ruta resumida puede incluir evidencia
complementaria.

Las rutas y los hooks de ciclo de vida nombrados resuelven al código literal del handler en vez de
resumir tests cercanos. Quien llama puede seguir forzando una sección con una keyword de intent o
`type_filter` cuando la necesita, y toda respuesta mantiene el mismo contrato de frescura, estado de
caché y GAP declarado.

### ¿Por qué el RAG atiende varias llamadas a la vez?

Un servidor atiende a todos los agentes de su cliente, y varios de ellos pueden preguntar a la vez.
Antes atendía una llamada cada vez, porque un cliente de IDE antiguo se colgaba con las respuestas
en cascada (`MCP error -32000`), lo que ponía en cola a todos los demás. Ahora atiende cuatro
llamadas a la vez por defecto, un límite fijo que no sigue la cantidad de ejecutores configurada.
La variable de entorno `NOVUS_MAX_CONCURRENT` gana sobre `[server] max_concurrent` para cambiarlo,
y 1 serializa cada llamada. La consulta que se construye con la respuesta de otra sigue yendo después.

### ¿Por qué OpenCode Gemini cuando hay clave, y nomic-local como perfil gratis/offline?

`novus_embeddings.resolve()` elige el proveedor según el preset configurado, los overrides explícitos
o el entorno; cuando nada más decide, usa OpenCode Go `/zen/v1` + `opencode-go/gemini-embedding-2`
(3072d) si hay una clave de OpenCode configurada y cae al preset offline `nomic-local`
(Ollama + `nomic-embed-text`, 768d) si no hay clave, así una instalación nueva nunca empieza con un
proveedor inservible. El otro preset con nombre es `openrouter` (`/api/v1` + `text-embedding-3-small`,
1536d). `[embeddings] provider/model/dim` (o `NOVUS_EMBED_PROVIDER`, `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_DIM` y sus variantes `*_OVERRIDE`) ganan al preset: por ejemplo
`provider = "nomic-local"`, `model = "bge-m3"`, `dim = 1024` embebe con `bge-m3` a 1024d en Ollama.

Cada modelo efectivo es su propia identidad de índice; nunca mezclar dimensiones. La base y los
hashes siguen al modelo resuelto (override > config/env > preset): el último segmento del nombre del
modelo se añade como sufijo, así `gemini-embedding-2` usa `~/.novus_rag_db_gemini-embedding-2`, `nomic-embed-text`
usa `~/.novus_rag_db_nomic-embed-text`, `bge-m3` usa `~/.novus_rag_db_bge-m3` y los hashes viven en
`~/.novus_rag_hashes_<slug>.json`; solo el histórico `text-embedding-3-small` conserva
`~/.novus_rag_db` y `~/.novus_rag_hashes.json` sin sufijo. El cliente MCP (Claude, Cursor,
Antigravity…) no aporta embeddings: el usuario configura `[embeddings]` aparte, con OpenCode,
nomic/Ollama o una key de nube.

### ¿Por qué LanceDB y no Chroma/Pinecone/Qdrant?

LanceDB es una base **embebida y sin servidor** (sin daemon, sin Docker, sin servicio).
Almacenamiento Apache Arrow, búsqueda full-text + vectorial híbrida nativa, y se usa como una
librería de Python. Cero operación: lo justo para una herramienta local que no debe instalarte
infraestructura de producción.

### ¿Por qué un summarizer y no devolver los chunks crudos?

Los chunks crudos llenan de ruido el contexto y el modelo se pierde. El summarizer lo convierte
en estructura (MAPA + MATRIZ + SNIPPETS + GAPS): el agente lee menos y entiende más. No
depende de un modelo: la configuración por defecto usa la misma cadena de OpenCode que el
indexador, y sirve cualquier proveedor. Lo que el summarizer **no** puede hacer es escribir
hechos: cuerpos, esquemas y rutas salen literales del índice (ver abajo). Su caché sirve lo repetido.

### ¿Por qué compiler-in-the-loop (dentro de `review_change`) y no solo el prompt?

El contrato decía "tras Edit/Write, corre tsc". Los agentes mienten: declaraban "verificado" sin
haber corrido nada, o tapaban errores con `@ts-ignore`. Por eso `review_change` incluye un paso
determinista que corre el verificador en un subproceso y devuelve `[VERIFY_OK]` o los errores tal
cual. **La única forma de declarar éxito es que el MCP emita VERIFY_OK.**

Por lo mismo, el verificador **no puede equivocarse al revés**. Si el agente no puede ignorarlo, un
error inventado lo manda a "arreglar" código correcto, y el contrato le prohíbe las salidas
(`@ts-ignore`, `any`). De ahí tres decisiones:

- **Las opciones del compilador las manda el proyecto, no nosotros.** Pasar un fichero suelto a `tsc`
  descarta el tsconfig, así que hay que reinyectarlas, y con valores fijos (`--module commonjs`)
  cualquier proyecto ESM daba un `TS1343` falso sobre `import.meta`.
- **La verificación pasa por un tsconfig puente**, no por flags traducidos: `paths` no se puede pasar
  por línea de comandos, y sin él cada alias (`@core/*`) era un `TS2307` falso. El puente hace
  `extends` del tsconfig que gobierna ese fichero (puede no ser `tsconfig.json`) y acota con `files`
  para seguir siendo barato.
- **Un verificador ausente es `VERIFY_SKIP`, nunca un fallo.** Existe un paquete npm llamado `tsc` que
  no es el compilador; si está instalado global, `npx` lo encuentra y su `rc=1` parecía un error de
  compilación. Se comprueba `--version` antes de creerle.

### ¿Por qué reglas de negocio desde `docs/` y no solo código?

El código es la **implementación**; las reglas que escribe quien lleva el producto son la **fuente de
verdad**. Cuando un agente refactoriza una validación heredada sin ellas, borra protecciones que no
entiende. Con ellas, el RAG le muestra la regla junto al código y el agente encuentra huecos reales:
"el código usa un límite fijo de 30 días, pero *Devoluciones > Límites* dice que depende del nivel
del cliente → hueco confirmado".

Las reglas se leen de la carpeta `docs/` del proyecto, y solo de los documentos que parecen lógica de
negocio (por nombre o por contenido). El proyecto no necesita un fichero especial, y el indexador no
lee miles de documentos que no vienen al caso: si ninguno encaja, el pilar se salta.

### ¿Por qué `conventions` siempre va primero?

Sin eso, el agente recibe snippets en TypeScript cuando el proyecto es Laravel (PascalCase.php), o
asume `private readonly` cuando el proyecto usa `@Inject`. El chunk `conventions` viaja con puntuación
mínima 4: **siempre llega al summarizer**, aunque la búsqueda vectorial no lo habría traído.

### ¿Por qué los cuerpos los escribe el índice y no el summarizer?

Porque un cuerpo redactado es indistinguible de uno real, y va firmado con el `path:line` correcto.
Observado: tres llamadas sobre `bulkTrashAction` devolvieron **tres cuerpos
distintos**, todos apuntando a `notes.repo.ts:317`, uno con los campos de `BulkTagResult` y otro con un
`{success, processed, failed}` que no existe en el proyecto. Avisar de que "puede diferir" no basta:
hay que quitarle la pluma.

Qué hace hoy la respuesta, en orden:

1. **Reintento por nombre exacto** (`_rescue_bodies`). El nombre sale de la propia respuesta (matriz,
   tabla de métodos, el `Lanzar:` del hueco). Es una consulta de proyección contra el mismo índice.
   Solo cuenta como candidato el chunk cuya **primera línea** declara el símbolo; un chunk que lo
   llama no es su cuerpo. Los homónimos se desempatan con la ruta que la respuesta escribió al lado,
   y el homónimo se declara.
2. **Puntero** (`_body_to_pointer`). El cuerpo redactado se sustituye por
   `[CUERPO LITERAL → path:line, código en 📎 CUERPOS LITERALES]`, y **la firma se reemplaza también
   por la del literal**. Un puntero no puede estar mal; un cuerpo redactado sí. La validación lee el
   símbolo de la línea del puntero **o de la declaración entre cercos justo encima**: si el modelo
   dice que el cuerpo no está indexado y luego apunta al `path:line` de otro símbolo, se descarta.
3. **Limpieza de lo que el LLM ya había dicho.** Los motivos y los huecos se escriben antes del
   reintento, así que un cuerpo entregado podía llevar al lado su propio `Lanzar: ...`. Se recorta
   solo la cláusula falsa; un `Lanzar:` de un hueco real no se toca.
4. Si el reintento falla, la marca dice `[CUERPO NO RECUPERADO]`, no `NO INDEXADO`: son dos estados
   distintos y el agente actúa distinto en cada uno ("no indexado" solo se afirma tras comprobar el
   índice y trae la query exacta para lanzarla antes de caer al filesystem; "no recuperado"
   significa volver a preguntar).

Las tablas de tipos y los motivos siguen siendo prosa del LLM y no se pueden verificar, así que la
sección lo dice en una línea: si contradicen al literal, manda el literal.

### ¿Por qué `[CUERPO NO INDEXADO]` no significa que falte el cuerpo?

Esa etiqueta la escribe el **summarizer** cuando el método no aparece en el bloque `CODE INDEX` que
recibe, no cuando falta el chunk. El CODE INDEX se construye casando `_DEF_RE` con los chunks `code`
del contexto, así que una regex que no reconozca una forma de declarar funciones da un falso negativo
**con el código delante**.

Pasó exactamente eso: `_DEF_RE` solo reconocía métodos de clase. Ni `function foo()` ni
`export function foo()` casaban. Medido sobre chunks indexados: en un proyecto React de prueba, las
funciones visibles pasaron de 35 a 119; en un proyecto NestJS, de 300 a 306. Por eso el fallo fue
invisible tanto tiempo: en NestJS casi todo son métodos de clase, en React casi nada.

Dos consecuencias para quien toque esto:

- Si añades una forma de declarar funciones (decoradores nuevos, otro lenguaje), **mide cuántos
  símbolos ve el CODE INDEX antes y después**; no te fíes de una consulta suelta.
- Hay un segundo origen, legítimo: que el chunk `code` no entrara en el contexto. Para eso está el
  relleno por contrato: si llega el `CONTRACT` de un método sin su cuerpo, se busca en LanceDB antes
  de llamar al summarizer.

### ¿Por qué un sustituto se avisa y una sección vacía no?

Porque son dos fallos distintos y solo uno es ruido. La sección vacía se omite **a propósito**: un
hueco por cada intent sin datos llena la respuesta de avisos que no cambian nada. El caso contrario es
el grave.

Observado: `analyze_feature('note templates')` devolvió **siete secciones**
—comunidades, matriz técnica, flujo, esquema, rutas, cuerpos literales— todas sobre cuadernos y
etiquetas, porque el código de plantillas estaba **sin fusionar** y el índice era de `main`. La
palabra `template` no aparecía ni una vez. Las otras seis secciones se leían como una respuesta cuando
eran solo **lo más parecido que había**.

Dos piezas, sin inventar nada:

- **Rama y fecha en la cabecera** (`_index_stamp()`). Convierte "no encuentro plantillas" en "claro,
  indexo `main` y eso vive en otra rama".
- **Cero coincidencias, arriba y una vez** (`_kw_sin_match()`). Por cada palabra clave de la feature,
  dos `count_rows` con `LIKE` sobre `path` y `text` **de la rama consultada** (sin embedding ni LLM).
  Se busca la raíz (`templates` casa con `template`) y se descartan las palabras de menos de 4 letras
  y las genéricas (`flow`, `system`, `module`, `view`…).

La regla: **el silencio es para lo que no hay, no para lo que se parece.** Un sustituto sin etiqueta
es peor que un hueco declarado.

### ¿Por qué el borrado incremental lo decide el disco y no el recorrido?

Invariante de `--smart-all`: **un fichero solo se borra del índice si no existe en disco**, nunca por
quedar fuera del recorrido.

El sync completo y el incremental definen el conjunto de ficheros de dos formas: el completo lo toma
del pack nativo (`novus_pack.pack_files`; el parser XML de Repomix queda solo como compatibilidad
interna si el módulo nativo no está disponible, y los globs del pack incluyen `package.json`, `index.html`, `index.css`), y el incremental
de un `os.walk` filtrado por `valid_exts` (solo código). Cuando el criterio era "no está en mi
recorrido", `novus-rag update` **borraba ficheros que estaban en disco**, informando
`0 indexados, 3 borrados`. Una pérdida silenciosa: el siguiente sync completo los devolvía, así que
solo se notaba al consultar.

Por eso el diff hace dos cosas: rescata a `fs_paths` todo path indexado que siga siendo un fichero
real (para que sus cambios también se detecten) y exige que falte en disco para borrar. Si mañana
cambia `valid_exts`, lo peor que puede pasar es que algo deje de indexarse, nunca que se borre estando
presente.
