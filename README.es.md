<div align="center">

<img src="https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/novus-rag-full.png" alt="Novus Rag" width="260">

### Tu agente de IA no conoce tu proyecto. Por eso lo rompe.

Novus Rag le da la imagen completa antes de escribir una línea: cómo funciona todo, dónde editar, qué depende de ello y qué reglas seguir. Así puede planificar como si hubiera creado el proyecto.

**RAG + servidor MCP para Claude Code, Codex, OpenCode, Cursor, Pi, Gentle Shell y más**

[![PyPI](https://img.shields.io/pypi/v/novus-rag)](https://pypi.org/project/novus-rag/)
[![CI](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml/badge.svg)](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml)
[![Licencia: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)

[Inicio rápido](#inicio-rápido) · [Úsalo con tu agente](#úsalo-con-tu-agente) · [Qué detecta](#qué-detecta) · [Docs](#documentación) · [English](https://github.com/JSNavas/novus-rag/blob/main/README.md)

</div>

<div align="center">

<img src="https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/demo-plan-review.gif" alt="Instalar, configurar e indexar; después, la misma tarea sin y con Novus Rag: solo, el agente busca fichero a fichero y su plan olvida el cliente web; con Novus Rag pregunta una vez y planifica los dos repositorios; al final, una revisión detecta dos reglas del proyecto incumplidas y el agente las corrige" width="860">

<sub>Grabaciones reales de terminal en una tienda de ejemplo, con las esperas acortadas y las respuestas de Novus Rag en extracto. Una ejecución por lado; <a href="https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md">las mediciones repetidas están aquí</a>.</sub>

</div>

## Qué hace

Un agente que no conoce tu proyecto adivina: edita el fichero equivocado, olvida un consumidor o rompe algo que funcionaba. Novus Rag le da antes la imagen completa.

| | |
|---|---|
| **Conocimiento** | Indexa cómo funciona tu proyecto: rutas, llamadas, tablas, reglas de negocio, tests, resúmenes y convenciones, en todos tus repositorios. |
| **Planificar con contexto** | Antes de un cambio, el agente recibe los ficheros que debe editar, los patrones que debe seguir y lo que el cambio puede afectar, con `ruta:línea`. |
| **Evitar regresiones** | Muestra los llamadores, los tests y los consumidores de otros repositorios antes de editar, y los vuelve a comprobar después. |
| **Convenciones y buenas prácticas** | Revisa el resultado contra las reglas medidas en tu propio código. |

Todo parte de un índice de tu proyecto: `novus-rag sync`.

## Inicio rápido

Requiere macOS o Linux, Python 3.12–3.15, [`uv`](https://docs.astral.sh/uv/) y `git`.

### Pruébalo

```bash
uv tool install novus-rag
novus-rag demo                          # sin claves; no indexa nada tuyo
```

### Úsalo en tu proyecto

```bash
novus-rag init                          # LLM y embeddings, locales o alojados
cd tu-proyecto && novus-rag sync        # lo indexa: conocimiento y contexto
novus-rag mcp-config <cliente>          # conecta tu agente: claude, codex, opencode, cursor, pi…
```

`novus-rag init` es necesario: `sync` necesita un LLM para los resúmenes de ficheros y embeddings para la búsqueda semántica, y ambos pueden correr en local con Ollama. `sync` se detiene antes de indexar y dice cuál falta.

**Puedes empezar en menos de un minuto.** `sync` lee primero la estructura (rutas, llamadas, tablas, código) y avisa con `Listo`; tu agente ya puede usarlo. El resto sigue en segundo plano y las respuestas mejoran hasta el 100 %, donde la calidad es máxima. `novus-rag status` te dice por dónde va.

| Primer `sync` | Listo para usar | Completo |
|---|:---:|:---:|
| API de la tienda de ejemplo, 94 ficheros | 5 s | minuto y medio |
| [NestJS](https://github.com/nestjs/nest), 788 ficheros indexados | 49 s | 10 minutos |

<sub>Una ejecución de cada uno, con modelos de OpenCode. Es solo la primera vez: después solo se lee lo que cambió.</sub>

Después dile a tu agente cuándo usarlo. Conectarlo no basta: en nuestras pruebas el agente lo llamó por su cuenta en solo 2 de 24 ejecuciones.

| | Cómo | Cuándo conviene |
|---|---|---|
| **Siempre** (recomendado) | Añade una línea al `AGENTS.md` o `CLAUDE.md` de tu proyecto | Quieres que cada cambio se planifique con el proyecto entero a la vista, sin acordarte de pedirlo |
| **Solo a veces** | Nómbralo en la petición: «Planifícalo primero con Novus Rag y luego…» | Lo quieres para cambios complejos, y que los pequeños sigan siendo más rápidos y baratos |

La línea para `AGENTS.md`, que dio el mismo resultado que pedirlo cada vez [en nuestras pruebas](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md):

```text
Plan every change with Novus Rag before editing, and review the result with it before finishing.
```

Después del cambio, comprueba el resultado:

```bash
novus-rag review                        # revisa tus cambios sin commitear
```

Para ejecutarlo en cada commit, usa `novus-rag hooks install`. Instala hooks globales de git; `novus-rag hooks uninstall` los elimina.

`novus-rag review` no hace llamadas a ningún LLM y también funciona en un proyecto sin indexar, solo con comprobaciones locales. Ver [instalación y proveedores](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INSTALL.md).

En GitHub, la acción oficial `JSNavas/novus-rag@v11.9.253` revisa pull requests sin clave y publica un único comentario que actualiza. [GitHub Action](https://github.com/JSNavas/novus-rag/blob/main/action.yml)

## Úsalo con tu agente

Novus Rag también es un servidor MCP. Ejecuta el comando de tu agente y te muestra qué añadir y dónde:

| Agente | Comando |
|---|---|
| Claude Code | `novus-rag mcp-config claude` |
| Codex | `novus-rag mcp-config codex` |
| OpenCode | `novus-rag mcp-config opencode` |
| Cursor | `novus-rag mcp-config cursor` |
| Pi | `novus-rag mcp-config pi` |
| Gentle Shell | `novus-rag mcp-config pi`, pegado en `~/.gentle-shell/agent/mcp.json` |
| Gemini CLI | `novus-rag mcp-config gemini` |
| Antigravity | `novus-rag mcp-config antigravity` |
| Claude Desktop | `novus-rag mcp-config claude-desktop` |

Cualquier otro agente compatible con MCP funciona con los mismos datos. [Fichero de cada cliente](https://github.com/JSNavas/novus-rag/blob/main/docs-es/CLIENTS.md)

| Cuándo | Herramienta | Qué recibe el agente |
|---|---|---|
| Antes de editar | `analyze_implementation_task` | Ficheros relevantes, rutas, tablas, reglas de negocio y consumidores en otros repos indexados |
| Al explorar | `analyze_feature` | Un mapa de la funcionalidad, con código literal y `path:line` |
| Después de editar | `review_change` | La misma revisión que el CLI, con un aviso cuando otro repo indexado sigue usando una ruta o un campo que quitaste |

Tu agente decide cuándo llamarlas: [dile cuándo](#úsalo-en-tu-proyecto). [Todas las herramientas](https://github.com/JSNavas/novus-rag/blob/main/docs-es/MCP-TOOLS.md)

## Mira el impacto entre repositorios

Indexa tu frontend, gateway y backend, y Novus Rag los enlaza a través de sus llamadas HTTP:

```mermaid
flowchart LR
  A["Pantalla Vue"] --> B["Cliente API"] --> C["Ruta KrakenD"] --> D["Handler NestJS"] --> E["Tabla de base de datos"]
```

Antes de editar, esto muestra consumidores en otros repositorios indexados. `review`, `review --base` y `review_change` también avisan cuando un cambio elimina o renombra una ruta HTTP que llama otro repositorio indexado, indicando repositorio, fichero y función. Hacen lo mismo con un campo que eliminas o renombras y que sigue usando un repositorio que llama a esta API. Son avisos y no bloquean. Límites: solo se comprueban repositorios indexados, y solo rutas y llamadas que Novus Rag puede leer.

## Qué detecta

Después del cambio, Novus Rag lo revisa:

```text
$ novus-rag review

❌ orders.service.ts:58     `eliminarPedido` does not follow the pattern:
                            Spanish verb; the project names in English → `deleteOrder`
❌ orders.controller.ts:47  uses `any`; the project is strongly typed
⚠️ orders.service.ts:59     query in the service; in this project queries go in the repository
```

<sub>Salida de ejemplo, recortada.</sub>

Nadie escribió esas reglas. Novus Rag las midió en el código existente.

| | Ejemplos |
|---|---|
| **Tus convenciones** | Nombres de métodos, ficheros, tablas, columnas y rutas que rompen el patrón propio del proyecto |
| **Tu arquitectura** | Consultas fuera de la capa de repositorio, acceso a datos en controladores, loggers saltados |
| **Impacto olvidado** | Llamadores y tests existentes que el cambio dejó sin tocar, y ficheros TypeScript que rompió sin abrirlos |
| **Código arriesgado** | SQL construido con valores, webhooks sin verificar, precios tomados del cliente, claves filtradas |
| **Tus propias reglas** | Cualquier patrón que añadas a la configuración |

También ejecuta el compilador o linter de tu proyecto cuando está instalado. Solo se juzgan las líneas cambiadas, así que el código antiguo no inunda el informe.

Ejecuta `novus-rag review-checks` para ver todas las comprobaciones, o [desactiva checks y añade los tuyos](https://github.com/JSNavas/novus-rag/blob/main/docs-es/REVIEW.md).

## ¿Sirve de verdad?

Pedimos cambios que tocan una API y el cliente web que la llama: renombrar un campo, quitar otro, mover un endpoint. Primero en la tienda de ejemplo que crea `novus-rag demo` y después en seis repositorios públicos de autores distintos: tres API (NestJS, FastAPI y Laravel), cada una con un cliente web (Vue, React y Next.js). Nadie le dijo al agente que el cliente web también se veía afectado.

| Cambios completos, API **y** cliente web | ¿Alguien le habló al agente del cliente web? | Tienda de ejemplo | Proyectos públicos |
|---|:---:|:---:|:---:|
| Modelo pequeño **con Novus Rag** | No | **12 de 12** | **52 de 54** |
| El mismo modelo pequeño, sin Novus Rag | No | 0 de 12 | 0 de 54 |
| Un modelo mayor de la misma familia, sin Novus Rag | No | 0 de 12 | 0 de 54 |
| El mismo modelo pequeño, sin Novus Rag | Sí, una persona le escribió dónde está | 10 de 12 | 11 de 54 |

**Si no le dices al agente que otro proyecto depende de este, no se entera. Con Novus Rag, sí.** Sin él y sin que nadie les avisara, ni DeepSeek V4.1 Flash ni el mayor, DeepSeek V4 Pro, tocaron nunca el cliente web. Con los dos repositorios indexados, el modelo pequeño recibe el archivo y la función exactos de cada llamada.

[Todos los resultados están publicados](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md#lo-mismo-en-repositorios-públicos), con [el script para repetirlo](https://github.com/JSNavas/novus-rag/blob/main/evaluation/cross-repo/README.md).

Puedes decírselo tú al agente cuando ya conoces la conexión y te acuerdas de mencionarla. Novus Rag es para las que no conoces, olvidaste o nunca escribiste: las lee del código. En la tienda, incluso avisado, el agente se dejó la migración de la base de datos en 2 de 12 cambios; con Novus Rag, en ninguno.

Un cambio usó alrededor del doble de tokens del agente y tardó más (10 segundos más en la tienda, un minuto y medio en los proyectos públicos) que el mismo modelo sin Novus Rag, que nunca lo terminó. Para responder preguntas sobre el código fue al revés: 3,6 veces menos tokens en tres proyectos de código abierto. Un cambio pequeño dentro de un solo repositorio no lo necesita. Son mediciones pequeñas: [método, coste y límites](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md).

## ¿Es para ti?

**Buena opción** si los agentes escriben código en un proyecto con convenciones establecidas, varias capas o varios repositorios.

**Probablemente no** si el proyecto es diminuto o recién nacido: todavía no hay patrón que medir.

| | Comprueba reglas genéricas | Aprende las convenciones de tu proyecto | Mapea impacto entre repos |
|---|:---:|:---:|:---:|
| Linter | ✅ | Las escribes tú | — |
| `AGENTS.md` / `CLAUDE.md` | — | Las escribes tú | — |
| **Novus Rag** | ✅ | ✅ | ✅ |

Novus Rag complementa tu linter, compilador y tests. No los sustituye.

**¿Y otras herramientas que indexan código para agentes?** Responden preguntas sobre el código: [CodeGraph](https://github.com/colbymchenry/codegraph) y [codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) construyen un grafo de llamadas y muestran qué puede afectar un cambio, [Serena](https://github.com/oraios/serena) busca y edita por símbolos, y [Claude Context](https://github.com/zilliztech/claude-context) busca por significado. Novus Rag parte de la tarea: describes el cambio y el agente recibe qué editar en cada repositorio, las reglas de negocio que documentaste y las convenciones medidas en tu código. Después revisa el resultado contra ellas. Si solo necesitas encontrar código o seguir llamadas, un grafo es más ligero y no necesita un LLM.

<sub>Según el README de cada proyecto, diciembre de 2026. No los hemos medido contra Novus Rag.</sub>

## Stacks soportados

**Validado con tareas reales:** NestJS, Laravel, Symfony, Remix, Vue y KrakenD, en proyectos propios del autor. Son privados, por eso no hay enlace.

**Indexado, con menos validación:** Next.js, React, Angular, Nuxt, Svelte, Express, Fastify, Django, Go (Gin), Python y Rust.

No todas las comprobaciones aplican a todos los stacks. [Matriz completa de soporte](https://github.com/JSNavas/novus-rag/blob/main/docs-es/STACKS.md)

## Privacidad

El índice se queda en tu máquina. El texto solo se envía a los proveedores de LLM y embeddings que configures, y ambos pueden ejecutarse en local. [Política de privacidad](https://github.com/JSNavas/novus-rag/blob/main/PRIVACY.es.md) · [Detalles de seguridad](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md)

## Documentación

[Finalidad](https://github.com/JSNavas/novus-rag/blob/main/docs-es/PURPOSE.md) · [Instalación](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INSTALL.md) · [Revisión](https://github.com/JSNavas/novus-rag/blob/main/docs-es/REVIEW.md) · [Operación](https://github.com/JSNavas/novus-rag/blob/main/docs-es/OPERATIONS.md) · [Comandos](https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMMANDS.md) · [Herramientas MCP](https://github.com/JSNavas/novus-rag/blob/main/docs-es/MCP-TOOLS.md) · [Arquitectura](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ARCHITECTURE.md) · [Benchmarks y límites](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md)

## Contribuir

¿Encontraste un falso positivo o una infracción que se escapó? [Abre un issue](https://github.com/JSNavas/novus-rag/issues) con un ejemplo pequeño. Para añadir un stack, empieza por un [good first issue](https://github.com/JSNavas/novus-rag/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) y la [guía de contribución](https://github.com/JSNavas/novus-rag/blob/main/CONTRIBUTING.md).

Si Novus Rag detecta algo que tu agente se dejó, una ⭐ ayuda a que más gente lo encuentre.

## Créditos y licencia

Construido con [Graphify](https://github.com/Graphify-Labs/graphify). Publicado bajo la [licencia MIT](https://github.com/JSNavas/novus-rag/blob/main/LICENSE).

<!-- mcp-name: io.github.JSNavas/novus-rag -->
