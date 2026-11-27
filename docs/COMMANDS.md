# Comandos de NOVUS RAG

Escribe `novus-rag` en la terminal para ver el menú de comandos. Para indexar,
ejecuta los comandos desde el directorio del proyecto y la rama deseada.

## Uso diario

`novus-rag <comando>` (los nombres de siempre, `novus-rag sync`, `novus-rag update`…, son atajos a ella).

| Comando | Función |
|---|---|
| `novus-rag` / `novus-rag help` | Ayuda: comandos y contrato. |
| `novus-rag sync [proyecto]` | Indexación completa del proyecto y la rama actuales. |
| `novus-rag update` | Incremental: solo los ficheros que cambiaron (requiere un sync inicial). |
| `novus-rag relang <ext...>` | Reprocesa solo los ficheros ya indexados de esos lenguajes tras cambiar su extractor (minutos, sin sync completo). |
| `novus-rag graph` | Rehace el grafo y sus comunidades. |
| `novus-rag watch` | Incremental en bucle mientras editas. |
| `novus-rag pack [--dry-run]` | Genera el pack (o muestra qué entraría y con qué exclusiones). |
| `novus-rag status` | Configuración efectiva y proyectos indexados. |
| `novus-rag eval` | Suite + eval del repo + tareas reales locales: el control de regresiones. |
| `novus-rag mcp-config <cliente>` | Registro del MCP para `claude`, `codex` u `opencode`. |
| `novus-rag init` | **Asistente interactivo**: idioma, proveedor de LLM, claves (no se muestran; van a `~/.novus/.env`, 600), embeddings y workspace. Sin terminal interactiva (o con `--defaults`) escribe la plantilla comentada. |
| `novus-rag config [show]` / `get s.clave` / `set s.clave valor` | Ver o cambiar un valor suelto, p. ej. `novus-rag config set output.language en`. |
| `novus-list` | Lista proyectos, ramas, chunks y fechas de la base activa. |

## Mantenimiento

| Comando | Función |
|---|---|
| `novus-rag restart [--cliente PID]` | Detiene el MCP; el cliente lo relanza en la próxima consulta. Con `--cliente`, solo el de esa sesión. |
| `novus-rag stats` | Líneas y tokens del `repomix-output.xml` actual. |
| `novus-rag clean` | Elimina artefactos locales del proyecto. |
| `novus-rag clean-cache` | Limpia los cachés de la ruta activa sin borrar el índice. |
| `novus-rag clean-db --yes` | **Destructivo**: borra la base activa y sus cachés (sin `--yes` solo avisa). |

Los atajos del shell (`novus-rag restart`, `novus-stats`, `novus-rag clean-cache`, `novus-rag clean-db`) llaman a
estos subcomandos.

## Grafo y empaquetado

| Comando | Función |
|---|---|
| `novus-rag graph-build` (atajo `graph`) | Extrae el grafo del proyecto con graphify y lo expone en la raíz. |
| `graph-watch` | Vigila cambios con Graphify. |
| `graph-tree` | Muestra el árbol del grafo. |
| `graph-remove` | Borra `graphify-out` y su caché. |
| `novus-rag pack` (atajo `mix`) | Genera el paquete Repomix del proyecto. |

El modelo del summarizer (ruta OpenRouter) se cambia en `~/.novus/config.toml` → `[llm] summarizer_model`
(o `NOVUS_SUMMARIZER_MODEL`), sin tocar el código. Tras cambiarlo: `novus-rag restart`.

La base activa depende de la configuración de embeddings de la terminal. Nomic
usa `~/.novus_rag_db_nomic-embed-text`; `text-embedding-3-small` usa la base
histórica `~/.novus_rag_db`. `NOVUS_RAG_DB` puede especificar otra ruta.
La instalación y más detalles están en [README.md](../README.md).
