[← Volver al README](../README.es.md)

# 🧠 Engram y Novus Rag

Novus Rag conoce el código. [Engram](https://github.com/Gentleman-Programming/engram) recuerda decisiones.
Son herramientas separadas y ninguna necesita a la otra. Solo hay una forma de usar la memoria: la de Engram. Novus Rag nunca escribe en Engram, nunca lo ejecuta y nunca cambia ni borra lo que guardas ahí.

## Usar ambos

Registra el servidor MCP de Engram como explica su propio README:
<https://github.com/Gentleman-Programming/engram>

Registra el servidor MCP de Novus Rag como explica [CLIENTS.md](CLIENTS.md). Cada servidor tiene sus propias tools: el agente guarda, busca, actualiza y borra memorias con las de Engram.

| Pregunta | Herramienta |
|---|---|
| ¿Cómo funciona el código, dónde está un símbolo, qué cambia si edito esto, esto sigue las convenciones del proyecto? | Novus Rag |
| ¿Qué decidimos antes, por qué, qué se probó y falló, qué quedó pendiente? | Engram |

## Ver tus decisiones en guías y revisiones

Novus Rag también puede leer Engram, para que una guía o una revisión le diga al agente qué decidiste ya sobre los ficheros que va a tocar. Está apagado por defecto. Para activarlo:

```bash
novus-rag config set memory.enabled true
```

Eso escribe `[memory] enabled = true` en `~/.novus-rag/config.toml`. El acceso es de solo lectura y tus memorias actuales sirven tal como están, sin ningún formato especial:

- **Una memoria que nombra un fichero** aparece cuando una tarea o una revisión toca ese fichero. Hasta tres por respuesta, primero las más recientes.
- **Una tarea aplazada o cancelada** hace que la guía te pregunte antes de empezar. **Una terminada** se menciona, por si la petición la repite.

Para que una tarea tenga estado, su memoria necesita una línea `Status:`: `pending`, `in_progress`, `done`, `postponed` o `cancelled`. `Until: 2027-01-15` y `Why: <motivo>` son opcionales:

```text
Status: postponed
Until: 2027-01-15
Why: finanzas no ha aprobado los reembolsos parciales
Files: src/modules/refunds/refunds.service.ts
```

Con la lectura apagada, Novus Rag ni siquiera abre la base de datos de Engram. `novus-rag status` y `novus-rag doctor` muestran la memoria solo cuando está activada.

## Continuar un plan en otra sesión

La skill `novus-rag` incluye una [página de memoria](../skills/novus-rag/references/memory.md) para el agente que planifica: qué guardar, cuándo y cómo mantener una memoria por paso para que otra sesión continúe donde quedó la anterior. Usa las tools y el formato de Engram.

Línea sugerida para `AGENTS.md`:

```text
Usa Novus Rag para estructura y convenciones del código; usa Engram para decisiones y memoria de sesión.
```

## Si usaste una versión anterior

Las tools `remember`, `forget` y `project_memory` ya no existen: usa las de Engram. Lo que guardaron sigue en Engram, su propia búsqueda lo encuentra y Novus Rag todavía lo entiende cuando la lectura está activada.

Novus Rag ya no cierra tareas al hacer merge ni escribe el estado del proyecto al hacer push. Ahora la skill le indica al agente que lo haga con las tools de Engram.

Las convenciones de nombres nuevas van en el `.novus-rag.toml` del proyecto bajo `[conventions] rules` (ver [REVIEW.md](REVIEW.md)). Las que dictaste antes siguen funcionando mientras la lectura esté activada; si no coinciden, manda el fichero.
