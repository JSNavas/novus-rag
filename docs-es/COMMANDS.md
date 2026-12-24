[← Volver al README](../README.es.md)

# Comandos de Novus Rag

Escribe `novus-rag` en la terminal para ver el menú de comandos. Ejecuta los comandos de indexado
desde el directorio del proyecto, en la rama que quieras indexar.

Los mensajes de la CLI siguen `[output] language` (o `NOVUS_OUTPUT_LANGUAGE`): inglés por defecto y español cuando vale `es`. El asistente de init pregunta el idioma y lo guarda en la configuración; los comandos, las rutas y los identificadores de modelo no cambian. Las comprobaciones y consejos de `doctor` permanecen en inglés en ambos idiomas (las líneas del índice sí siguen el idioma); los mensajes traducidos cubren init, pack, config, status, list y review-checks.

## Uso diario

| Comando | Qué hace |
|---|---|
| `novus-rag` / `novus-rag help` | Ayuda: comandos y contrato. |
| `novus-rag sync [proyecto]` | Indexado completo. Por defecto es progresivo: el índice estructural se puede consultar en torno a un minuto (READY) y los embeddings y las fases LLM siguen en segundo plano hasta COMPLETE. Todas las fases muestran la misma barra de progreso, también cuando la salida se captura, con un ETA calculado a partir del avance observado. `--wait` espera a que terminen; `--force` reindexa desde cero; `--no-hints` silencia las recomendaciones de exclusión. |
| `novus-rag update` | Incremental: solo los ficheros que cambiaron (requiere un sync inicial). También escribe los hooks en el repo, para que un agente con otro HOME pase la revisión y reindexe. |
| `novus-rag ask "<pregunta>" [-p a,b]` | Preguntas libres sobre el proyecto respondidas con el índice + el LLM, en el idioma de la pregunta ("de qué va el proyecto", "cómo funciona X"): cita las rutas que usó y avisa cuando el contexto no basta. |
| `novus-rag task "<tarea>" -p a,b` | La misma consulta que hace un agente por MCP (`analyze_implementation_task`), desde la terminal: dónde cambiar el código para una tarea y qué más se puede romper. La sonda ejecutable de "hecho" es solo del MCP: `verify_task(ticket)` (no existe `novus-rag verify`). |
| `novus-rag review [ficheros] [--staged]` | La revisión que ejecuta el pre-commit: compilador/linter del proyecto y su propio patrón de nombres, solo sobre las líneas cambiadas. Sale con 1 y bloquea (salvo `[review] mode = "warn"`). El MCP `review_change(paths, ticket=...)` también corre la sonda de la tarea; la CLI no tiene `--ticket`. |
| `novus-rag memory [show [consulta]]` | La memoria del proyecto (Engram): tareas por estado, decisiones, tus convenciones, relaciones. También `memory add <task|decision|convention|relation> <título> [--status --until --why --rule --detail --files]`, `memory done task <título>`, `memory forget <tipo> <título>`. Una regla que contradice o un título casi repetido se rechaza; `--replace` se queda con la nueva. |
| `novus-rag hooks install|status|uninstall|repo` | Los hooks globales de git (revisión en pre-commit; reindexado y cierre de tareas en post-merge); `repo` los escribe también en este repo. |
| `novus-rag review-checks` | Todas las comprobaciones de la revisión, activas o no en este proyecto, y tus reglas propias. |
| `novus-rag review-msg <fichero>` | El mensaje de commit contra el estilo del repo (lo que ejecuta el hook `commit-msg`). |
| `novus-rag indexed` | Sale con 0 si el proyecto y la rama actuales están indexados (lo que preguntan los hooks). |
| `novus-rag relang <ext...>` | Reprocesa solo los ficheros ya indexados de esos lenguajes tras cambiar su extractor (minutos, sin sync completo). |
| `novus-rag graph` | Rehace el grafo y sus comunidades y actualiza el grafo del índice. |
| `novus-rag watch` | Incremental en bucle mientras editas. |
| `novus-rag pack [--dry-run]` | Genera el pack (o muestra qué entraría y qué exclusiones aplican). |
| `novus-rag status` | Configuración efectiva y proyectos indexados, con el hito READY/COMPLETE y la cobertura semántica por proyecto. Mientras se indexa muestra también un ETA estimado a partir del mismo avance que la barra; si aún no hay muestras suficientes lo indica en vez de inventar un plazo. |
| `novus-rag eval` | Suite completa de tests y tus casos reales locales (informa si no hay ninguno): el control de regresiones. Requiere un checkout con el extra dev (`uv sync --extra dev`); desde un wheel imprime un diagnóstico. |
| `novus-rag mcp-config <cliente> [--home <dir>] [--no-skill]` | Registro del MCP para `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`, `claude-desktop` o `pi`; `--home <dir>` para una segunda cuenta del cliente. En clientes compatibles (`codex`, `claude`, `opencode`) instala la skill incluida por defecto en la ruta exacta del cliente e imprime un resumen breve de estado; `--no-skill` guarda esa preferencia por cliente y no instala. Otros clientes solo muestran un aviso breve de respaldo `novus_rag_contract()`. |
| `novus-rag skill install --to <destino>` | Copia los ficheros de la skill a la carpeta de destino exacta (no añade ningún subdirectorio). Repetir una copia idéntica no reescribe los ficheros y el contenido personalizado ya presente en el destino se conserva. |
| `novus-rag init [--defaults] [--no-skill]` | **Asistente interactivo**: idioma, proveedor de LLM, claves (ocultas; se guardan en `~/.novus-rag/.env`, permisos 600), embeddings y workspace. Sin terminal interactiva (o con `--defaults`) escribe la plantilla comentada. `--no-skill` guarda la preferencia para toda la cuenta y evita instalar la skill; sin él se respeta la elección previa. Termina con un resumen de solo lectura de la skill por cliente compatible (ruta, versión, estado, canal, respaldo, Engram; la activación en el cliente no es comprobable). |
| `novus-rag config [show]` / `get s.clave` / `set s.clave valor` / `--exclude <ruta>` / `--remove <ruta>` | Ver o cambiar un valor suelto, p. ej. `novus-rag config set output.language es` o `novus-rag config set accounts.mode pinned` + `accounts.account 3` para fijar una cuenta para embeddings y LLM; los flags de exclusión escriben `[index] exclude` en el `.novus-rag.toml` del proyecto. |
| `novus-rag list` | Tamaño actual de la base activa en disco (`GiB` y ruta) y, después, proyectos, ramas, chunks y fechas. Las URIs remotas no tienen tamaño local. |

## Tools del MCP para la verificación

| Tool del MCP | Qué hace |
|---|---|
| `verify_task(ticket, checks=None)` | La sonda ejecutable de "hecho". Se define al abrir la tarea con `checks=[{kind, run, expect}]` (la primera ejecución debe fallar); las siguientes devuelven PASS/FAIL/BLOCKED. No existe el comando CLI `novus-rag verify`. |
| `review_change(paths, ticket=...)` | Revisión estática más la sonda de la tarea: si falla, arregla y repite la misma sonda. El `review` de la CLI no tiene `--ticket`. |

## Mantenimiento

| Comando | Qué hace |
|---|---|
| `novus-rag restart [--cliente PID]` | Detiene el MCP; el cliente lo relanza en la próxima consulta. Con `--cliente`, solo el de esa sesión. |
| `novus-rag stats` | Ficheros y tokens estimados del pack nativo. |
| `novus-rag telemetry [show\|reset\|record <evento>]` | Telemetría local y offline del cumplimiento del contrato del RAG: llamadas a herramientas MCP por proyecto/herramienta, señales de exploración del filesystem desde los hooks, ratio review_change/edit y avisos cuando no se siguió el contrato. Desactivable con `[telemetry] enabled = false`. |
| `novus-rag clean` | Elimina los artefactos locales del proyecto. |
| `novus-rag clean-cache` | Limpia las cachés de la base activa sin borrar el índice. |
| `novus-rag clean-db --yes` | **Destructivo**: borra la base activa y sus cachés (sin `--yes` solo avisa). |
| `novus-rag doctor` | Verifica el entorno: Python del venv (3.12–3.15), venvs, packer nativo, graphify, el proveedor de embeddings activo (OpenCode Gemini, nomic/Ollama, etc.), `~/.novus-rag/.env` y sus permisos. Por cada fallo imprime el comando exacto de arreglo (✅/⚠️/❌); que falte graphify es un aviso porque es opcional (sin comunidades del grafo). Muestra además una sección informativa y de solo lectura con el estado de la skill por cliente compatible (ruta, versión, estado, canal, respaldo, Engram; la activación en el cliente no es comprobable) que nunca cuenta como fallo. |
| `novus-rag demo [--dir DIRECTORIO_NUEVO]` | Crea la demo en un directorio temporal nuevo con índice, cachés y memoria propios. Conserva directorios existentes. Usa tus proveedores de modelos configurados (puede consumir cuota), espera solo sus proyectos y termina con error si falla algún paso. Solo se indexan los proyectos sintéticos `bench-api`/`bench-web`. La salida de los hijos oculta los nombres conocidos del checkout/workspace y las rutas personales, incluidas las de tracebacks; conserva las citas relativas, el progreso, los fallos y los códigos de salida. |

## Grafo y empaquetado

| Comando | Qué hace |
|---|---|
| `novus-rag graph-build` | Solo extrae el grafo del proyecto con graphify (AST local, sin claves) y lo deja en la raíz; `graph` además actualiza el índice. |
| `novus-rag pack` | El mismo pack nativo que en Daily use; ver arriba. |

El modelo del summarizer (ruta OpenRouter) se cambia en `~/.novus-rag/config.toml` → `[llm] summarizer_model`
(o `NOVUS_SUMMARIZER_MODEL`), sin tocar el código. Después: `novus-rag restart`.

La base activa depende de la configuración de embeddings. Nomic usa
`~/.novus_rag_db_nomic-embed-text`; `text-embedding-3-small` usa `~/.novus_rag_db`.
`NOVUS_RAG_DB` puede apuntar a otra ruta. La instalación está en [INSTALL.md](INSTALL.md).
