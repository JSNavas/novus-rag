# Política de privacidad

[English](PRIVACY.md)

Novus Rag funciona en tu equipo. No tiene cuentas, servidor propio ni analítica: su autor no recibe nada sobre ti, tu código o el uso que haces.

## Qué se queda en tu equipo

| Qué | Dónde |
|---|---|
| El índice: fragmentos de tu código, resúmenes, rutas, tablas y llamadas | `~/.novus_rag_db*` |
| Configuración, estado y guías generadas | `~/.novus-rag/` |
| Claves de API, si las guardas | `~/.novus-rag/.env`, legible solo por tu usuario |
| Contadores de uso y tiempos de respuesta, sin preguntas, rutas ni código | `~/.novus-rag/telemetry.json` |
| Cachés de embeddings y resúmenes | `~/.novus_*cache*` |
| Registro del servidor, con el comienzo de cada pregunta | `~/.novus_mcp.log` |

Son las ubicaciones por defecto; puedes cambiarlas en la configuración.

## Qué se envía y a quién

El texto solo sale de tu equipo hacia los proveedores de LLM y embeddings que **tú** configures:

- **Al indexar:** los fragmentos de tus ficheros, para crear embeddings y resúmenes.
- **Al preguntar o preparar una tarea:** tu pregunta y los fragmentos del índice necesarios para responderla.

Cada proveedor trata ese texto según su propia política de privacidad. OpenRouter recibe además el nombre y la dirección del proyecto Novus Rag, para identificar la aplicación. Si los dos proveedores son locales (Ollama, por ejemplo), este texto no sale de tu equipo.

`novus-rag demo`, `novus-rag sync --structure-only` y `novus-rag review` no llaman a ningún modelo.

Tu agente de IA recibe las respuestas de Novus Rag y las envía a su propio modelo. Eso depende del agente que uses.

La GitHub Action se ejecuta en tu runner de GitHub y escribe el resultado como comentario en tu pull request. No usa ningún modelo.

## Qué puedes decidir

- Dejar ficheros fuera del índice: `novus-rag config --exclude <ruta>`.
- Desactivar los contadores locales: `[telemetry] enabled = false` en `~/.novus-rag/config.toml`.
- La lectura de tus memorias de Engram está desactivada por defecto y, si la activas, es de solo lectura.

## Cómo borrarlo

- `novus-rag clean-cache` borra las cachés y el registro.
- `novus-rag clean-db --yes` borra el índice activo y sus cachés.
- Para borrarlo todo, elimina los ficheros y carpetas de la tabla de arriba.

Lo que un proveedor ya haya recibido se borra con ese proveedor.

## Contacto

Dudas: [abre un issue](https://github.com/JSNavas/novus-rag/issues). Para un problema de seguridad, sigue [SECURITY.md](SECURITY.md). Los cambios de esta política se publican en este fichero y en su historial.
