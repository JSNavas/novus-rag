[← Volver al README](../README.md)

# 🎯 Decisiones clave (los WHY no obvios)

Por qué cada pieza es como es, con las mediciones que lo sostienen. Útil antes de tocar cualquier cosa: casi cada línea se pagó con un bug real.

## 🎯 Decisiones clave (los WHY no obvios)

### ¿Por qué la frescura se mide contra el commit y no contra el disco?

Porque el índice no describe tu árbol de trabajo: describe **la rama
commiteada**. Un dev saca su rama de `main`, edita 20 ficheros y le pregunta al
RAG: la respuesta correcta sigue siendo la de `main`, porque esos edits no son
la realidad de ninguna rama todavía —un `git checkout --` los deshace y no
cambia nada para nadie más—. La versión anterior leía y hasheaba hasta 200
ficheros del disco y, al encontrarlos distintos, **se negaba a responder**: el
RAG se apagaba justo cuando más se usa, mientras programas.

Ahora cada chunk guarda `commit_sha` y la comprobación es **un
`git rev-parse <rama>`**: si el tip no se movió, el índice es fiel, punto. Eso
cambia tres cosas a la vez:

> **El sello es de la rama, no del chunk** (V11.9.101). La columna vive en cada
> chunk, pero el valor es el mismo para toda la rama: `resellar_rama()` lo
> re-escribe entero al cerrar cada indexado, también el incremental. Mientras no
> lo hacía, un `novus-rag update` dejaba los ficheros no tocados con el sha de su
> último indexado y la comprobación comparaba un sello histórico contra HEAD:
> rechazo tras cada commit, intermitente según qué fichero ganara la consulta.
> Si lees esta columna, el invariante es ese — **un sha por rama indexada**.

- **Deja de haber negativas falsas.** Editar, incluso mucho, no apaga el RAG.
- **Es más barato**: una llamada a git en vez de hasta 200 `open()` + md5.
- **Las negativas que quedan son reales**: el tip se movió (merge, pull,
  commit) y la reindexación no llegó. Ese es el único caso en que una respuesta
  del RAG puede mandarte a un `path:line` que ya no existe.

Los edits sin commitear no se ignoran, se **degradan a aviso**: la respuesta
llega con la lista de ficheros que tienes tocados, para que el agente los relea
antes de editar. Y los índices viejos, sin la columna `commit_sha`, siguen
cayendo al respaldo por hash de disco: el mecanismo nuevo no invalida nada ya
indexado.

### ¿Por qué un hook `post-merge` y no un watcher?

Porque lo que hay que detectar es un evento discreto —*un merge aterrizó en la
rama indexada*—, y un watcher solo sabe de ficheros que cambian: tendría que
sondear `git rev-parse` en bucle para enterarse de algo que git ya sabe
anunciar. Detalles que no son obvios:

- **`post-push` no existe.** Git solo tiene `pre-push`, que corre *antes* de
  saber si el push fue aceptado. `post-merge`, en cambio, cubre `git merge` y
  `git pull`, que es exactamente cuando el contenido de la rama cambia en local.
- **Es sync total, no incremental.** Un merge mueve estructura, y el grafo de
  dependencias solo lo regenera `graphify` — `novus-rag update` no lo toca.
- **Es global y agnóstico del repo.** Esta máquina tiene `core.hooksPath`
  apuntando a `~/.git-hooks`, así que git **ignora `.git/hooks` en todos los
  repos**: un hook por proyecto no se dispararía nunca. El hook global decide en
  caliente, preguntándole a `~/.novus_rag_hashes.json` si esta rama de este
  proyecto está indexada, y si no lo está se calla.

### ¿Por qué `intent` estricto en single-project?

Antes, una query como `"OrderService createOrder"` devolvía ~12 KB con
arch + snippets + URLs + DB + gaps mezclados. Eso saturaba al cliente VS Code
y colgaba la extensión.

Solución: **8 intents** estrictos con keyword obligatoria. El MCP rechaza
queries sin keyword. Cada respuesta cae a ~2 KB. El agente lanza N queries
enfocadas en serie. El cliente respira.

### ¿Por qué RAG en SERIE y no en paralelo?

El MCP tiene un semáforo interno (`_RAG_GLOBAL_SEM = 1`) por una razón: el
cliente VS Code procesa el stream `stdio` serialmente. Responses en cascada
saturan el buffer y producen `MCP error -32000: Connection closed`.
Paralelizar NO ahorra tiempo y rompe el cliente. El contrato
(`novus_rules.py`) prohíbe explícitamente lanzar ≥2 RAG calls juntas.

### ¿Por qué `text-embedding-3-small` y no Ollama? — **revisado el 26-nov-2026**

La respuesta original era: Ollama agrega complejidad de ops (servicio local +
memoria + restart manual) y el cloud cuesta fracciones de centavo (~$0.10 por
proyecto grande, una vez — el cache persistente cubre el resto).

**Se revisó con un bake-off medido**: `nomic-embed-text` local dio **paridad de recuperación** con el cloud
(5/6 top-1 idénticos en queries reales, 78% de solape top-8), 32,6 txt/s y
325MB de RAM. Para quien el $0 absoluto manda, la **ruta C** lo usa en
producción; el cloud queda como default de la ruta A y como referencia de
calidad. El costo de Ollama es uno: tener el servicio local corriendo.

### ¿Por qué LanceDB y no Chroma/Pinecone/Qdrant?

LanceDB es **serverless embebida** (no daemon, no docker, no servicio).
Apache Arrow para storage, soporta FTS nativo + vector híbrido, y se accede
como una librería Python. Cero ops. Perfecto para una herramienta de desarrollo
local que no quiere meter infra de producción en la máquina del dev.

### ¿Por qué un Summarizer (Claude Haiku) y no devolver chunks crudos?

Devolver chunks crudos hace que el agente reciba 30-50 KB de contexto y el
modelo se pierde. Con summarizer Haiku 5.5 el output cae a ~2-5 KB estructurados
(MAPA + MATRIZ + SNIPPETS + GAPS). El agente lee menos y entiende más. El
cache del summarizer mantiene queries repetidas en <2s.

### ¿Por qué Compiler-in-the-Loop (`verify_file`) y no solo prompt?

El contrato decía "tras Edit/Write, correr tsc". Los agentes
mienten — declaraban "verificado" sin haber corrido nada, o tapaban errores
con `@ts-ignore`. Solución: tool MCP determinista `verify_file(path)` que
corre el verificador en subprocess y devuelve `[VERIFY_OK]` o errores crudos.
**La única forma de declarar éxito es que el MCP emita VERIFY_OK**.

Y por eso mismo el verificador **no puede equivocarse al revés**. Si el agente
no tiene permiso para ignorarlo, un error inventado lo manda a "arreglar"
código que está bien, y el contrato le prohíbe la salida (`@ts-ignore`,
`any`). De ahí tres decisiones que no son obvias (V11.9.71):

- **Las opciones del compilador las manda el proyecto, no nosotros.** Pasar un
  fichero suelto a `tsc` hace que descarte el tsconfig, así que hay que
  reinyectarlas — pero con valores fijos (`--module commonjs`) cualquier
  proyecto ESM daba un `TS1343` sobre `import.meta` perfectamente válido.
- **La verificación va por un tsconfig puente**, no por flags traducidos:
  `paths` no se puede pasar por CLI, y sin él todo alias (`@core/*`) era un
  `TS2307` falso. El puente `extends` el tsconfig que gobierna ese fichero
  —puede no ser `tsconfig.json`: el reparto cliente/servidor se hace con varios
  y un `include` por ruta— y acota con `files` para que siga siendo barato.
- **Un verificador ausente es `VERIFY_SKIP`, nunca un fallo.** Existe un
  paquete `tsc` en npm que no es el compilador; si está global, `npx` lo
  encuentra y su `rc=1` parecía un error de compilación. Se comprueba el
  `--version` antes de creerle.

### ¿Por qué Pillar 6 (`B-LOGIC.md`) y no solo código?

El código es la **implementación**. El B-LOGIC.md es la **fuente de verdad**.
Cuando el agente refactoriza una validación legacy, sin Pillar 6 borra parches
de seguridad que no entiende. Con Pillar 6 el RAG le muestra la regla del PRD
junto al código, y el agente detecta GAPs reales: "el código usa `budget=N`
fijo pero §7.1.2 dice 'varía por competición' → GAP confirmado".

### ¿Por qué `conventions` siempre en posición 0?

Sin esto, el agente recibe snippets en TypeScript pero el proyecto usa Laravel
(PascalCase.php), o asume `private readonly` cuando el proyecto usa `@Inject`.
El chunk `conventions` viaja con score mínimo 4 — **siempre llega al
summarizer**, aunque la query vectorial no lo habría traído.

### ¿Por qué el cuerpo lo escribe el índice y no el summarizer?

Porque un cuerpo redactado es indistinguible de uno real, y se firma con el
`path:line` correcto. Medido en un proyecto de prueba: tres llamadas a `bulkTrashAction`
devolvieron **tres cuerpos distintos**, todos apuntando a `notes.repo.ts:317`,
uno con los campos de `BulkTagResult` y otro con un `{success, processed,
failed}` inexistente en el proyecto. Avisar de que "puede diferir" no sirve:
hay que quitarle la pluma.

Qué hace hoy la respuesta, en orden:

1. **Reintento por nombre exacto** (`_rescue_bodies`). El nombre lo da la
   propia respuesta (matriz, tabla de métodos, el `Lanzar:` del GAP). Es una
   query de proyección contra el mismo índice: no mueve el `dt` de la macro.
   Solo cuenta como candidato el chunk cuya **primera línea** declara el
   símbolo — un chunk que lo invoca no es su cuerpo. Si hay homónimos
   (`emptyTrash` en el repo y en el wrapper `api/notes.ts`), se desempata con
   el path que la respuesta escribió al lado, y el homónimo se declara.
2. **Puntero** (`_body_to_pointer`). El cuerpo redactado se sustituye por
   `[CUERPO LITERAL → path:line, código en 📎 CUERPOS LITERALES]`, y **la firma
   también se reemplaza por la del literal**. Un puntero no puede estar mal;
   un cuerpo redactado sí.
3. **Limpieza de lo que el LLM ya había dicho.** Los `# Reason:` y los bullets
   de `**GAPS:**` se escriben antes del reintento, así que un cuerpo entregado
   llevaba al lado su `Lanzar: ...`. Se limpia por bloques y recortando solo la
   cláusula falsa (`community_id=3 pero sin chunk CODE` → `community_id=3`).
   Un `Lanzar:` de un hueco real no se toca.
4. Si el reintento falla, el marcador dice `[CUERPO NO RECUPERADO]`, no
   `NO INDEXADO`: son dos estados distintos y el agente actúa distinto en cada
   uno — "no indexado" significa ir al filesystem, "no recuperado" significa
   volver a preguntar.

Las tablas de tipos y los `# Reason:` siguen siendo prosa del LLM y no se
pueden verificar, así que la sección lo declara en una línea: si contradicen
al literal, manda el literal.

### ¿Por qué `[CUERPO NO INDEXADO]` no significa que falte el cuerpo?

Esa etiqueta la escribe el **summarizer**, y la escribe cuando el método no
aparece en el bloque `CODE INDEX` que se le pasa — no cuando falta el chunk.
El CODE INDEX se construye casando `_DEF_RE` contra los chunks `code` del
contexto, así que un regex que no reconozca una forma de declarar funciones
produce un falso negativo **con el código delante**.

Pasó exactamente eso: `_DEF_RE` solo reconocía métodos de clase (nombre al
principio de línea, precedido como mucho de `async`/`public`/`static`…). Ni
`function foo()` ni `export function foo()` casaban. Medido sobre los chunks
ya indexados: en **un proyecto de prueba pasaban de 35 a 119** las funciones visibles; en un
proyecto NestJS, de 300 a 306. Por eso el fallo fue invisible durante meses —
en NestJS casi todo son métodos de clase, y en React casi nada lo es.

Dos consecuencias para quien toque esto:

- Si añades una forma de declarar (decoradores nuevos, otro lenguaje),
  **mide cuántos símbolos ve el CODE INDEX antes y después**, no te fíes de
  una query suelta.
- Hay un segundo origen posible, legítimo: que el chunk `code` no entrara en
  el contexto. Para eso está el relleno por contrato — si llega el `CONTRACT`
  de un método sin su cuerpo, se busca en LanceDB antes de llamar al
  summarizer.

### ¿Por qué un sustituto se avisa y una sección vacía no?

Porque son dos fallos distintos y solo uno es ruido. La sección vacía se omite
en silencio **a propósito**: un GAP por cada intent sin datos llena la
respuesta de avisos que no cambian nada. El caso contrario es el grave.

Medido en un proyecto de prueba: `analyze_feature('note templates')` devolvió **siete
secciones** —comunidades, matriz técnica, flujo, esquema, rutas, cuerpos
literales— todas sobre cuadernos y etiquetas, porque el código de plantillas
estaba **sin fusionar** y el índice es de `main`. La palabra `template` no
aparece ni una vez: ni fichero, ni símbolo, ni tabla. El único aviso quedó
enterrado en una de las siete secciones, y las otras seis se leen como una
respuesta cuando son **lo más parecido que había**. Salió bien solo porque
quien preguntaba ya sabía por `git` que la rama estaba sin mergear; sin ese
dato previo, se planifica contra cuadernos creyendo que son plantillas.

Las dos piezas no requieren inventar nada:

- **Rama y fecha en la cabecera** (`_index_stamp()`). El dato ya existía en
  `list_indexed_projects()`; está donde se lee. Es lo que convierte "no
  encuentro plantillas" en "claro, indexo `main` y eso vive en otra rama".
- **Cero coincidencias, arriba y una vez** (`_kw_sin_match()`). Por cada
  palabra clave de la feature, dos `count_rows` con `LIKE` sobre `path` y
  `text` **de la rama consultada** (~10 ms, sin embedding ni LLM). Se busca la
  raíz, así que `templates` casa con `template`, y se descartan las palabras
  de menos de 4 letras y las genéricas (`flow`, `system`, `module`, `view`…):
  avisar de que falta `flow` sería justo el ruido que el silencio evita.

La regla que queda: **el silencio es para lo que no hay, no para lo que se
parece.** Un sustituto sin etiqueta es peor que un hueco declarado.

### ¿Por qué el borrado incremental lo manda el disco y no el recorrido?

Invariante de `--smart-all`: **un archivo solo se borra del índice si no existe
en disco** (`not os.path.exists(p)`), nunca por quedar fuera del walk.

El full sync y el incremental definen el conjunto de archivos de dos formas
distintas: el full lo toma del pack de Repomix (cuyos globs decide el alias,
e incluyen `package.json`, `index.html`, `index.css`), y el incremental de un
`os.walk` filtrado por `valid_exts` (solo código). Cuando el criterio de
borrado era "no está en mi recorrido", `novus-rag update` **borraba del índice
archivos que estaban en disco** — reportando `0 indexados, 3 borrados`. Pérdida
silenciosa: el full los volvía a traer, así que solo se notaba al consultar.

Por eso el diff hace dos cosas: rescata a `fs_paths` todo path ya indexado que
siga siendo un archivo real (para que sus cambios también se detecten) y exige
ausencia en disco para borrar. Si mañana cambia `valid_exts`, lo peor que puede
pasar es que algo deje de indexarse — nunca que se borre estando presente.

---

