[← Volver al README](../README.es.md)

# 🧠 Engram — memoria persistente (opcional)

[Engram](https://github.com/Gentleman-Programming/engram) es un servidor MCP de memoria que
sobrevive entre sesiones. Novus Rag conoce el código; Engram conoce el historial de decisiones, los
bugs encontrados y las convenciones acordadas. Es opcional y está desactivado por defecto: Novus Rag funciona sin él.

## Activación opt-in (desactivada por defecto)

La memoria del proyecto es opt-in: `[memory] enabled = false` es el valor por defecto. Mientras está
desactivada hay acceso cero a Engram —sin lectura, escritura, subproceso, binario ni SQLite— y
`remember`, `forget` y `project_memory` devuelven un aviso; `memory add`, `memory done` y
`memory forget` de la CLI salen con error y no escriben nada, `memory show` solo imprime el aviso y
los hooks de memoria no hacen nada.

Actívala explícitamente con `[memory] enabled = true`. Los datos antiguos de Engram quedan intactos y
el reindexado es independiente de la memoria; tener la skill instalada no activa Engram. `novus-rag init`
pregunta si activarla: en una instalación nueva la memoria queda desactivada por defecto (`n`), si la
configuración existente ya tenía `[memory] enabled = true` Enter la conserva activada y responder que
no la apaga. Cuando la memoria está activada y falta el binario `engram`, `extras` pregunta aparte si
instalarlo (por defecto No) y solo entonces usa Homebrew o Go; con la memoria desactivada no se
pregunta nada de Engram ni se toca nada. El estado se ve en `novus-rag status` y `novus-rag doctor`.

## Novus Rag es el cerebro, Engram la memoria

El código no puede decir que una fase se aplazó hasta una fecha, que un proyecto en español está
migrando al inglés o que `shop-web` es el front de `shop-api`. Solo tú puedes, y tiene que valer en
cada chat nuevo. Novus Rag lo guarda en Engram con tres tools:

| Tool | Qué hace |
|---|---|
| `remember(kind, title, ...)` | Cuando decides usar la memoria, el agente guarda lo que decides: una **tarea** y su estado (`pending`, `in_progress`, `done`, `postponed` con `until` y `why`, `cancelled`), una **decisión**, una **convención** que dictas (`rule=lang=en`, `verb.delete=remove`, `table_lang=es`…) o una **relación** entre proyectos (`role=front`, `with_project=shop-api`). Mismo proyecto y título = la misma entrada: una tarea se cierra guardándola otra vez con `status="done"`. |
| `forget(kind, title)` | Cuando retiras algo ("olvida eso", "ya no va"), puedes decidir borrarlo. La memoria es del RAG y puede mantenerse verdadera a petición: las entradas pueden actualizarse cuando cambias de idea y las tareas cerrarse al terminarlas. |
| `project_memory(project, query?)` | Dónde nos quedamos: tareas por estado, decisiones, tus convenciones y relaciones. Cada tarea muestra su `detail` acotado (hasta 800 caracteres, `…` si se recorta); sin query, las tareas `done` se limitan a las 5 últimas. Puedes llamarla cuando decidas consultar memoria, por ejemplo al empezar un chat nuevo o cuando preguntas si algo se hizo. |

Cuando la memoria está activada y decides usarla, se usa donde importa:

- `analyze_implementation_task` y `analyze_feature` empiezan con **🧠 Memoria del proyecto** cuando
  la tarea coincide con algo recordado. Una tarea aplazada, hecha o cancelada hace que la guía diga
  **⛔ confirmar con el usuario antes de empezar**. Y una tarea que reporta un fallo sobre algo que
  una tarea hecha entregó (con su commit) recibe el aviso de **⚠️ posible regresión**: qué cambió
  desde ese commit, con el `git log` para compararlo.
- Tus convenciones **ganan al patrón medido** en `review_change` y en "✍️ Cómo nombrar lo que crees":
  un proyecto en español que decidió "código nuevo en inglés" se revisa en inglés desde entonces.

**Decisiones ligadas a ficheros.** `remember(..., files=["src/payments/", "**/*.gateway.ts"])` liga
una entrada a ficheros, carpetas o globs. Quien los toque después la ve: `review_change` (y por tanto
el pre-commit) lista "📌 Decisión sobre `src/payments/charge.service.ts`: …", y
`analyze_implementation_task` añade "📌 Lo que decidiste sobre los ficheros de esta tarea". Las
tareas cerradas por un merge guardan el commit que las cerró.

**La memoria no se contradice.** Si una convención nueva dice `lang=en` y otra entrada ya dice
`lang=es`, o una entrada nueva tiene casi el mismo título que una existente, no se guarda nada: el
agente recibe con qué choca y te pregunta cuál vale. Con tu respuesta guarda otra vez con
`replace=True` (la regla vieja se quita de su entrada) o reutiliza el título existente.

Mientras la memoria está desactivada (por defecto) o Engram no está instalado, todo esto simplemente no aparece y el RAG funciona como antes.

### Qué guarda Engram

| Categoría | Ejemplos |
|---|---|
| **Planes activos** | `#NombreProyecto-PLAN`: pasos antes de un cambio grande |
| **Bugs conocidos** | `#NombreProyecto`: errores encontrados, causa raíz, solución aplicada |
| **Buenas prácticas** | `#NombreProyecto-BEST-PRACTICES`: convenciones del proyecto |
| **Contexto de sesión** | Qué se hizo en la sesión anterior, qué quedó pendiente |

### Puntos de continuación

Cuando la memoria está activada y decides usarla, una tarea larga puede continuar en una sesión nueva sin la conversación anterior. Puedes llamar a `project_memory(project)` (y/o usar el bloque de memoria que devuelven `analyze_implementation_task` o `analyze_feature`) cuando decidas retomar desde memoria: lee las tareas `in_progress` y `pending` y el `detail` de las tareas `done` recientes, y continúa desde la primera subtarea sin terminar sin repetir lo que ya está hecho. Consultar memoria es opcional; nada obliga a llamarla antes de shell, antes de planificar ni tras cada subtarea.

Cada subtarea puede ser una entrada `kind="task"` con el mismo `plan="<plan>"`, un título estable `title="<plan> · S<N>: <subtítulo>"` y estado `pending`, `in_progress`, `done`, `postponed` o `cancelled`; `files=[...]` cuando aplica. Mismo proyecto + kind + título = la misma entrada, que se actualiza al guardarla otra vez. Cuando decidas guardar o actualizar una entrada de subtarea, puedes llamar a `remember` con su `detail` como punto de continuación legible:

```text
PUNTO DE CONTINUACIÓN
- Objetivo / plan:
- Checklist: [x] ... / [ ] ...
- Hecho y dónde se quedó:
- Hallazgos / decisiones / trampas:
- Ficheros / commits:
- Comandos / pruebas y resultado:
- Siguiente paso:
```

El detail puede escribirse en el idioma del usuario. Ejemplo: un plan de 10 subtareas; tras 3 hechas, esas 3 entradas done conservan su detail y las 7 restantes siguen `pending`. Una sesión nueva puede decidir llamar a `project_memory(project)` y continuar por la primera subtarea `pending` o `in_progress` con todo el contexto. Si la memoria está desactivada, no llames a `remember` ni a `project_memory` ni asumas que existe memoria guardada.

### Configuración en Claude Code

**Opcional.** Cuando la memoria está activada (`[memory] enabled = true`), Novus Rag expone `remember`, `forget` y `project_memory` y usa el binario `engram`, así que no necesitas el MCP propio de Engram para el RAG. Regístralo solo si además quieres las herramientas genéricas de Engram (`mem_search`, resúmenes de sesión, etc.).

Engram corre como servidor MCP. Para no aprobar cada llamada a mano, permite sus tools en
`~/.claude/settings.json`:

```json
// ~/.claude/settings.json → permissions.allow
"mcp__engram__mem_search"
"mcp__engram__mem_save"
"mcp__engram__mem_context"
"mcp__engram__mem_session_summary"
"mcp__engram__mem_get_observation"
"mcp__engram__mem_update"
"mcp__engram__mem_session_start"
"mcp__engram__mem_session_end"
"mcp__engram__mem_stats"
"mcp__engram__mem_timeline"
"mcp__engram__mem_capture_passive"
"mcp__engram__mem_merge_projects"
"mcp__engram__mem_judge"
"mcp__engram__mem_suggest_topic_key"
"mcp__engram__mem_save_prompt"
"mcp__engram__mem_current_project"
```

### Flujo RAG + Engram (en cada sesión)

```
Al empezar una consulta (solo con [memory] enabled = true):
  · project_memory(project)              → dónde nos quedamos: tareas abiertas y detail reciente de las hechas
  · Tarea de feature completa (≥2 secciones):
      1. analyze_feature("<nombre>")  → secciones en paralelo (business +
         conventions + architecture + deps + snippets)
      2. mem_search #[Proyecto]       → qué decidimos ANTES sobre esto

  · Pregunta puntual (1 sección):
      1. search_novus_knowledge(query, type_filter)  → la sección exacta
      2. mem_search #[Proyecto]                      → memoria histórica

Al terminar la sesión:
  mem_session_summary → guardar qué se hizo y qué quedó pendiente
```

`mem_search` y `mem_session_summary` son del MCP **opcional** de Engram. La misma memoria ya está
disponible desde Novus Rag con las tools del MCP `project_memory`, `remember` y `forget` (solo con
`[memory] enabled = true`); registra el MCP de Engram solo si además quieres sus herramientas genéricas.

El contrato del agente (`novus_rules.py`, entregado por el MCP) hace de `analyze_feature` la ruta por
defecto: una llamada en vez de una cadena de búsquedas en serie.
