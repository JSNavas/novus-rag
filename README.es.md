<div align="center">

<img src="https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/novus-rag-full.png" alt="Novus Rag" width="300">

**Mira qué afecta un cambio de código —rutas, llamadores, tablas y reglas— antes de que tu agente de IA edite.**

[![PyPI v11.9.251](https://img.shields.io/badge/pypi-v11.9.251-blue)](https://pypi.org/project/novus-rag/11.9.251/)
[![Python 3.12–3.15](https://img.shields.io/badge/python-3.12--3.15-blue)](https://pypi.org/project/novus-rag/)
[![CI publish — tests + release](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml/badge.svg)](https://github.com/JSNavas/novus-rag/actions/workflows/publish.yml)
[![Licencia: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio-purple)](https://github.com/JSNavas/novus-rag/blob/main/docs-es/MCP-TOOLS.md)
[![M8ven Verified](https://m8ven.ai/badge/mcp/jsnavas-novus-rag-wghvtf?variant=verified&v=c81f916bb0d52ce2077ae91c55080582)](https://m8ven.ai/mcp/jsnavas-novus-rag-wghvtf?s=readme)

</div>


Novus Rag es un servidor MCP y CLI que construye un mapa estructural local de tus repositorios para **OpenCode, Codex, Claude Code, Cursor, Antigravity, Pi, Gemini y Claude Desktop**. En lugar de quemar turnos haciendo `grep` a ciegas entre repositorios, tu agente recibe dependencias reales, cadenas de rutas entre servicios, escrituras en base de datos, reglas de negocio documentadas y convenciones medidas del proyecto —anclado con evidencia `path:line`.

Es una herramienta técnica neutral, no un orquestador obligatorio: tu cliente decide cuándo llamarla, y la skill `novus-rag` incluida se instala por defecto en clientes compatibles. Con la memoria opt-in de [Engram](https://github.com/Gentleman-Programming/engram) (desactivada por defecto) también recupera tareas aplazadas y decisiones arquitectónicas de sesiones anteriores. README en inglés: [README.md](https://github.com/JSNavas/novus-rag/blob/main/README.md). Salta al [Inicio rápido](#inicio-rápido).

```mermaid
flowchart LR
  FE["Frontend\n(Vue / React / Remix)"] -->|"Llamada HTTP"| GW["API Gateway\n(KrakenD)"]
  GW -->|"Ruta pública"| API["Servicio Backend\n(NestJS / Symfony / Laravel)"]
  API -->|"Escrituras y esquema"| DB["Tablas y Migraciones"]
  DOCS["Reglas de Negocio\n(docs/)"] --> MAP
  AST["AST + Convenciones\n(tree-sitter + LanceDB)"] --> MAP
  FE & GW & API & DB --> MAP["Novus Rag MCP\n(1 llamada · mapa path:line)"]
  MAP --> AGENT["Agente de Código IA"]
```

![Novus Rag: instalación limpia, índice aislado y una tarea MCP real de OpenCode](https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/demo-en-clean.gif)

*Grabación aislada previa al lanzamiento (`uv tool install novus-rag` → `init` → `doctor` → `sync --wait` → `status` → llamada real `analyze_implementation_task` en OpenCode); esperas recortadas. Consulta [docs-es/EVALUATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/EVALUATION.md) para el evaluador offline de citas.*

## En qué somos mejores

- **Impacto entre repositorios:** sigue un cambio desde una pantalla Vue/React, pasando por un gateway KrakenD, hasta el handler del backend, sus tablas y sus reglas de negocio.
- **Cadena completa de rutas:** llamada del frontend → ruta pública del gateway → ruta del backend → handler, con evidencia `path:line`.
- **Base de datos y reglas:** qué tablas lee o escribe un cambio, el esquema/migraciones y las reglas de negocio documentadas que lo condicionan.
- **Convenciones medidas del proyecto:** patrones de nombres, capas, logging, validación y DTOs extraídos de tu código real.
- **Memoria entre sesiones:** decisiones y tareas aplazadas recuperadas entre sesiones con la memoria opcional de Engram.
- **Modelos pequeños con mejor contexto:** entrega a modelos rápidos o baratos el mapa arquitectónico de entrada en vez de pagar por redescubrirlo con shell.
- **Preguntas normales, sin sintaxis especial:** pregunta en lenguaje natural; Novus resuelve la intención y devuelve el mapa con `path:line`, sin keywords ni `type_filter`.

No es un buscador genérico de código ni un trazador en ejecución: el mapa es estático y depende de un índice fresco. Para un repositorio pequeño y aislado puede bastar leer directamente; el valor se multiplica con varios repositorios, rutas, tablas y convenciones.

## Inicio rápido

**Requisitos:** [`uv`](https://docs.astral.sh/uv/), `git`, Python **3.12–3.15** y un cliente MCP (macOS y Linux). **OpenCode es el cliente y proveedor recomendado** (una cuenta cubre LLM y embeddings Gemini 3072d); sin clave interactiva, `init --defaults` configura el perfil local gratuito `nomic-local` (Ollama + `nomic-embed-text`).

**Instalar desde PyPI (sin clonar):**

```bash
uv tool install novus-rag
novus-rag init
novus-rag doctor
novus-rag mcp-config opencode     # recomendado
novus-rag mcp-config codex        # Codex
novus-rag mcp-config claude       # Claude Code
novus-rag mcp-config antigravity  # Antigravity
novus-rag mcp-config pi           # Pi (pi.dev)
# otros clientes: cursor, gemini, claude-desktop
cd /ruta/a/tu-proyecto && novus-rag sync
novus-rag list
novus-rag ask "¿qué afecta cambiar el endpoint de pedidos?"
```

> Si tu `python3` por defecto queda fuera de 3.12–3.15, fija uno con `uv tool install --python 3.15 novus-rag` (o `3.13`/`3.14`).

`novus-rag list` también muestra el tamaño de la base activa en GiB y su ruta. `novus-rag mcp-config` instala la skill `novus-rag` incluida por defecto en clientes compatibles (`codex`, `claude`, `opencode`); `--no-skill` la omite. Para usar una sola cuenta para LLM y embeddings, fija `novus-rag config set accounts.mode pinned` y `accounts.account N`; en modo `auto`, ambos rotan a la siguiente cuenta ante el primer error de cuota.

**O desde el código fuente (desarrollo):**

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
novus-rag mcp-config opencode     # recomendado
novus-rag mcp-config codex        # Codex
novus-rag mcp-config claude       # Claude Code
novus-rag mcp-config antigravity  # Antigravity
novus-rag mcp-config pi           # Pi (pi.dev)
cd /ruta/a/tu-proyecto && novus-rag sync
```

`sync` es progresivo: el índice estructural (AST, esquema, rutas, reglas) queda consultable en torno a un minuto (`READY`), mientras resúmenes, comunidades del grafo y convenciones continúan en segundo plano (`COMPLETE`). Consulta el avance en cualquier momento con `novus-rag status`.

## Pruébalo sin tocar tu instalación

Ejecuta la demo aislada integrada (genera `bench-api` + `bench-web`, los indexa en un directorio temporal usando tus proveedores configurados y lanza una tarea real):

```bash
novus-rag demo
```

O haz una instalación limpia manual en un directorio temporal sin escribir nada en `~/.novus-rag` ni en tu índice actual (ver [docs-es/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INSTALL.md#demo-como-usuario-nuevo)):

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db"
mkdir -p "$NOVUS_HOME"
cd /ruta/a/tu-proyecto
"$root/venv/bin/novus-rag" init
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "¿dónde está la lógica de facturación?"
```

## Salida real (ejecución MCP capturada)

Respuesta real registrada en [docs/evidence/shipment-compare/answer-with-rag.txt](https://github.com/JSNavas/novus-rag/blob/main/docs/evidence/shipment-compare/answer-with-rag.txt) para *"Expose the shipment status and tracking number in the order detail, through the gateway"* entre `bench-web`, `bench-gateway` y `bench-api` (ver también [docs/examples/demo-impact-answer.md](https://github.com/JSNavas/novus-rag/blob/main/docs/examples/demo-impact-answer.md)):

```text
Main symbol:
OrdersController.getOrderShipment in bench-api/src/modules/orders/orders.controller.ts — handler for GET /orders/{id}/shipment, reusing ShipmentsService.getOrderShipment.

Gateway route:
GET /orders/{id}/shipment in bench-gateway/krakend.json:6, already configured but with no backend behind it.

Frontend call:
getOrder() in bench-web/src/api/orders.ts:16, consumed by src/views/orders/OrderDetail.vue.

Files to change:
- bench-api/src/modules/orders/orders.controller.ts (add handler)
- bench-api/src/modules/orders/orders.module.ts (import shipment module if service injected)
- bench-api/src/modules/shipments/shipments.service.ts
- bench-api/src/modules/shipments/shipments.repository.ts
- bench-gateway/krakend.json
- bench-web/src/api/orders.ts
- bench-web/src/views/orders/OrderDetail.vue

Gap:
bench-api declares no route for GET /orders/{id}/shipment, so the gateway call has no backend equivalent; Shipment.status and trackingNumber exist in the shipments table but are not surfaced through any order-detail contract.
```

Para una edición, `review_change(paths, project=None, root=None, probe=None)` puede usarse de forma independiente: ejecuta el compilador/linter del proyecto y revisa nombres, seguridad, llamadores y tests sin tocar sobre una raíz validada, sin registro externo; con `probe` o una sonda guardada `__voluntary__` también la ejecuta, añade `## Sonda de la tarea` (`✅ SONDA OK` / `❌ SONDA FALLIDA`) e informa cuántos fallos consecutivos hubo sin tope ni bloqueo de reintentos (el cliente decide si reintenta); informa `REVIEW_INCOMPLETE` cuando se omitieron, saltaron o fallaron comprobaciones, un `VERIFY_OK` local es por fichero y nunca aprobación global, y no guarda planes ni registros externos ni escribe memoria. `verify_task(probe=None, checks=None, project=None, root=None)` es una sonda ejecutable voluntaria sin plan ni acceso a memoria; devuelve PASS/FAIL/SKIP o un error exacto, `SKIP` no es `PASS` y un fallo nunca bloquea reintentos. Las herramientas de análisis pueden devolver un `context_id` para `get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)`.

<!-- mcp-name: io.github.JSNavas/novus-rag -->

## Benchmark

Mediciones sobre las tareas demo del repositorio (3 ejecuciones por lado en la tarea de envío con `opencode-go/deepseek-v4.1-flash`, más ejecuciones con modelos pequeños):

![Benchmark de Novus Rag: resultados medidos con la cadena de modelos actual](https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/benchmark.svg)

| Métrica (tarea de envío, mediana de 3 ejecuciones) | Con Novus Rag | Sin RAG |
|---|---:|---:|
| Tiempo total | **10 s** (8–14) | **22 s** (21–30) |
| Llamadas a herramientas | **1** (MCP) | **11** (shell, rango 8–23) |
| Tokens de salida | **382** | **1.257** |
| Contexto total | **29k** | **57k** |
| Tokens de entrada frescos | 18.461 | **13.509** |
| Calidad (5 comprobaciones) | **5 / 5** (3/3 runs) | **5 / 5** (3/3 runs) |

| Benchmark de comportamiento / ejecución | Resultado |
|---|---|
| Modelos que se detuvieron ante una tarea aplazada en memoria | **7 / 7** |
| Feature de registro de actividad (11 ficheros, compilada, revisada y fusionada con modelo pequeño) | **0 $** en esa ejecución |
| Modelos pequeños que alcanzaron la calidad de un modelo grande en las mismas tareas | **7 / 7** |

### Benchmark público reproducible

Un A/B independiente sobre tres repositorios públicos fijados —`nestjs/nest` (MIT, `b60a70f`), `pallets/flask` (BSD-3-Clause, `49943b5`) y `fastify/fastify` (MIT, `45a7975`)— hace preguntas normales sin rutas de archivo; el otro brazo usa `rg` y abre hasta cinco ficheros completos.

| Métrica (11 preguntas simples) | Con Novus Rag | Sin RAG |
|---|---:|---:|
| Marcadores acertados | **44 / 44** | 39 / 44 |
| Tokens de entrada | **48.035** | 256.775 |
| Tokens de entrada + salida | **82.183** | 293.712 |

Los tokens los informa el proveedor en corridas de replicación con el mismo protocolo; los commits fijados, los comandos exactos y los límites están en [evaluation/novus-ab/RESULTS.md](https://github.com/JSNavas/novus-rag/blob/main/evaluation/novus-ab/RESULTS.md). La ganancia es conocimiento entregado en una respuesta en vez de lecturas repetidas; los tokens de salida fueron similares y no se promete aceleración universal.

<details>
<summary><b>Metodología, límites y evidencia completa</b></summary>

- Los prompts completos, conteos de tokens por `step_finish` y respuestas crudas son públicos en [docs-es/COMPARATIVE.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMPARATIVE.md) y [docs/evidence/shipment-compare/](https://github.com/JSNavas/novus-rag/tree/main/docs/evidence/shipment-compare).
- La mediana de 10 s usa un índice preconstruido y caché de guía caliente (una guía en frío tardó 28 s; la indexación inicial tarda minutos).
- Las respuestas MCP tienen tope (38 KB en esta comparativa) e indican qué se recortó; los tokens de entrada frescos pueden ser mayores en una llamada caliente porque la guía consolidada ya entrega todo el contexto.
- Los benchmarks históricos de tareas aplazadas y ejecutores usan un arnés privado (`bench/`) y rutas gratuitas antiguas (`/zen/v1`); ver [docs-es/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md).

</details>

## Trabajo entre proyectos

El índice sigue llamadas HTTP y tablas compartidas entre repositorios —desde pantallas frontend, pasando por un API gateway, hasta el handler backend y su esquema—, señalando qué proyecto es dueño de cada operación y cuál la consume. La memoria opcional de Engram añade las decisiones detrás de esa frontera.

## Qué viene de dónde

| Fuente | Qué aporta | ¿Necesita LLM? |
|---|---|---|
| Índice estructural (AST + grafo) | dependencias, rutas, tablas, llamadores, cuerpos literales, patrones de nombres | No |
| Pasada LLM | resúmenes de ficheros, convenciones, secciones de reglas de negocio | Sí |
| [Engram](https://github.com/Gentleman-Programming/engram) (opcional) | tareas y su estado, decisiones, convenciones del usuario, relaciones entre proyectos | No |

Los hechos literales siempre llevan `path:line`, lo inferido por un modelo va marcado como tal y las reglas de usuario en Engram ganan sobre los patrones medidos. Solo sale de tu máquina lo enviado a los endpoints configurados de LLM/embeddings (y ambos pueden ejecutarse en local). Ver [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Frescura y confianza

El índice describe una rama commiteada, no cambios sin commitear, y cada cabecera indica qué rama y commit usó:

| Situación | Qué dice la respuesta | Qué hacer |
|---|---|---|
| Índice en la punta de la rama | RAG fresco | confiar |
| Ficheros sin commitear en la rama indexada | RAG fresco + lista de ficheros | releer solo esos ficheros antes de editar |
| Otra rama | otra rama, verificada contra el índice | usarla como referencia |
| La punta se movió sin reindexar | respuesta desde el commit indexado, con aviso y ambos commits (`[mcp] stale_policy`) | `novus-rag update` o `sync` (nunca reindexes desde una tarea; avisa a la persona usuaria) |

Un `git push` confirmado dispara una actualización automática en segundo plano mediante el hook instalado; registra el avance en `.novus-reindex.log` y se pausa con un mensaje claro si el disco no puede sostener una reescritura. Tras cada escritura el indexador poda las versiones antiguas de LanceDB, así que las actualizaciones repetidas no acumulan fragmentos.

## Cuándo usarlo

Úsalo en bases de código con dependencias reales entre módulos o servicios, reglas documentadas o convenciones que los agentes rompen con frecuencia —sobre todo en tareas repetidas donde el índice y la memoria ya están listos. Para repositorios pequeños y uniformes o ediciones puntuales, leer directamente es más rápido.

## Stacks y límites

Validado con tareas reales: NestJS, Symfony, Laravel (+ DDD), Remix, Vue y KrakenD. También indexados, pero aún sin validar con la misma batería: Next.js, React Router 7, React, Angular, Nuxt, Svelte, Express, Fastify, Python y Rust.

Matriz completa de soporte: [docs-es/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/STACKS.md). Novus Rag es un analizador estático (AST + grafo + docs), no un compilador ni un trazador en ejecución.

## Actualizar

```bash
uv tool upgrade novus-rag
novus-rag doctor
novus-rag restart   # reinicia los servidores MCP en tus clientes
```

Desde un checkout del repositorio, ejecuta `git pull && ./install.sh`. Usa `novus-rag update` para actualizaciones normales de código, o `novus-rag sync` si cambió el modelo de embeddings o formato del índice. Ni las consultas ni la indexación imponen plazos artificiales al modelo por defecto; ver [docs-es/OPERATIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/OPERATIONS.md) y [docs-es/TIMEOUTS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/TIMEOUTS.md).

## Avanzado

<details>
<summary><b>MCP neutral y la skill novus-rag</b></summary>

El MCP es una herramienta técnica neutral: devuelve evidencia del índice como `ruta:línea` con estado de frescura y caché, un `context_id`, filtros `sections`/`symbols`, `max_tokens`, motivos estables de `CACHE_MISS` y GAP con la consulta pendiente exacta. El recurso preferente es la skill `novus-rag` versionada, desde una fuente única en inglés para la skill, el brief `client-brief.md`, las instrucciones, las descripciones MCP y `novus_rag_contract` por sección cuando falte o esté desfasada; las guías humanas siguen en ES/EN y los mensajes a la persona usuaria en su idioma, y la fuente operativa única evita cargar traducciones duplicadas: configurar clientes compatibles (`codex`, `claude`, `opencode`) la instala por defecto sin sobrescribir personalizaciones ni modificar tus flujos, `novus-rag skill install --to <destino>` exporta la copia exacta a una carpeta de destino nueva, una skill previa con contenido distinto nunca se sobrescribe, los clientes sin skills usan `novus_rag_contract()` como respaldo (sin argumentos devuelve el overview y `section='all'` el manual completo) y las versiones desfasadas se detectan como obsoletas. La instalación nunca se ejecuta en un postinstall ni al arrancar el MCP y nunca edita `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones personalizadas de clientes ni tu skill personal.

Los límites operativos 15/5/2 y la delegación pertenecen al cliente o a T3, nunca al MCP ni a la skill NOVUS. Las secciones antiguas `[workflow]` y `[executors]` siguen cargando pero se ignoran sin reactivar nada ni reescribirse automáticamente, con un aviso visible; la plantilla nueva no las escribe y se conservan `[llm]`/`[embeddings]` y los modos de consulta.

</details>

<details>
<summary><b>Detalles de la memoria (Engram)</b></summary>

Engram guarda tareas y su estado, aplazamientos, decisiones, convenciones del usuario y relaciones entre proyectos. La memoria del proyecto es opt-in: `[memory] enabled = false` por defecto y, mientras está desactivada, hay acceso cero a Engram (sin lectura, escritura, subproceso, binario ni SQLite). Actívala explícitamente con `[memory] enabled = true` (`novus-rag init` pregunta, desactivada por defecto en una instalación nueva); los datos antiguos quedan intactos, el reindexado es independiente, los hooks de memoria no hacen nada mientras está desactivada y el estado se ve en `novus-rag status` y `novus-rag doctor`. Cuando está activada y decides usarla, Novus Rag puede leerla y escribirla con `remember`, `forget` y `project_memory` (opcional `brew install gentleman-programming/tap/engram`). Ver [docs-es/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ENGRAM.md).

</details>

## Documentación

| Doc | Qué encontrarás |
|---|---|
| [docs-es/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INSTALL.md) | Requisitos, proveedores, registro del MCP, verificación, problemas comunes |
| [docs-es/OPERATIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/OPERATIONS.md) | Flujo diario, frescura y hooks de git, configuración por capas, exclusiones |
| [docs-es/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/STACKS.md) | Stacks y lenguajes soportados |
| [docs-es/COMMANDS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMMANDS.md) | Referencia de comandos |
| [docs-es/ARCHITECTURE.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ARCHITECTURE.md) | Componentes, tipos de chunk, los seis pilares, pipeline, detección de stack |
| [docs-es/MCP-TOOLS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/MCP-TOOLS.md) | Las doce tools, modos y catálogo de intents |
| [docs-es/ORCHESTRATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ORCHESTRATION.md) | El workflow retirado del planificador y notas de compatibilidad |
| [docs-es/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md) | Modelos pequeños como ejecutores, con y sin el RAG |
| [docs-es/AGENT-CONTRACT.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/AGENT-CONTRACT.md) | El contrato que sigue cada agente, marcas de garantía |
| [docs-es/INTERNALS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INTERNALS.md) | Protección contra cuelgues, cachés versionadas |
| [docs-es/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ENGRAM.md) | Memoria opt-in entre sesiones (Engram) |
| [docs-es/DECISIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/DECISIONS.md) | Los porqués no obvios, con mediciones |
| [docs-es/COMPARATIVE.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMPARATIVE.md) | Criterios de adopción, comparación honesta con `rg`, contabilidad de tokens |
| [docs-es/EVALUATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/EVALUATION.md) | Evaluador offline y reglas de verdad fundamental |

## Compatibilidad

- Python 3.12–3.15 · macOS y Linux
- Cualquier cliente compatible con MCP por stdio. `novus-rag mcp-config` cubre `claude`, `codex`, `opencode`, `antigravity`, `pi`, `cursor`, `gemini` y `claude-desktop`.

## Contribuir

Se agradecen bug reports con una tarea reproducible y PRs para nuestros [issues abiertos `good first issue`](https://github.com/JSNavas/novus-rag/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22). Ver [CONTRIBUTING.md](https://github.com/JSNavas/novus-rag/blob/main/CONTRIBUTING.md) y [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Créditos

Novus Rag se apoya en [Graphify](https://github.com/Graphify-Labs/graphify) (Apache-2.0, grafo de dependencias AST local y comunidades Louvain) y opcionalmente en [Engram](https://github.com/Gentleman-Programming/engram) (memoria entre sesiones). Ninguno es obligatorio.

## Licencia

[MIT](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)
