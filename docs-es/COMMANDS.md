[← Volver al README](../README.es.md)

# Comandos de Novus Rag

Escribe `novus-rag` en la terminal para ver el menú de comandos. Ejecuta los comandos de indexado
desde el directorio del proyecto, en la rama que quieras indexar.

Los mensajes de la CLI siguen `[output] language` (o `NOVUS_OUTPUT_LANGUAGE`): inglés por defecto y español cuando vale `es`. El asistente de init pregunta el idioma y lo guarda en la configuración; los comandos, las rutas y los identificadores de modelo no cambian. Las comprobaciones y consejos de `doctor` permanecen en inglés en ambos idiomas (las líneas del índice sí siguen el idioma); los mensajes traducidos cubren init, pack, config, status, list y review-checks.

## Uso diario

| Comando | Qué hace |
|---|---|
| `novus-rag` / `novus-rag help` | Ayuda: comandos y contrato. |
| `novus-rag sync [proyecto] [--structure-only]` | Indexado completo. Necesita un LLM y embeddings configurados; si falta alguno, se detiene y dice cuál falta. Por defecto es progresivo: el índice estructural se puede consultar primero (READY) y los embeddings y las fases LLM siguen en segundo plano hasta COMPLETE. Puedes sincronizar varios proyectos a la vez: cada uno se puede usar en cuanto acaba su parte rápida, y las fases en segundo plano van un proyecto detrás de otro. Todas las fases muestran la misma barra de progreso, también cuando la salida se captura, con un ETA calculado a partir del avance observado. `--wait` espera a que terminen; `--force` reindexa desde cero; `--verbose` muestra el informe completo; `--no-hints` silencia las recomendaciones de exclusión. `--structure-only` es la opción explícita para CI: solo estructura, sin resúmenes ni búsqueda semántica. |
| `novus-rag update` | Incremental: solo los ficheros que cambiaron (requiere un sync inicial; sin él se detiene y lo dice). `--verbose` muestra el informe completo. Necesita un LLM y embeddings configurados; si falta alguno, se detiene y dice cuál falta. También escribe los hooks en el repo, para que un agente con otro HOME pase la revisión y reindexe. |
| `novus-rag ask "<pregunta>" [-p a,b]` | Preguntas libres sobre el proyecto respondidas con el índice + el LLM, en el idioma de la pregunta ("de qué va el proyecto", "cómo funciona X"): cita las rutas que usó y avisa cuando el contexto no basta. Necesita un modelo y embeddings configurados. |
| `novus-rag task "<tarea>" -p a,b` | La misma consulta que hace un agente por MCP (`analyze_implementation_task`), desde la terminal: dónde cambiar el código para una tarea y qué más se puede romper. Sin modelo disponible muestra la guía estructural local y dice qué dejó fuera. La sonda ejecutable es opcional y solo del MCP: `verify_task(probe=None, checks=None, ...)` (no existe `novus-rag verify`). |
| `novus-rag review [--staged \| --base <ref>] [paths]` | La revisión que ejecuta el pre-commit con el compilador/linter del proyecto y su propio patrón de nombres, solo sobre las líneas cambiadas; no hace llamadas al modelo. Avisa cuando no hay nada que revisar. `--staged` revisa el índice de Git; `--base <ref>` revisa los cambios confirmados y sin confirmar contra el merge-base de `<ref>` y `HEAD`. Avisa cuando una ruta HTTP eliminada o renombrada se llama desde otro repositorio indexado. Si el árbol de trabajo difiere del índice, la verificación emite `VERIFY_SKIP` (`reason=staged_content_differs`). Sale con 1 y bloquea salvo `[review] mode = "warn"`. El MCP `review_change(paths, project=None, root=None, probe=None)` hace las mismas comprobaciones estáticas completas con la raíz validada y sin registro externo. Informa `[[review.rules]]`, los patrones de nombres del proyecto, `[conventions] rules` y las demás comprobaciones de la revisión aun cuando el compilador pasa. No requiere plan. Con `probe` o una sonda guardada `__voluntary__` también la ejecuta, cuenta un fallo y lleva un contador local e informativo de fallos consecutivos sin tope ni bloqueo de reintentos. Informa `REVIEW_INCOMPLETE` cuando se omitieron, saltaron o fallaron comprobaciones, un `VERIFY_OK` local es por fichero y nunca aprobación global, y no envía nada a un planificador. |
| `novus-rag hooks install|status|uninstall|repo` | Los hooks globales de git (revisión en pre-commit; reindexado en post-merge); `repo` los escribe también en este repo. |
| `novus-rag review-checks` | Todas las comprobaciones de la revisión, activas o no en este proyecto, y tus reglas propias. |
| `novus-rag review-msg <fichero>` | El mensaje de commit contra el estilo del repo (lo que ejecuta el hook `commit-msg`). |
| `novus-rag indexed [--any-branch]` | Sale con 0 si el proyecto y la rama actuales están indexados (lo que preguntan los hooks); `--any-branch` acepta el proyecto indexado en cualquier rama. |
| `novus-rag relang <ext...>` | Reprocesa solo los ficheros ya indexados de esas extensiones de fichero (con o sin el punto inicial, p. ej. `ts` o `.py`) tras cambiar su extractor, sin sync completo; las extensiones no soportadas se rechazan con salida 2. |
| `novus-rag graph` | Rehace el grafo y sus comunidades y actualiza el grafo del índice. |
| `novus-rag watch` | Incremental en bucle mientras editas. |
| `novus-rag pack [--dry-run]` | Genera el pack (o muestra qué entraría y qué exclusiones aplican). |
| `novus-rag status [proyecto] [--all]` | Dice si el proyecto está listo: su porcentaje de indexación (1 a 100), qué falta, si la indexación está en marcha o detenida y el tiempo restante estimado con el avance real (lo indica cuando aún no hay muestras suficientes). `--all` añade los demás proyectos, la configuración efectiva (con las secciones antiguas ignoradas) y el detalle del índice: cobertura semántica, resúmenes, grafo y convenciones. |
| `novus-rag eval` | Suite completa de tests y tus casos reales locales (informa si no hay ninguno): el control de regresiones. Requiere un checkout con el extra dev (`uv sync --extra dev`); desde un wheel imprime un diagnóstico. |
| `novus-rag mcp` | Arranca el servidor MCP por stdio. Lo lanza tu cliente; `uvx novus-rag mcp` funciona sin instalar nada antes. |
| `novus-rag mcp-config <cliente> [--home <dir>] [--no-skill]` | Registro del MCP para `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`, `claude-desktop` o `pi`; `--home <dir>` para una segunda cuenta del cliente. En clientes compatibles (`codex`, `claude`, `opencode`) instala la skill incluida por defecto en la ruta exacta del cliente e imprime un resumen breve de estado; `--no-skill` guarda esa preferencia por cliente y no instala. Otros clientes solo muestran un aviso breve de respaldo `novus_rag_contract()`. |
| `novus-rag skill install --to <destino>` | Exporta los ficheros de la skill a la carpeta de destino exacta (no añade ningún subdirectorio); usa una carpeta de destino nueva. Una skill previa con contenido distinto nunca se sobrescribe, repetir una copia idéntica no reescribe los ficheros y el contenido personalizado ya presente en el destino se conserva. |
| `novus-rag init [--defaults] [--no-skill]` | **Primer paso para uso real**: asistente interactivo para idioma, proveedor de LLM y embeddings (locales o alojados), claves (ocultas; se guardan en `~/.novus-rag/.env`, permisos 600) y workspace. Sin terminal interactiva (o con `--defaults`) escribe la plantilla comentada. `--no-skill` guarda la preferencia para toda la cuenta y evita instalar la skill; sin él se respeta la elección previa. Termina con un resumen de solo lectura de la skill por cliente compatible (ruta, versión, estado, canal, respaldo; la activación en el cliente no es comprobable). |
| `novus-rag config [show]` / `get s.clave` / `set s.clave valor` / `--exclude <ruta>` / `--remove <ruta>` | Ver o cambiar un valor suelto, p. ej. `novus-rag config set output.language es` o `novus-rag config set accounts.mode pinned` + `accounts.account 3` para fijar una cuenta para embeddings y LLM; `set` rechaza claves desconocidas con salida 2; los flags de exclusión escriben `[index] exclude` en el `.novus-rag.toml` del proyecto. |
| `novus-rag list` | Tamaño actual de la base activa en disco (`GiB` y ruta) y, después, proyectos, ramas, chunks y fechas. Las URIs remotas no tienen tamaño local. |

## Tools del MCP para la verificación

| Tool del MCP | Qué hace |
|---|---|
| `verify_task(probe=None, checks=None, project=None, root=None)` | Sonda voluntaria sin plan: `probe` es un identificador local opcional (sin él, `verify_task` usa `__voluntary__`); define `checks=[{kind, run, expect}]` u omítelos para ejecutar la sonda guardada. Devuelve PASS/FAIL/SKIP o un error exacto; `SKIP` no es `PASS`, un fallo nunca bloquea reintentos y el contador informativo de fallos consecutivos es solo de `review_change` y no tiene tope. La raíz validada debe quedar dentro del espacio permitido. No existe el comando CLI `novus-rag verify`. |
| `review_change(paths, project=None, root=None, probe=None)` | Revisión estática completa con el compilador/linter del proyecto, `[[review.rules]]`, `[conventions] rules`, seguridad, llamadores/tests y docs sobre la raíz validada. Funciona sin plan y sin registro externo e informa `[[review.rules]]`, `[conventions] rules` y los patrones de nombres del proyecto aun cuando el compilador pasa. Con `probe` o una sonda guardada `__voluntary__` ejecuta esa sonda, añade `## Sonda de la tarea` (`✅ SONDA OK` / `❌ SONDA FALLIDA`) y cuenta un fallo. Un contador local e informativo de fallos consecutivos no tiene tope y nunca bloquea reintentos (decide el cliente). Informa `REVIEW_INCOMPLETE` cuando se omitieron, saltaron o fallaron comprobaciones, un `VERIFY_OK` local es por fichero y nunca aprobación global, y no envía nada a un planificador. No persiste planes ni registros externos. El `review` de la CLI hace las mismas comprobaciones estáticas, y `review --staged` revisa el índice de Git. |
| `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` | Lee una entrada de contexto local almacenada por `context_id`; filtra secciones/símbolos guardados y acota la respuesta JSON con `max_tokens`. Devuelve un hit o un `CACHE_MISS` estructurado, nunca ejecuta trabajo implícito. |

El servidor expone nueve herramientas: `search_novus_knowledge`, `novus_latency_summary`, `novus_rag_contract`, `list_indexed_projects`, `analyze_implementation_task`, `verify_task`, `review_change`, `analyze_feature` y `get_cached_context`. `register_plan`, `update_subtask` y `plan_status` se retiraron y ya no existen.

`novus_rag_contract()` sin argumentos devuelve el overview, un nombre de sección devuelve esa sección y `section='all'` devuelve el manual completo. El cliente controla su propio flujo y sus reintentos: con evidencia suficiente ya entregada no se hacen llamadas adicionales de recuperación, la lectura de caché se usa solo cuando falta evidencia y `verify_task` es una sonda voluntaria.

Un `CACHE_MISS` nunca dispara un modelo, embeddings, indexado ni herramienta externa; sus motivos estables son `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` y `BUDGET_TOO_SMALL`. Un GAP devuelve la consulta pendiente exacta sin bucle y sin inventar rutas ni tablas.

## Mantenimiento

| Comando | Qué hace |
|---|---|
| `novus-rag restart [--cliente PID]` | Detiene el MCP; el cliente lo relanza en la próxima consulta. Con `--cliente`, solo el de esa sesión. |
| `novus-rag stats` | Ficheros y tokens estimados del pack nativo. |
| `novus-rag telemetry [show\|reset\|record <evento>] [--kind K] [--project P]` | Telemetría local y offline del cumplimiento del contrato del RAG: llamadas a herramientas MCP por proyecto/herramienta, señales de exploración del filesystem desde los hooks, ratio review_change/edit y avisos cuando no se siguió el contrato. Desactivable con `[telemetry] enabled = false`. |
| `novus-rag clean` | Elimina los artefactos locales del proyecto. |
| `novus-rag clean-cache` | Limpia las cachés de la base activa sin borrar el índice. |
| `novus-rag clean-db --yes` | **Destructivo**: borra la base activa y sus cachés (sin `--yes` solo avisa). |
| `novus-rag doctor` | Verifica el entorno: Python del venv (3.12–3.15), venvs, packer nativo, graphify, el proveedor de embeddings activo (OpenCode Gemini, nomic/Ollama, etc.), `~/.novus-rag/.env` y sus permisos. Por cada fallo imprime el comando exacto de arreglo (✅/⚠️/❌); que falte graphify es un aviso porque es opcional (sin comunidades del grafo). Muestra además una sección informativa y de solo lectura con el estado de la skill por cliente compatible (ruta, versión, estado, canal, respaldo; la activación en el cliente no es comprobable) que nunca cuenta como fallo. |
| `novus-rag demo [--dir DIRECTORIO_NUEVO]` | Crea una demo aislada en un directorio temporal nuevo con índice y cachés propios. No necesita claves, no indexa nada tuyo y conserva directorios existentes. Nunca llama a un modelo: usa el índice estructural local, aunque tengas proveedores configurados; termina con una revisión real de un fallo plantado. Espera solo sus proyectos y termina con error si falla algún paso. Solo se indexan los proyectos sintéticos `bench-api`/`bench-web`. La salida de los hijos oculta los nombres conocidos del checkout/workspace y las rutas personales, incluidas las de tracebacks; conserva las citas relativas, el progreso, los fallos y los códigos de salida. |

## Grafo y empaquetado

| Comando | Qué hace |
|---|---|
| `novus-rag graph-build` | Extrae el grafo del proyecto con graphify (AST local, sin claves) y lo deja en la raíz; `graph` además actualiza el índice. Necesita graphify: si falta, explica cómo instalarlo y sale con 1. |
| `novus-rag pack` | El mismo pack nativo que en Daily use; ver arriba. |

El modelo del summarizer (ruta OpenRouter) se cambia en `~/.novus-rag/config.toml` → `[llm] summarizer_model`
(o `NOVUS_SUMMARIZER_MODEL`), sin tocar el código. Después: `novus-rag restart`.

La base activa depende de la configuración de embeddings. Nomic usa
`~/.novus_rag_db_nomic-embed-text`; `text-embedding-3-small` usa `~/.novus_rag_db`.
`NOVUS_RAG_DB` puede apuntar a otra ruta. La instalación está en [INSTALL.md](INSTALL.md).

## Skills y configuración antigua

`novus-rag mcp-config` instala la skill `novus-rag` incluida por defecto en clientes compatibles (`codex`, `claude`, `opencode`), sin sobrescribir personalizaciones ni modificar tus flujos; `--no-skill` la omite, y `novus-rag skill install --to <destino>` instala la copia exacta solo donde pides. La skill viene de una fuente única versionada en inglés para la skill, el brief `client-brief.md`, las instrucciones, las descripciones MCP y `novus_rag_contract` por sección cuando falte o esté desfasada; las guías humanas siguen en ES/EN y los mensajes a la persona usuaria en su idioma, y la fuente operativa única evita cargar traducciones duplicadas. Los clientes sin skills usan `novus_rag_contract()` como respaldo, y una versión desfasada entre skill, manual y contrato se avisa como obsoleta. La instalación nunca se ejecuta en un postinstall ni al arrancar el MCP, y nunca edita `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones personalizadas de clientes ni tu skill personal.

Las convenciones del proyecto van en `[conventions] rules` (ver [REVIEW.md](REVIEW.md)).

Las secciones antiguas `[workflow]` y `[executors]` siguen cargando sin error pero se ignoran, nunca reactivan nada y no se reescriben automáticamente; la CLI muestra un aviso visible, la plantilla nueva no las escribe y se conservan `[llm]`/`[embeddings]` y los modos de consulta. Los límites operativos y la delegación pertenecen al cliente y su harness, nunca al MCP ni a la skill Novus Rag; el cliente controla su propio flujo y sus reintentos.
