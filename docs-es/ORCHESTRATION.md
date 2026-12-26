[← Volver al README](../README.es.md)

# 🧭 Orquestación (retirada)

Novus Rag es un servidor MCP técnico neutral más la skill `novus-rag` preferente. Su trabajo es devolver evidencia indexada; decidir cómo partir el trabajo, qué agentes lanzar y en qué orden corresponde al usuario y al cliente.

El antiguo orquestador que guardaba planes, asignaba tickets y seguía subagentes está **retirado** y ya no se distribuye (`orchestrator.py` no se empaqueta). Las tools retiradas `register_plan`, `update_subtask` y `plan_status` se eliminaron del registro MCP y no están disponibles.

## Lo que ya no forma parte del producto

- Sin registro de planes, numeración de tickets ni estado de subtareas en Novus.
- Sin herencia de tickets, sin preparación de guías para tickets y sin escrituras de memoria desde los hooks.
- El MCP expone solo las tools neutrales vigentes, incluidas `search_novus_knowledge`, `analyze_implementation_task`, `analyze_feature`, `review_change`, `verify_task` y `get_cached_context`.
- La skill `novus-rag` es la guía operativa preferente para clientes compatibles; `novus_rag_contract()` sigue siendo el respaldo en clientes sin skills: sin argumentos devuelve el overview, un nombre de sección devuelve esa sección y `section='all'` devuelve el manual completo. Los clientes compatibles instalan la skill sin sobrescribir una skill previa con contenido distinto, y `novus-rag skill install --to <destino>` exporta la copia exacta a una carpeta de destino nueva.

## Migración compatible de configuración

Los ficheros de configuración que aún contengan secciones `[workflow]` o `[executors]` siguen cargando sin error: ambas secciones se ignoran, nunca reactivan la orquestación y Novus nunca reescribe los ficheros del usuario automáticamente.

```toml
[workflow]                 # legacy section: ignored
enabled = true             # has no effect

[executors]                # legacy section: ignored
mode = "multi"             # has no effect
```

Elimina esas secciones a mano cuando te convenga, o déjalas donde están; la configuración efectiva no cambia en ningún caso y `novus-rag status` informa de las secciones heredadas ignoradas.

## Herramientas vigentes

| Necesidad | Tool |
|---|---|
| Evidencia indexada y huecos | `search_novus_knowledge`, `analyze_feature`, `analyze_implementation_task` |
| Caché local de contexto | `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` |
| Revisión y sondas | `review_change`, `verify_task` |
| Inventario y contrato | `list_indexed_projects`, `novus_rag_contract` |
| Memoria (opt-in) | `remember`, `forget`, `project_memory` |
| Mediciones locales | `novus_latency_summary` |

La lista completa y los contratos están en [MCP-TOOLS.md](MCP-TOOLS.md).

## Límites y delegación

Los límites 15/5/2 y la delegación pertenecen a T3 o al cliente y su harness, no al servidor MCP de Novus ni a la skill. Novus no los impone, no lanza agentes y no cuenta intentos de subtarea.

Decidir el flujo, el orden del trabajo y qué agente hace cada cosa es decisión del usuario; Novus solo aporta evidencia, revisión local y sondas opcionales.

## Roles (los decide el usuario)

| | Qué hace Novus | Qué hace el usuario o el cliente |
|---|---|---|
| Consultas al índice | Devuelve evidencia con `path:line`, frescura y notas GAP | Elige la tarea y la siguiente consulta |
| Revisión y sondas | Ejecuta `review_change` y `verify_task` | Pide revisión y decide si continuar |
| Orquestación | Nada: retirada | Planifica, delega y aplica sus propios límites |

`analyze_implementation_task` resuelve una tarea sin imponer un plan; `review_change` revisa ficheros sin registro externo.

## Revisión y sondas

`review_change(paths, project=None, root=None, probe=None)` revisa ficheros editados con una raíz validada y no necesita registro externo. Con `probe="id"` o una sonda guardada `__voluntary__` también ejecuta esa sonda, añade `## Sonda de la tarea` con `✅ SONDA OK` o `❌ SONDA FALLIDA` e informa cuántos fallos consecutivos hubo; su contador local de fallos consecutivos (TTL 24 h, por proyecto y sonda o por ficheros sin sonda) se reinicia con un pase limpio, no tiene tope y nunca bloquea reintentos ni obliga a parar (el cliente decide si reintenta). Informa `REVIEW_INCOMPLETE` cuando se omitieron, saltaron o fallaron comprobaciones, y un `VERIFY_OK` local es por fichero y nunca aprobación global. No se envía nada a un planificador, y los hallazgos vuelven a la sesión que llama sin persistir planes ni registros externos ni escribir memoria. `verify_task(probe=None, checks=None, project=None, root=None)` ejecuta una sonda opcional con `probe` como identificador local opcional; sin él usa el identificador local reservado `__voluntary__`. Los resultados de sonda son evidencia tipo PASS / FAIL / SKIP, `SKIP` no es `PASS` y un fallo nunca bloquea un intento posterior de `verify_task` (el contador informativo es solo de `review_change`).

## Sin Engram

La memoria de proyecto es opt-in: `[memory] enabled = false` por defecto, y con ella desactivada Novus no accede a Engram en absoluto y todos los hooks de memoria son no-op. Los datos antiguos de Engram quedan intactos. Actívala de forma explícita con `[memory] enabled = true`; la CLI y `novus-rag doctor` muestran el estado.
