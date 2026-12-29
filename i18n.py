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

from i18n_cli import PAIRS as _CLI_PAIRS
from i18n_cli import PAIRS_EN_ES as _CLI_PAIRS_EN_ES
from i18n_guide import PAIRS as _GUIDE_PAIRS

_ES_EN = [
    ("- ✅ Nada más que señalar en este proyecto.", "- ✅ Nothing else to report in this project."),
    ("` ya no tiene el parámetro que llena `", "` no longer has the parameter that fills `"),
    ("`): Laravel le dará un modelo vacío, sin error. Conserva el nombre del parámetro en la ruta "
     "(`parameters` en un `resource`) o renombra el argumento.",
     "`): Laravel will give it an empty model, with no error. Keep the parameter name in the route "
     "(`parameters` in a `resource`) or rename the argument."),
    ("\nLo mismo para: ", "\nThe same for: "),
    ("🚨 **Falta por hacer:** otro repositorio.", "🚨 **Still to do:** another repository."),
    ("🚨 **Falta por hacer:** ", "🚨 **Still to do:** "),
    (" Si no puedes escribir ahí, di que el cambio está incompleto y qué líneas faltan.",
     " If you cannot write there, say that the change is incomplete and which lines are missing."),
    (" aviso(s) del linter en líneas que este cambio no tocó: no son parte de él.",
     " linter finding(s) in lines this change did not touch: they are not part of it."),
    ("Sin errores en las líneas cambiadas.", "No errors in the changed lines."),
    ("✏️ **Esto es un cambio, no una pregunta.** Llama a `analyze_implementation_task` con la petición: da los ficheros que "
     "hay que editar, también los de otros repositorios. Una búsqueda no los reúne.",
     "✏️ **This is a change, not a question.** Call `analyze_implementation_task` with the request: it gives the files to "
     "edit, also the ones in other repositories. A search does not gather them."),
    (" Aplica allí los cambios del principio de esta revisión y vuelve a ejecutarla antes de terminar.",
     " Make there the changes listed at the top of this review and run it again before you finish."),
    # Route-consumer findings emitted by review (`route_consumer_findings`).
    # Full fragments first, before the generic route and verb pairs below.
    (": la ruta `", ": the route `"),
    ("` ya no existe y la llaman desde otros repos: ", "` no longer exists and is called from other repos: "),
    ("` ya no existe y su texto sigue en el código; cámbialo si se refiere a ella.",
     "` no longer exists and its text is still in the code; change it if it refers to that route."),
    (" — actualízalos o conserva la ruta.", " — update them or keep the route."),
    ("- ⚠️ El campo `", "- ⚠️ The field `"),
    ("` (de `", "` (of `"), ("`) ya no existe en este proyecto y `", "`) no longer exists in this project and `"),
    ("` ya no existe en este proyecto y `", "` no longer exists in this project and `"),
    (", que llama a su API, lo sigue usando: ", ", which calls its API, still uses it: "),
    (". Cámbialo en el mismo trabajo, salvo donde sea otro dato con el mismo nombre.",
     ". Change it in the same job, except where it is other data with the same name."),
    # Sync/update notices when no providers are configured (non-fatal).
    ("Sin LLM configurado: se indexan estructura, rutas, esquemas y convenciones de nombres; los resúmenes se omiten. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No LLM configured: structure, routes, schemas and naming conventions are indexed; summaries are skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin LLM configurado: el proveedor elegido (opencode) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; los resúmenes se omiten. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No LLM configured: the selected provider (opencode) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; summaries are skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin LLM configurado: el proveedor elegido (openrouter) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; los resúmenes se omiten. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No LLM configured: the selected provider (openrouter) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; summaries are skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: el proveedor elegido (opencode) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: the selected provider (opencode) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: el proveedor elegido (openrouter) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: the selected provider (openrouter) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: el proveedor elegido (custom) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: the selected provider (custom) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    (" El proveedor elegido (opencode) necesita una clave y falta.",
     " The selected provider (opencode) needs a key and it is missing."),
    (" El proveedor elegido (openrouter) necesita una clave y falta.",
     " The selected provider (openrouter) needs a key and it is missing."),
    (" El proveedor elegido (custom) necesita una clave y falta.",
     " The selected provider (custom) needs a key and it is missing."),
    # ── Review, commit-message, naming, task-probe and CLI review output ──────────────────────────
    # Fixed sentences and stable fragments first, so later generic pairs never
    # rewrite them before they match. Code spans, paths and identifiers stay.
    # qa_review.revisar
    ("` parece ", "` looks like "),
    ("parece una clave de AWS. Las claves van en variables de entorno, nunca en el código.",
     "looks like an AWS key. Keys belong in environment variables, never in the code."),
    ("parece una clave de API. Las claves van en variables de entorno, nunca en el código.",
     "looks like an API key. Keys belong in environment variables, never in the code."),
    ("parece un token de GitHub. Las claves van en variables de entorno, nunca en el código.",
     "looks like a GitHub token. Keys belong in environment variables, never in the code."),
    ("parece un token de Slack. Las claves van en variables de entorno, nunca en el código.",
     "looks like a Slack token. Keys belong in environment variables, never in the code."),
    ("parece una clave privada. Las claves van en variables de entorno, nunca en el código.",
     "looks like a private key. Keys belong in environment variables, never in the code."),
    ("parece un secreto escrito en el código. Las claves van en variables de entorno, nunca en el código.",
     "looks like a secret written in the code. Keys belong in environment variables, never in the code."),
    ("Las claves van en variables de entorno, nunca en el código.",
     "Keys belong in environment variables, never in the code."),
    ("una clave de AWS", "an AWS key"), ("una clave de API", "an API key"),
    ("un token de GitHub", "a GitHub token"), ("un token de Slack", "a Slack token"),
    ("una clave privada", "a private key"),
    ("un secreto escrito en el código", "a secret written in the code"),
    ("es un fichero de entorno con valores reales: no va al repositorio. Deja los nombres en el `.env.example` y los valores fuera.",
     "is an environment file with real values: it must not go into the repository. Keep the names in `.env.example` and the values out."),
    ("La rama `", "Branch `"),
    ("no lleva prefijo; las del proyecto sí (", "has no prefix; the project's branches do ("),
    ("` usa el prefijo `", "` uses the prefix `"),
    ("/`, que el proyecto no usa (usa ", "/`, which the project does not use (it uses "),
    ("SQL con valores pegados al texto: usa parámetros (", "SQL with values pasted into the text: use parameters ("),
    ("desactiva la verificación TLS.", "turns off TLS verification."),
    ("`eval`/`new Function` ejecuta texto como código.", "`eval`/`new Function` executes text as code."),
    ("mete HTML sin escapar en la página: comprueba que el contenido no viene del usuario.",
     "injects unescaped HTML into the page: check that the content does not come from the user."),
    ("comando de shell construido con variables: pasa los argumentos por separado.",
     "shell command built from variables: pass the arguments separately."),
    ("resto de depuración.", "debug leftover."),
    ("cambio de esquema fuera de las migraciones del proyecto (",
     "schema change outside the project's migrations ("),
    ("dirección local fija: en otro entorno no existe; sácala a configuración.",
     "hard-coded local address: it does not exist in another environment; move it to configuration."),
    ("` lee `", "` reads `"),
    ("`, que no está en el `.env.example` del proyecto: añádela ahí para que el siguiente sepa que existe.",
     "`, which is not in the project's `.env.example`: add it there so the next person knows it exists."),
    ("- ❌ El `.env` de la raíz no está en `.gitignore`: el próximo `git add .` sube las claves. Añade `.env` al `.gitignore`.",
     "- ❌ The root `.env` is not in `.gitignore`: the next `git add .` uploads the keys. Add `.env` to `.gitignore`."),
    # qa_review.review_message
    ("- ❌ El mensaje no sigue Conventional Commits, como el resto del repo (`feat: …`, `fix: …`). → `",
     "- ❌ The message does not follow Conventional Commits, like the rest of the repo (`feat: …`, `fix: …`). → `"),
    ("- ⚠️ El repo escribe sus commits en español y este parece en inglés. → `",
     "- ⚠️ The repo writes its commits in Spanish and this one looks like English. → `"),
    ("- ⚠️ El repo escribe sus commits en inglés y este parece en español. → `",
     "- ⚠️ The repo writes its commits in English and this one looks like Spanish. → `"),
    ("- ❌ El mensaje lleva `Co-Authored-By`, y los commits del repo no: quítalo.",
     "- ❌ The message contains `Co-Authored-By`, and the repo's commits do not: remove it."),
    ("- ⚠️ El asunto tiene ", "- ⚠️ The subject has "),
    (" caracteres: resúmelo en una línea corta y deja el detalle para el cuerpo.",
     " characters: summarize it in one short line and leave the detail for the body."),
    # qa_review.review_docs / review_docs_consistency
    (" ruta `", " route `"),
    ("`: los docs del proyecto listan sus rutas y esta no está. Añádela donde están las demás.",
     "`: the project's docs list their routes and this one is not there. Add it where the others are."),
    ("` no aparece en los docs del proyecto, que sí documentan sus variables de entorno.",
     "` does not appear in the project's docs, which do document its environment variables."),
    (" registra el comando ", " registers the command "),
    ("`: los docs del proyecto enumeran los demás comandos y este no está. Añádelo donde están las demás.",
     "`: the project's docs list the other commands and this one is not there. Add it where the others are."),
    (" define la tool ", " defines the tool "),
    ("`: los docs del proyecto documentan las demás tools del MCP y esta no está. Añádela donde están las demás.",
     "`: the project's docs document the other MCP tools and this one is not there. Add it where the others are."),
    (" no menciona el comando ", " does not mention the command "),
    ("`: los docs del proyecto enumeran los demas comandos y este no esta. Anadelo donde estan las demas.",
     "`: the project's docs list the other commands and this one is not there. Add it where the others are."),
    (" no cubre el subcomando ", " does not cover the subcommand "),
    ("`: anadelo a las secciones para que salga en los dos idiomas.",
     "`: add it to the sections so it appears in both languages."),
    ("` cambio pero su contraparte `", "` changed but its counterpart `"),
    ("` no: posible dessincronizacion (desincronizacion) entre en y es.",
     "` did not: possible desync between en and es."),
    # qa_review.review_custom
    ("La regla propia `", "The custom rule `"),
    ("` tiene un patrón inválido.", "` has an invalid pattern."),
    ("coincide con la regla `", "matches the rule `"),
    ("[regla propia]", "[custom rule]"), ("regla propia", "custom rule"),
    # qa_review.review_routes
    ("` (líneas ", "` (lines "),
    (": busca por un id de la URL sin comprobar que es del usuario. Cambiando el número se leen o tocan datos de otro: filtra también por el usuario (o su permiso).",
     ": looks up by an id from the URL without checking that it belongs to the user. Changing the number reads or touches another user's data: filter by the user too (or their permission)."),
    (": el rol o los permisos pueden venir de lo que envía el cliente (o se copia el cuerpo entero). Así alguien se registra como admin: elige los campos uno a uno.",
     ": the role or permissions can come from what the client sends (or the whole body is copied). That way someone signs up as admin: pick the fields one by one."),
    (": ruta de administración sin una comprobación de rol a la vista. Cualquiera que conozca la URL entra.",
     ": admin route with no role check in sight. Anyone who knows the URL gets in."),
    (": el precio o el importe viene del cliente. Cualquiera lo cambia en la petición: calcúlalo en el servidor a partir del producto.",
     ": the price or amount comes from the client. Anyone can change it in the request: compute it on the server from the product."),
    (': webhook sin verificar la firma del proveedor. Cualquiera puede enviarle un "pago confirmado" falso: comprueba la firma antes de tocar nada.',
     ': webhook without verifying the provider\'s signature. Anyone can send it a fake "payment confirmed": check the signature before touching anything.'),
    (": lee y luego escribe un saldo, cupón o stock sin transacción ni bloqueo. Con 100 peticiones a la vez se canjea 100 veces: hazlo atómico (una sola UPDATE con condición, o una transacción con bloqueo).",
     ": reads and then writes a balance, coupon or stock without a transaction or lock. With 100 concurrent requests it redeems 100 times: make it atomic (a single UPDATE with a condition, or a transaction with a lock)."),
    (": login o contraseña sin límite de intentos a la vista. Se puede probar contraseñas sin parar: limita los intentos por usuario e IP.",
     ": login or password with no attempt limit in sight. Passwords can be tried non-stop: limit attempts per user and IP."),
    (': sube un fichero sin comprobar su tipo ni cambiarle el nombre. Una "foto" puede ser un script que el servidor ejecuta: valida el tipo por el contenido, renómbralo y guárdalo fuera de lo que se sirve.',
     ': uploads a file without checking its type or renaming it. A "photo" can be a script the server runs: validate the type by its content, rename it and store it outside what is served.'),
    # qa_review.review_line_risks
    ('` el texto del usuario entra en las instrucciones del modelo. Puede decirle "ignora lo anterior": déjalo en el mensaje del usuario, nunca en el de sistema, y no le des herramientas que no necesite.',
     '` user text goes into the model instructions. It can tell it "ignore the above": keep it in the user message, never in the system message, and do not give it tools it does not need.'),
    ("` borrado masivo o destructivo en el código de la aplicación. Si alguien lo alcanza, o lo alcanza un fallo, se pierde todo: confírmalo, limítalo y que haya copias.",
     "` mass or destructive deletion in the application code. If someone reaches it, or a bug reaches it, everything is lost: confirm it, limit it and make sure there are backups."),
    ("` se traga el error sin registrarlo. Si falla (o si alguien entra) nadie se entera durante semanas: regístralo.",
     "` swallows the error without logging it. If it fails (or someone gets in) nobody notices for weeks: log it."),
    # naming.py / task_resolver.py review fragments
    # Specific naming sentences before the generic fragments below (e.g. the
    # generic "; el proyecto usa " and "(medido sobre " would split them).
    ("usa `console.*`; el proyecto usa su logger.", "uses `console.*`; the project uses its logger."),
    ("fecha con otro nombre; el proyecto usa ", "date with another name; the project uses "),
    ("**Tablas** (medido sobre ", "**Tables** (measured over "),
    ("**Columnas** (medido sobre ", "**Columns** (measured over "),
    ("en español; las tablas del proyecto van en inglés",
     "in Spanish; the project's tables are in English"),
    ("en inglés; las tablas del proyecto van en español",
     "in English; the project's tables are in Spanish"),
    ("en español; las columnas del proyecto van en inglés",
     "in Spanish; the project's columns are in English"),
    ("en inglés; las columnas del proyecto van en español",
     "in English; the project's columns are in Spanish"),
    ("en singular; las tablas del proyecto van en plural",
     "singular; the project's tables are plural"),
    ("en plural; las tablas del proyecto van en singular",
     "plural; the project's tables are singular"),
    ("sin el sufijo `", "without the suffix `"),
    ("que llevan los ficheros de ", "used by files in "),
    ("` en PascalCase", "` in PascalCase"), ("` en camelCase", "` in camelCase"),
    ("` en snake_case", "` in snake_case"), ("` en kebab-case", "` in kebab-case"),
    ("` en una palabra", "` in one word"), ("en una palabra", "in one word"),
    (" (en `", " (in `"),
    ("` repite el valor de `", "` repeats the value of `"),
    ("` en el mismo objeto: un dato, un campo. Quita el duplicado y usa el nombre que ya existe (o uno solo nuevo).",
     "` in the same object: one datum, one field. Remove the duplicate and use the name that already exists (or a single new one)."),
    # novus_cli review, commit-msg and probe gate
    ("- ⚠️ Tarea abierta sin sonda: ", "- ⚠️ Open task with no probe: "),
    (" (define una con verify_task)", " (define one with verify_task)"),
    ("- ❌ Falta verify de la sonda '", "- ❌ Missing probe verify for '"),
    ("' (última: ", "' (last: "),
    ("nunca ejecutada", "never run"),
    ("🧠 NOVUS RAG — mensaje de commit en ", "🧠 NOVUS RAG — commit message in "),
    ("⛔ Commit bloqueado por NOVUS RAG: corrige el mensaje. Emergencia: git commit --no-verify",
     "⛔ Commit blocked by NOVUS RAG: fix the message. Emergency: git commit --no-verify"),
    ("El contenido preparado en el índice difiere del archivo en disco; no se usan resultados del compilador del disco para el índice.",
     "The staged content in the index differs from the file on disk; compiler results from disk are not used for the index."),
    ("El cambio NO fue verificado. Declarar este SKIP al usuario.",
     "The change was NOT verified. Report this SKIP to the user."),
    # novus_mcp.verify_file and its helpers (OK / SKIP / FAILED / ERROR / TIMEOUT).
    # Full sentences first; fragments around interpolated paths keep paths intact.
    ("⛔ ESTO ES UN FALSO VERDE: la extensión SÍ es verificable, pero la herramienta no está. NO sustituir por py_compile / tests / lectura manual — no detectan lo mismo. Instalar y reintentar.",
     "⛔ THIS IS A FALSE GREEN: the extension IS verifiable, but the tool is missing. Do NOT substitute with py_compile / tests / manual reading — they do not detect the same thing. Install it and retry."),
    ("⚠️ Corregir las causas raíz. PROHIBIDO suprimir con `@ts-ignore` / `any` / `eslint-disable` / `@phpstan-ignore-line` / `# type: ignore`. Tras editar, llamar review_change otra vez.",
     "⚠️ Fix the root causes. FORBIDDEN to suppress with `@ts-ignore` / `any` / `eslint-disable` / `@phpstan-ignore-line` / `# type: ignore`. After editing, call review_change again."),
    ("El verificador no terminó. El cambio NO fue verificado.",
     "The verifier did not finish. The change was NOT verified."),
    ("Sin errores. Safe to proceed.", "No errors. Safe to proceed."),
    ("Archivo no existe.", "File does not exist."),
    ("(verificador retornó código ", "(verifier returned code "),
    (" sin output)", " with no output)"),
    ("(output truncado)", "(output truncated)"),
    # _verify_skip_diagnosis details (fragments around interpolated paths)
    ("Esta copia (", "This copy ("),
    (") no tiene `", ") does not have `"),
    ("`: una copia nueva del repo trae el código, no las dependencias. La copia principal sí las tiene: ",
     "`: a fresh copy of the repo brings the code, not the dependencies. The main copy does have them: "),
    (". Haz que esta copia las tenga (enlazándolas o instalándolas, como trabaje el proyecto) y repite review_change. Este SKIP no cuenta como intento.",
     ". Make this copy have them (link or install them, as the project works) and repeat review_change. This SKIP does not count as an attempt."),
    ("La extensión '", "The extension '"),
    ("' no tiene verificador soportado. Soportadas: ", "' has no supported verifier. Supported: "),
    ("Ni 'ruff' ni 'mypy' están en el PATH del proceso MCP. Se resuelven con shutil.which, así que instalarlos en el venv del proyecto NO basta: hacen falta globales (brew/pipx install ruff).",
     "Neither 'ruff' nor 'mypy' is on the MCP process PATH. They are resolved with shutil.which, so installing them in the project venv is NOT enough: they must be global (brew/pipx install ruff)."),
    ("No se encontró config de eslint en ", "No eslint config was found in "),
    (". Buscadas: ", ". Searched: "),
    ("No existe ", "does not exist "),
    (" y el `tsc` global no es TypeScript (hay un paquete npm llamado `tsc` que no es el compilador). Instala TypeScript en el proyecto.",
     " and the global `tsc` is not TypeScript (there is an npm package named `tsc` that is not the compiler). Install TypeScript in the project."),
    ("Sin verificador available para '", "No verifier available for '"),
    ("' en ", "' in "),
    ("instalar verificador apropiado para esta extensión",
     "install an appropriate verifier for this extension"),
    ("agregar eslint.config.js + npm install --save-dev eslint",
     "add eslint.config.js + npm install --save-dev eslint"),
    ("composer require --dev phpstan/phpstan (o larastan en Laravel)",
     "composer require --dev phpstan/phpstan (or larastan in Laravel)"),
    ("brew install ruff (macOS) o pipx install ruff (Linux) — GLOBAL, no en el venv",
     "brew install ruff (macOS) or pipx install ruff (Linux) — GLOBAL, not in the venv"),
    # novus_mcp.review_change prose and probe section
    ("índice no disponible (no se aplicaron reglas del proyecto ni análisis de impacto)",
     "index unavailable (project rules and impact analysis were not applied)"),
    ("proyecto no está indexado (no se aplicaron reglas del proyecto ni análisis de impacto)",
     "project is not indexed (project rules and impact analysis were not applied)"),
    ("revisor del proyecto falló (no se aplicaron reglas del proyecto ni análisis de impacto)",
     "project reviewer failed (project rules and impact analysis were not applied)"),
    ("motor QA no disponible (comprobaciones locales de QA no ejecutadas)",
     "QA engine unavailable (local QA checks not run)"),
    ("no se pudo consultar Git (se revisaron todas las líneas)",
     "could not query Git (all lines were reviewed)"),
    ("verificador falló para al menos un archivo", "verifier failed for at least one file"),
    ("faltan archivos por leer", "some files could not be read"),
    ("VERIFY_SKIP en ", "VERIFY_SKIP on "),
    (" (verificación no ejecutada)", " (verification not run)"),
    (". Resultado parcial: no es una aprobación global.", ". Partial result: it is not a global approval."),
    ("- ⚠️ Revisión parcial ([REVIEW_INCOMPLETE]): no todas las comprobaciones pudieron completarse.",
     "- ⚠️ Partial review ([REVIEW_INCOMPLETE]): not all checks could be completed."),
    ("_el verificador falló antes de completar la comprobación._",
     "_the verifier failed before completing the check._"),
    ("## Sonda de la tarea", "## Task probe"),
    ("_sin sonda: define una con verify_task(...)_", "_no probe: define one with verify_task(...)_"),
    ("⛔ SONDA BLOQUEADA u obsoleta: no se vuelve a ejecutar. Redefínela con ",
     "⛔ PROBE BLOCKED or stale: it will not be run again. Redefine it with "),
    ("✅ SONDA OK", "✅ PROBE OK"),
    ("❌ SONDA FALLIDA", "❌ PROBE FAILED"),
    ("_Intento ", "_Attempt "),
    # novus_mcp verify_task probe prose
    ("⚠️ Sonda no creada para `", "⚠️ Probe not created for `"),
    ("✅ Sonda creada para `", "✅ Probe created for `"),
    ("`. La primera ejecución debe FALLAR: una sonda sin ejecutar no demuestra nada. Vuelve a llamar a `",
     "`. The first run must FAIL: an unrun probe proves nothing. Call `"),
    ("` cuando el trabajo esté hecho.", "` when the work is done."),
    ("⚠️ La sonda de `", "⚠️ The probe `"),
    ("` no tiene comprobaciones. Redefínela con ", "` has no checks. Redefine it with "),
    ("⚠️ El probe `", "⚠️ The probe `"),
    ("` no tiene sonda. Define una con ", "` is not defined yet. Define one with "),
    ("⛔ BLOCKED — SONDA OBSOLETA para `", "⛔ BLOCKED — STALE PROBE for `"),
    ("⛔ SONDA OBSOLETA para `", "⛔ STALE PROBE for `"),
    ("`: el índice cambió (", "`: the index changed ("),
    ("). Vuelve a definirla con `checks`; no se ejecuta contra un índice distinto al que la basó.",
     "). Redefine it with `checks`; it is not run against an index different from the one it was based on."),
    ("). Vuelve a definirla con `checks` para basarla en el índice actual.",
     "). Redefine it with `checks` to base it on the current index."),
    ("# Sonda — ", "# Probe — "),
    (" comprobación(es), intento ", " check(s), attempt "),
    ("❌ **FAIL** — la sonda no pasa; no está terminada.",
     "❌ **FAIL** — the probe does not pass; it is not finished."),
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
    ("; lo llama `", "; called by `"), ("; llama a `", "; calls `"), ("— llama a `", "— calls `"), ("— lo llama `", "— called by `"), ("(modelo `", "(model `"),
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
    (" (línea ", " (line "),
    ("no la llama, pero depende del texto `", "does not call it, but depends on the text `"),
    # _remote_consumers: full phrases first so short fragments never rewrite
    # other guides (notably bare "llama `" appears in the rules guide).
    ("llama directo a `", "calls directly `"),
    ("llama `", "calls `"),
    ("gateway: expone `", "gateway: exposes `"),
    ("` vía `", "` via `"),
    ("(verbo de la llamada sin confirmar)", "(call verb not confirmed)"),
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
    ("Otros proyectos llaman a este módulo. Si el cambio toca un campo, una ruta o una respuesta, corrígelos en el mismo trabajo:",
     "Other projects call this module. If the change touches a field, a route or a response, fix them in the same job:"),
    ("Proyectos que llaman a endpoints de ", "Projects that call endpoints of "),
    ("Ningún endpoint de este módulo tiene llamadas desde otros proyectos. Sí llaman a otros endpoints de ",
     "No endpoint of this module is called from other projects. These do call other endpoints of "),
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
    ("[rama activa: ", "[active branch: "), (" chunks | indexado: ", " chunks | indexed: "), ("también indexada: ", "also indexed: "),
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
    ("⚠️ Los planes de Novus Rag están desactivados ([workflow] plans). Usa tu planificador o activa `novus-rag config set workflow.plans true`.",
     "⚠️ Novus Rag plans are disabled ([workflow] plans). Use your planner or run `novus-rag config set workflow.plans true`."),
    ("⚠️ review_change está desactivado ([workflow] reviews). Usa tu revisor o activa `novus-rag config set workflow.reviews true`.",
     "⚠️ review_change is disabled ([workflow] reviews). Use your reviewer or run `novus-rag config set workflow.reviews true`."),
    ("⚠️ Las sondas están desactivadas ([workflow] probes). Usa tus pruebas o activa `novus-rag config set workflow.probes true`.",
     "⚠️ Probes are disabled ([workflow] probes). Use your tests or run `novus-rag config set workflow.probes true`."),
    ("⚠️ [Frescura multi-proyecto: verificada solo para", "⚠️ [Multi-project freshness: verified only for"),
    ("los demás proyectos no se pueden verificar aquí. Relee `path:line` antes de editar.]",
     "the other projects cannot be verified here. Re-read `path:line` before editing.]"),
    ("⚠️ [Frescura multi-proyecto no verificable: ninguno de los proyectos consultados es el worktree actual. Relee `path:line` antes de editar.]",
     "⚠️ [Multi-project freshness unverifiable: none of the queried projects is the current worktree. Re-read `path:line` before editing.]"),
    ("⚠️ [Frescura no verificable:", "⚠️ [Freshness unverifiable:"),
    ("` no es el worktree actual. ", "` is not the current worktree. "),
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
    ("## 🚨 El cambio no está terminado: falta otro repositorio", "## 🚨 The change is not finished: another repository is missing"),
    ("Edítalo ahora, aunque esté fuera de esta carpeta: no es un seguimiento para después.",
     "Edit it now, even though it is outside this folder: it is not a follow-up for later."),
    ("## Compilación / linter", "## Compiler / linter"), ("## Patrón y reglas del proyecto", "## Project pattern and rules"),
    ("⚠️ No leídos: ", "⚠️ Not read: "), ("⚠️ No se pudo leer ninguno de los ficheros indicados: ", "⚠️ None of the given files could be read: "),
    ("- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes.", "- ✅ No findings against the project's rules and no pending callers."),
    ("no está indexado: no hay reglas contra las que revisar. Ejecuta `novus-rag sync`.",
     "is not indexed: there are no rules to review against. Run `novus-rag sync`."),
    ("no está indexado: no hay reglas contra las que revisar.", "is not indexed: there are no rules to review against."),
    ("Ejecuta `novus-rag sync`.", "Run `novus-rag sync`."),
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
    ("claves foráneas ", "foreign keys "), ("<entidad>_id`", "<entity>_id`"), ("id_<entidad>`", "id_<entity>`"), ("<entidad>Id`", "<entity>Id`"), ("id<Entidad>`", "id<Entity>`"), ("fechas ", "dates "), ("prefijo `", "prefix `"),
    ("**Columnas booleanas:** ", "**Boolean columns:** "), ("sin prefijo", "no prefix"), ("**Ficheros", "**Files"),
    ("**Sufijo por carpeta:** ", "**Suffix per folder:** "), ("**Rutas HTTP:** segmentos en ", "**HTTP routes:** segments in "),
    (", p. ej. ", ", e.g. "),
    # what the user keeps in Engram (novus_engram.py)
    ("## 🧠 Memoria del proyecto (Engram: lo que decidió el usuario)", "## 🧠 Project memory (Engram: what the user decided)"),
    ("_Lo decidido por el usuario manda sobre lo que se deduce del código._", "_What the user decided wins over what the code suggests._"),
    ("` está APLAZADA**", "` is POSTPONED**"), (" hasta el ", " until "), ("(hasta el ", "(until "), ("(decidido el ", "(decided on "),
    ("Esa fecha ya llegó: confirma con el usuario que ya se puede hacer.", "That date has arrived: confirm with the user that it can be done now."),
    ("Pregunta al usuario antes de empezar: ¿seguro que se hace ya?", "Ask the user before starting: are you sure it is done now?"),
    ("` ya está HECHA** (", "` is already DONE** ("),
    ("Comprueba con el usuario si se pide otra vez o es un cambio sobre lo hecho.", "Check with the user whether it is asked again or is a change on what was done."),
    ("` se CANCELÓ** (", "` was CANCELLED** ("), ("Pregunta antes de retomarla.", "Ask before resuming it."),
    ("** está en curso (desde ", "** is in progress (since "), ("** está pendiente (desde ", "** is pending (since "),
    (" Motivo: ", " Reason: "), ("- 📌 Decisión: ", "- 📌 Decision: "),
    ("Posible relación: ", "Possibly related: "),
    ("Compruébalo con el código antes de preguntar al usuario.", "Check it against the code before asking the user."),
    ("⛔ CONFIRMAR CON EL USUARIO ANTES DE EMPEZAR (ver la memoria del proyecto) — ", "⛔ CONFIRM WITH THE USER BEFORE STARTING (see the project memory) — "),
    (" (convención del usuario)", " (the user's convention)"), ("(convención del usuario)", "(the user's convention)"),
    ("convención del usuario", "the user's convention"),
    ("🧠 NOVUS RAG — revisión de ", "🧠 NOVUS RAG — review of "), (" fichero(s))", " file(s))"),
    ("✅ Nada bloquea. Lee los avisos (⚠️) antes de continuar.", "✅ Nothing blocks. Read the warnings (⚠️) before continuing."),
    ("✅ OK: compilador y patrones del proyecto.", "✅ OK: compiler and the project's patterns."),
    ("⚠️ SIN VERIFICAR: hay VERIFY_SKIP; el cambio NO está verificado. Lee reason= en el detalle antes de continuar.",
     "⚠️ NOT VERIFIED: there is a VERIFY_SKIP; this change is NOT verified. Read reason= in the details before continuing."),
    ("⛔ Commit bloqueado por NOVUS RAG. Corrige lo de arriba (los marcados con ❌). Emergencia: git commit --no-verify",
     "⛔ Commit blocked by NOVUS RAG. Fix what is above (the ones marked ❌). Emergency: git commit --no-verify"),
    ("❌ La revisión encontró fallos que corregir (los marcados con ❌).",
     "❌ The review found problems to fix (the ones marked ❌)."),
    (" error(es) del compilador al comprobar `", " compiler error(s) when checking `"),
    ("`; mira si vienen de este cambio", "`; check whether they come from this change"),
    (" error(es) del compilador/linter fuera de las líneas cambiadas (no bloquean; mira si vienen de este cambio): líneas ",
     " compiler/linter error(s) outside the changed lines (not blocking; check whether they come from this change): lines "),
    ("`: este cambio rompe su compilación — ", "`: this change breaks its compilation — "),
    ("` ya no existe y lo siguen llamando: ", "` no longer exists and is still called from: "),
    (" — actualízalos o conserva el nombre.", " — update them or keep the name."),
    ("## 📌 Lo que decidiste sobre los ficheros de esta tarea", "## 📌 What you decided about this task's files"),
    ("- 📌 Decisión sobre ", "- 📌 Decision about "), ("- 📌 Recordado en Engram sobre ", "- 📌 Remembered in Engram about "), ("- 📌 Recordado en Engram: ", "- 📌 Remembered in Engram: "), (" (en `../", " (in `../"), ("- ✍️ Convención del usuario sobre ", "- ✍️ The user's convention about "),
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
    # CLI audit fixes: review/pack/telemetry/config/task/ask/graph messages.
    ("Ningún otro repositorio indexado llama a las rutas eliminadas.",
     "No other indexed repository calls the removed routes."),
    ("🗄️ Esquema y migraciones fuera de la plantilla del stack:",
     "🗄️ Schema and migrations outside the stack template:"),
    ("🧹 Telemetría borrada.", "🧹 Telemetry cleared."),
    ("ℹ️ No hay cambios que revisar.", "ℹ️ No changes to review."),
    ("⚠️ Sin modelo: se muestra la guía estructural local; se omitieron los resúmenes y las relaciones semánticas.",
     "⚠️ No model: showing the local structural guide; summaries and semantic relations were skipped."),
    ("❌ No se pudo responder: falta el modelo, los embeddings o el proveedor.",
     "❌ Could not answer: the model, embeddings or provider is missing."),
    ("❌ No se pudo generar la guía: falta el modelo, los embeddings o el proveedor.",
     "❌ Could not generate the guide: the model, embeddings or provider is missing."),
    ("   Ejecuta `novus-rag init` para configurarlos o `novus-rag doctor` para revisar el entorno.",
     "   Run `novus-rag init` to configure them or `novus-rag doctor` to check the environment."),
    ("❌ Clave desconocida: ", "❌ Unknown key: "),
    ("   ¿Quisiste decir `", "   Did you mean `"),
    ("   Usa sección.clave; consulta las válidas con `novus-rag config show` o ejecuta `novus-rag init`.",
     "   Use section.key; see valid keys with `novus-rag config show` or run `novus-rag init`."),
    ("❌ Extensión no soportada: ", "❌ Unsupported extension: "),
    (". Soportadas: ", ". Supported: "),
    ("ℹ️ No hay nada que reprocesar: el proyecto no está indexado o no tiene ficheros de esas extensiones.",
     "ℹ️ Nothing to reprocess: the project is not indexed or has no files with those extensions."),
    ("   Ejecuta `novus-rag sync` primero.", "   Run `novus-rag sync` first."),
    ("⚠️ graphify no está instalado: no se puede construir el grafo.",
     "⚠️ graphify is not installed: the graph cannot be built."),
    ("   Instálalo con: uv tool install graphifyy  (o: pipx install graphifyy; ./install.sh lo hace solo)",
     "   Install it with: uv tool install graphifyy  (or: pipx install graphifyy; ./install.sh does it)"),
    (": no se comprobaron los tipos ni el linter.", ": types and linter were not checked."),
    (" Instala: ", " Install: "),
]
# Longest first: a whole sentence must match before any shorter fragment of it.
_ES_EN = sorted(_GUIDE_PAIRS, key=lambda pair: -len(pair[0])) + _ES_EN


_FINDING_LINE = re.compile(r"^- (?:❌|⚠️|🔎|🧪|✅|ℹ️)")
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_CUSTOM_FINDING = re.compile(
    r"^(- (?:❌|⚠️|🔎|🧪|✅|ℹ️) `[^`\n]*` )(.*?)( \[)([^\]\n]*)(\] → )"
)

# User-written text (custom review rule messages and ids) that must survive
# traducir() byte-for-byte. Bounded and deduplicated: the MCP server is long-lived.
_VERBATIM: dict[str, None] = {}
_VERBATIM_MAX = 512
# Custom-rule finding slots: (message slot, id slot) -> (keep message, keep id).
# Tells apart a user-written id equal to Novus Rag's default id from the default itself.
_CUSTOM_SLOTS: dict[tuple[str, str], tuple[bool, bool]] = {}


def keep_verbatim(text: str) -> str:
    """Register a user-written segment so traducir() leaves it untouched."""
    if text:
        text = str(text)
        if text in _VERBATIM:
            _VERBATIM.pop(text)
        elif len(_VERBATIM) >= _VERBATIM_MAX:
            _VERBATIM.pop(next(iter(_VERBATIM)))
        _VERBATIM[text] = None
    return text


def keep_custom_rule(message: str, rule_id: str, keep_message: bool, keep_id: bool) -> None:
    """Register which slots of a custom-rule finding are user text."""
    key = (str(message), str(rule_id))
    if key in _CUSTOM_SLOTS:
        _CUSTOM_SLOTS.pop(key)
    elif len(_CUSTOM_SLOTS) >= _VERBATIM_MAX:
        _CUSTOM_SLOTS.pop(next(iter(_CUSTOM_SLOTS)))
    _CUSTOM_SLOTS[key] = (keep_message, keep_id)


def _traducir_base(texto: str) -> str:
    # "No existe <path>" -> "<path> does not exist" (value first in English).
    texto = re.sub(
        r"No existe ([^\s]*[/\\][^\s]*?)(?=(?:\.(?:\s|$))|\s|$)",
        r"\1 does not exist",
        texto,
    )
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


# Fenced blocks carry code from the project: they are quoted byte for byte.
_CODE_FENCE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,})[^\n`]*\n.*?^(?P=indent)(?P=fence)[ \t]*$",
                         re.DOTALL | re.MULTILINE)


# "  - `web/src/a.vue:6` → `<p>{{ article.body }}</p>`": a line of the project, cited to be edited.
_CITED_LINE = re.compile(r"^([ \t]+- `[^`\n]+:\d+` → )(`.*`)$", re.MULTILINE)


def traducir(texto: str, idioma: str, conservar: tuple[str, ...] = ()) -> str:
    """Translate the finished answer; `conservar` are texts the user wrote, kept as they are."""
    if idioma != "en" or not texto:
        return texto
    # A finding cites code between backticks (`...`). That span is evidence and
    # must survive verbatim even when it contains words the table translates.
    # Only spans that would change are protected, so pairs that include the
    # backticks around unchanged names (naming messages) still match.
    saved: dict[str, str] = {}

    def token_for(segment: str) -> str:
        token = f"\x00SPAN{len(saved)}\x00"
        saved[token] = segment
        return token

    def protect(line: str) -> str:
        match = _CUSTOM_FINDING.match(line)
        if match:
            prefix, message, sep, rule_id, suffix = match.groups()
            keep_message, keep_id = _CUSTOM_SLOTS.get(
                (message, rule_id),
                (message in _VERBATIM, rule_id in _VERBATIM),
            )
            if keep_message and message:
                message = token_for(message)
            if keep_id and rule_id:
                rule_id = token_for(rule_id)
            line = prefix + message + sep + rule_id + suffix + line[match.end():]

        def repl(span_match: re.Match) -> str:
            span = span_match.group(0)
            inner = span[1:-1]
            if _traducir_base(inner) != inner:
                return "`" + token_for(inner) + "`"
            return span
        return _CODE_SPAN.sub(repl, line)

    def keep_block(match: re.Match) -> str:
        block = match.group(0)
        return token_for(block) if _traducir_base(block) != block else block

    texto = _CODE_FENCE.sub(keep_block, texto)
    texto = _CITED_LINE.sub(lambda m: m.group(1) + token_for(m.group(2)), texto)
    for own in sorted(set(conservar), key=len, reverse=True):
        if own in texto and _traducir_base(own) != own:
            texto = texto.replace(own, token_for(own))
    lines = texto.splitlines(keepends=True)
    masked = "".join(protect(line) if _FINDING_LINE.match(line) else line for line in lines)
    out = _traducir_base(masked)
    # Newest first: a protected line may itself hold an earlier token.
    for token, span in reversed(list(saved.items())):
        out = out.replace(token, span)
    return out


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
            propios = tuple(v for v in (*args, *kwargs.values())
                            if isinstance(v, str) and len(v) >= 12 and " " in v)
            return traducir(out, novus_config.output_language(), propios) if isinstance(out, str) else out
        except (ImportError, AttributeError, ValueError):
            return out
    return envuelta


# ── Mensajes de la CLI y del pack (frases fijas; las partes variables quedan igual) ──────────────
CLI_ES_EN = [
    # Route-consumer findings (review output via traducir and CLI helper parity).
    (": la ruta `", ": the route `"),
    ("` ya no existe y la llaman desde otros repos: ", "` no longer exists and is called from other repos: "),
    (" — actualízalos o conserva la ruta.", " — update them or keep the route."),
    ("llama directo a `", "calls directly `"),
    ("gateway: expone `", "gateway: exposes `"),
    ("llama `", "calls `"),
    ("` vía `", "` via `"),
    ("(verbo de la llamada sin confirmar)", "(call verb not confirmed)"),
    ("NOVUS RAG — configuración efectiva", "NOVUS RAG — effective configuration"),
    ("(no existe: valores por defecto)", "(missing: using defaults)"), ("(no existe)", "(missing)"),
    # Context-specific: the path and the suffix after the colon are user data.
    ("(no existe ", "(missing "),
    ("  claves        ", "  keys          "), ("  herramientas  ", "  tools         "), ("  idioma        ", "  language      "),
    ("[rama activa: ", "[active branch: "), (" chunks | indexado: ", " chunks | indexed: "), ("también indexada: ", "also indexed: "),
    ("  ejecutores    modo ", "  executors     mode "), (" a la vez", " at a time"),
    ("mode multi, hasta ", "mode multi, up to "), ("mode solo, hasta ", "mode solo, up to "),
    ("  cadena prim.  ", "  chain primary "), ("  cadena resp.  ", "  chain fallback "),
    ("todas activas (", "all on ("), ("desactivadas: ", "disabled: "), ("cuenta(s) de OpenCode", "OpenCode account(s)"),
    ("repomix, graphify y git presentes", "repomix, graphify and git present"), ("FALTAN: ", "MISSING: "),
    ("Eliminado: ", "Removed: "), ("Ya existe ", "Already exists: "), (": no se toca.", " (left untouched)."),
    ("# Si el cliente no hereda tu shell, añade las variables NOVUS_* de tu entorno a su registro.",
     "# If the client does not inherit your shell, Novus Rag reads ~/.novus-rag/ on its own; NOVUS_* vars in the registration win."),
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
    ("caches eliminados (", "caches removed ("), (" MB). El índice (", " MB). The index ("), ("quedó intacto: no hace falta reindexar.", "is intact: no reindex needed."),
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
    ("(menos plans/, logs/ y demás descartes)", "(minus plans/, logs/ and other exclusions)"),
    ("ficheros de codigo, hermano de uno ya incluido", "code files, sibling of an included one"), ("ficheros de codigo", "code files"),
    ("omitido: el manifiesto de la raiz lo declara dependencia", "skipped: the root manifest declares it a dependency"),
    ("!= esperado", "!= expected"), ("verifica con ", "verify with "), ("Pack listo: ", "Pack ready: "),
    ("repomix fallo", "repomix failed"), ("No se indexa un pack a medias.", "A partial pack is not indexed."),
    ("repomix no está instalado", "repomix is not installed"),
    ("Documentación del proyecto (se indexa como type=documentation):", "Project documentation (indexed as type=documentation):"),
    ("Autodetectados directorios de codigo fuera de la plantilla del stack:", "Auto-detected code directories outside the stack template:"),
    ("Detectando firma tecnológica del proyecto...", "Detecting the project's tech stack..."),
    ("Falta configurar: ", "Not configured yet: "), (" y embeddings", " and embeddings"),
    ("Ejecuta `novus-rag init` para elegir proveedor y save la clave (en ", "Run `novus-rag init` to pick a provider and save the key (in "),
    # Sync/update notices when no providers are configured (non-fatal).
    ("Sin LLM configurado: se indexan estructura, rutas, esquemas y convenciones de nombres; los resúmenes se omiten. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No LLM configured: structure, routes, schemas and naming conventions are indexed; summaries are skipped. To add them: `novus-rag init` and another `sync`."),
    ("no está indexado: no hay reglas contra las que revisar. Ejecuta `novus-rag sync`.",
     "is not indexed: there are no rules to review against. Run `novus-rag sync`."),
    ("⛔ Commit bloqueado por NOVUS RAG. Corrige lo de arriba (los marcados con ❌). Emergencia: git commit --no-verify",
     "⛔ Commit blocked by NOVUS RAG. Fix what is above (the ones marked ❌). Emergency: git commit --no-verify"),
    ("❌ La revisión encontró fallos que corregir (los marcados con ❌).",
     "❌ The review found problems to fix (the ones marked ❌)."),
    ("Sin LLM configurado: el proveedor elegido (opencode) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; los resúmenes se omiten. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No LLM configured: the selected provider (opencode) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; summaries are skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin LLM configurado: el proveedor elegido (openrouter) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; los resúmenes se omiten. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No LLM configured: the selected provider (openrouter) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; summaries are skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: el proveedor elegido (opencode) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: the selected provider (opencode) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: el proveedor elegido (openrouter) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: the selected provider (openrouter) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    ("Sin embeddings configurados: el proveedor elegido (custom) necesita una clave y falta; se indexan estructura, rutas, esquemas y convenciones de nombres; la búsqueda semántica se omite. Para añadirlos: `novus-rag init` y otro `sync`.",
     "No embeddings configured: the selected provider (custom) needs a key and it is missing; structure, routes, schemas and naming conventions are indexed; semantic search is skipped. To add them: `novus-rag init` and another `sync`."),
    (" El proveedor elegido (opencode) necesita una clave y falta.",
     " The selected provider (opencode) needs a key and it is missing."),
    (" El proveedor elegido (openrouter) necesita una clave y falta.",
     " The selected provider (openrouter) needs a key and it is missing."),
    (" El proveedor elegido (custom) necesita una clave y falta.",
     " The selected provider (custom) needs a key and it is missing."),
    # --base / restricted review errors and the truthful demo notice.
    ("❌ --base no se puede combinar con --staged: revisa los cambios confirmados o sin confirmar contra la base, o solo lo preparado.",
     "❌ --base cannot be combined with --staged: review committed or uncommitted changes against the base, or only what is staged."),
    ("❌ No se pudo calcular el merge-base con `", "❌ Could not compute the merge-base with `"),
    ("`: la referencia no existe o el clon no comparte historia común. Ejecuta `git fetch` para traerla o clona con `fetch-depth: 0`.",
     "`: the ref does not exist or the clone has no common history. Run `git fetch` to fetch it or clone with `fetch-depth: 0`."),
    ("Se ejecuta en tu equipo, sin claves ni llamadas a modelos, y no indexa nada tuyo.",
     "It runs on your machine, with no keys and no model calls, and indexes nothing of yours."),
    ("En tu proyecto, `sync` añade resúmenes y búsqueda semántica.",
     "In your own project, `sync` adds summaries and semantic search."),
    ("⚠️ El análisis de la demo continuó sin modelo/embeddings; se muestra la evidencia estructural local.",
     "⚠️ The demo analysis continued without model/embeddings; local structural evidence is shown."),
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
    ("HOME proceso", "process HOME"), ("Home Novus Rag", "Novus Rag home"), ("DB efectiva", "effective DB"),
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
    # CLI audit fixes: review/pack/telemetry/config/task/ask/graph/relang messages.
    ("Ningún otro repositorio indexado llama a las rutas eliminadas.",
     "No other indexed repository calls the removed routes."),
    ("🗄️ Esquema y migraciones fuera de la plantilla del stack:",
     "🗄️ Schema and migrations outside the stack template:"),
    ("🧹 Telemetría borrada.", "🧹 Telemetry cleared."),
    ("ℹ️ No hay cambios que revisar.", "ℹ️ No changes to review."),
    ("⚠️ Sin modelo: se muestra la guía estructural local; se omitieron los resúmenes y las relaciones semánticas.",
     "⚠️ No model: showing the local structural guide; summaries and semantic relations were skipped."),
    ("❌ No se pudo responder: falta el modelo, los embeddings o el proveedor.",
     "❌ Could not answer: the model, embeddings or provider is missing."),
    ("❌ No se pudo generar la guía: falta el modelo, los embeddings o el proveedor.",
     "❌ Could not generate the guide: the model, embeddings or provider is missing."),
    ("   Ejecuta `novus-rag init` para configurarlos o `novus-rag doctor` para revisar el entorno.",
     "   Run `novus-rag init` to configure them or `novus-rag doctor` to check the environment."),
    ("❌ Clave desconocida: ", "❌ Unknown key: "),
    ("   ¿Quisiste decir `", "   Did you mean `"),
    ("   Usa sección.clave; consulta las válidas con `novus-rag config show` o ejecuta `novus-rag init`.",
     "   Use section.key; see valid keys with `novus-rag config show` or run `novus-rag init`."),
    ("❌ Extensión no soportada: ", "❌ Unsupported extension: "),
    (". Soportadas: ", ". Supported: "),
    ("ℹ️ No hay nada que reprocesar: el proyecto no está indexado o no tiene ficheros de esas extensiones.",
     "ℹ️ Nothing to reprocess: the project is not indexed or has no files with those extensions."),
    ("   Ejecuta `novus-rag sync` primero.", "   Run `novus-rag sync` first."),
    ("⚠️ graphify no está instalado: no se puede construir el grafo.",
     "⚠️ graphify is not installed: the graph cannot be built."),
    ("   Instálalo con: uv tool install graphifyy",
     "   Install it with: uv tool install graphifyy"),
    (": no se comprobaron los tipos ni el linter.", ": types and linter were not checked."),
    (" Instala: ", " Install: "),
    # Sync/update preflight, structure-only and status progress lines.
    ("❌ Faltan el LLM y los embeddings: ejecuta `novus-rag init` para configurarlos (o usa `novus-rag sync --structure-only` en CI).",
     "❌ Missing both the LLM and embeddings: run `novus-rag init` to configure them (or use `novus-rag sync --structure-only` in CI)."),
    ("❌ Falta el LLM: ejecuta `novus-rag init` para configurar un proveedor de modelos (o usa `novus-rag sync --structure-only` en CI).",
     "❌ Missing the LLM: run `novus-rag init` to configure a model provider (or use `novus-rag sync --structure-only` in CI)."),
    ("❌ Faltan los embeddings: ejecuta `novus-rag init` para configurarlos (o usa `novus-rag sync --structure-only` en CI).",
     "❌ Missing embeddings: run `novus-rag init` to configure them (or use `novus-rag sync --structure-only` in CI)."),
    ("🧱 Solo estructura: se omiten los resúmenes y la búsqueda semántica.",
     "🧱 Structure only: summaries and semantic search are left out."),
    ("   Sin resúmenes ni búsqueda semántica. Añádelos con `novus-rag init` y `novus-rag sync`.",
     "   No summaries or semantic search. Add them with `novus-rag init` and `novus-rag sync`."),
    (" — sin indexar. Ejecuta: novus-rag sync",
     " — not indexed. Run: novus-rag sync"),
    (" — indexado al ", " — indexed to "),
    ("indexación detenida al ", "indexing stopped at "),
    (". Ejecuta `novus-rag sync` para reanudar.",
     ". Run `novus-rag sync` to resume."),
    (" · faltan ~", " · remaining ~"),
    ("(solo estructura)", "(structure only)"),
    ("Sin estado de sincronización progresiva para ",
     "No progressive sync state for "),
    ("   Ejecuta `novus-rag sync` en ese proyecto para crearlo (o se indexó antes de P7).",
     "   Run `novus-rag sync` in that project to create it (or it was indexed before P7)."),
    ("No hay estados de sincronización progresiva registrados aún.",
     "No progressive sync states recorded yet."),
    ("    Ejecuta `novus-rag sync` en un proyecto para crear uno.",
     "    Run `novus-rag sync` in a project to get one."),
    ("[Nivel de índice]", "[Index level]"),
    (" | rama ", " | branch "),
    (" | estado: ", " | state: "),
    (" | actualizado ", " | updated "),
    ("Estructural (AST, esquema, negocio):",
     "Structural (AST, schema, business):"),
    ("Resúmenes:", "Summaries:"),
    ("Grafo:", "Graph:"),
    ("Convenciones:", "Conventions:"),
    ("Indexado en segundo plano: EN MARCHA — el índice se completa solo.",
     "Background indexing: RUNNING — the index completes on its own."),
    ("Indexado en segundo plano DETENIDO antes de terminar. Reanúdalo desde este proyecto con `novus-rag sync` (continúa, no reinicia).",
     "Background indexing STOPPED before finishing. Resume it from this project with `novus-rag sync` (it continues, it does not restart)."),
    ("Enriquecimiento pausado o parcial. La evidencia publicada sigue disponible. Ejecuta `novus-rag sync` desde este proyecto para reanudarlo.",
     "Enrichment paused or partial. Published evidence is still available. Run `novus-rag sync` from this project to resume."),
    ("Índice completo — todo queryable.",
     "Index complete — everything queryable."),
    ("query_timeout sin límite", "query_timeout no deadline"),
    ("carpeta de configuración", "config dir"),
    ("carpeta config", "config dir"),
    ("  configuración ", "  config        "),
    ("  almacenamiento ", "  storage       "),
    ("telemetría    no disponible (", "telemetry     unavailable ("),
    # Structure-only ask message.
    ("❌ Este índice se construyó sin resúmenes ni búsqueda semántica (solo estructura).",
     "❌ This index was built without summaries or semantic search (structure only)."),
    ("   Ejecuta `novus-rag init` y después `novus-rag sync` para completarlo.",
     "   Run `novus-rag init` and then `novus-rag sync` to complete it."),
    # Deliberately NOT in this table: bare "archivos", "patrones",
    # "no instalado" and "pendiente". They used to be global replacements, so a
    # user path, branch or model id containing those words was rewritten in
    # English. The call sites that print them as standalone literals now call
    # cli_value() explicitly (see below).
]
CLI_ES_EN = sorted(_CLI_PAIRS, key=lambda pair: -len(pair[0])) + CLI_ES_EN
CLI_EN_ES = sorted(_CLI_PAIRS_EN_ES, key=lambda pair: -len(pair[0]))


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
            for en, es in CLI_EN_ES:
                texto = texto.replace(en, es)
            return texto
    except (ImportError, AttributeError, ValueError):
        return texto
    for a, b in CLI_ES_EN:
        texto = texto.replace(a, b)
    return texto


def print_i18n(*args, **kwargs):
    import builtins
    builtins.print(*(cli(a) if isinstance(a, str) else a for a in args), **kwargs)
