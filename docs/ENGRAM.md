[← Volver al README](../README.md)

# 🧠 Engram — memoria persistente

El servidor MCP de memoria que sobrevive entre sesiones: qué guarda, cómo se configura y cómo se combina con el RAG.

## 🧠 Engram — Memoria Persistente

Engram es el sistema de memoria que sobrevive entre conversaciones. Mientras el RAG conoce el código, Engram conoce el historial de decisiones, bugs encontrados y convenciones acordadas.

### Qué guarda Engram

| Categoría | Ejemplos |
|---|---|
| **Planes activos** | `#NombreProyecto-PLAN` — pasos antes de ejecutar un cambio grande |
| **Bugs conocidos** | `#NombreProyecto` — errores encontrados, causa raíz, solución aplicada |
| **Best practices** | `#NombreProyecto-BEST-PRACTICES` — convenciones del proyecto |
| **Contexto de sesión** | Qué se hizo en la sesión anterior, qué quedó pendiente |

### Configuración en Claude Code

Engram corre como servidor MCP. Las 16 herramientas están pre-autorizadas en `~/.claude/settings.json` con `defaultMode: acceptEdits`, así que no piden aprobación manual.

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
Al iniciar consulta:
  · Tarea de feature completa (≥2 secciones):
      1. analyze_feature("<nombre>")  → 7 secciones en paralelo (business +
         conventions + architecture + deps + snippets) en ~20s
      2. mem_search #[Proyecto]       → qué decidimos ANTES sobre esto

  · Query puntual (1 sola sección):
      1. search_novus_knowledge(query, type_filter)  → la sección exacta
      2. mem_search #[Proyecto]                      → memoria histórica

Al terminar sesión:
  mem_session_summary → guardar qué se hizo, qué quedó pendiente
```

El contrato del agente (`novus_rules.py`, entregado por el MCP) prioriza
`analyze_feature` como ruta default desde V11.9.42 (ver benchmark abajo:
-36% latencia, -80% tool calls vs el pipeline serial viejo).

---

