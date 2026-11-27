# 🧠 NOVUS RAG — El Cerebro Unificado de Novus Core Tech

Stack de inteligencia para agentes de IA. Indexa un proyecto en una base
vectorial local + grafo de dependencias + reglas de negocio del documento de
producto, y lo expone a Claude Code (u otros clientes MCP) como contexto
estructural instantáneo.

No es un buscador de código. Es un **arquitecto senior virtual** que ya se
sabe cada rincón del proyecto: dependencias reales (no semánticas),
comunidades del grafo, tablas que escribe cada método, deuda técnica, y
reglas de negocio del PRD. Con eso, un agente que llega frío al repo deja de
inferir y empieza a ejecutar.

> **Validado con tareas reales**: NestJS · Symfony · Laravel · Remix · Vue · KrakenD.
> **Indexa además**: Next.js · React Router 7 · React · Angular · Django · Node genérico.

---

## ✨ Qué lo hace distinto

- **No es un buscador de código: es el mapa estructural.** Dependencias reales
  (no semánticas), comunidades del grafo, tablas que escribe cada método,
  contratos y deuda técnica — con `path:line` verificable.
- **Una llamada, siete secciones.** `analyze_feature("<feature>")` devuelve
  business + conventions + architecture + deps + snippets + tables + urls en
  paralelo, antes de tocar código.
- **Datos duros literales.** Esquema DDL, rutas HTTP y cuerpos de métodos se
  emiten desde el índice — el LLM no los redacta (y lo que redacta va marcado).
- **Multi-proyecto real.** Un mapa por proyecto con atribución, cross-calls HTTP
  entre servicios y frescura por rama commiteada.
- **Tres rutas de costo, un solo stack.** OpenRouter (pago), proxy de suscripción
  compatible con Anthropic o **$0** con OpenCode Go directo (tus keys, fallback entre cuentas) + embeddings locales (Ollama).
- **Cualquier cliente MCP.** Claude Code, OpenCode, Codex, Antigravity, Cline,
  Cursor — el contrato viaja dentro del servidor, no en archivos del proyecto.
- **De la tarea del tablero al código.** `analyze_implementation_task("<tarea>", projects)`
  recibe el texto del ticket tal cual (en español, sin nombres de método) y devuelve, leído
  del índice: dónde vive cada concepto, qué proyecto tocar (por evidencia, por lo que el propio
  proyecto declara de sí mismo —`package.json`, Swagger— y por el sitio que nombra la tarea), el
  mapa de qué más se puede romper (llamadores, rutas, front → gateway → microservicio, tablas y
  quién las escribe y las **lee**, cadenas de eventos y su orden, observers, policies), el esquema
  actual, si es código, configuración o solo infra, lo que pide la tarea frente a lo que hace hoy
  el código, los cuerpos a modificar y las reglas del proyecto medidas por mayoría (propias de
  cada framework: NestJS, Symfony, Laravel).
- **Preguntas de comparación.** "¿Cómo se hacía antes en X frente a cómo se hace ahora en Y?"
  devuelve cada proyecto por separado, con código literal y lo que no existe en cada lado.
- **Dinámico para cualquier usuario.** Nada de un proyecto concreto vive en el código: la jerga de
  cada proyecto ("power ups" → `consumable`) se aprende de su propio índice al consultar.
- **Revisión antes de subir.** `review_change(paths)` compara lo editado con las reglas del
  proyecto (tipado sin `any`, nombres en inglés, capas, DTOs validados) y lista quién más llama
  al código cambiado y qué tests no se tocaron.
- **Compiler-in-the-loop.** `verify_file(path)` corre el verificador real:
  la única forma de declarar éxito es `[VERIFY_OK]`.
- **Memoria entre sesiones.** Engram guarda decisiones, bugs y convenciones.

---

## 🔌 Rutas del RAG — un stack, tres opciones

El RAG es el mismo en cualquier ruta: `novus-rag sync`, el indexer y el MCP no
cambian. Lo que cambia es un bloque de env; cada ruta aísla SOLA sus datos
(DB, hashes y caches se namespacen por modelo de embeddings).

| Ruta | Qué usa | Costo | Datos |
|---|---|---|---|
| **A** — OpenRouter | chat por defecto + `openai/text-embedding-3-small` | paga por token | `~/.novus_rag_db` |
| **B** — proxy con suscripción (compatible con la API de Anthropic) | `NOVUS_LLM_BASE_URL` → tu proxy; embeddings como A | suscripción | igual que A |
| **C** — OpenCode free | OpenCode Go **directo** con tus keys (`OPENCODE_API_KEY_1.._N` en `~/.novus/.env`) → `beam-free`, respaldo `deepseek-v4.1-flash`, + `nomic-embed-text` local (Ollama) | **$0** (tu plan OpenCode Go) | `~/.novus_rag_db_nomic-embed-text` |

Reglas de la ruta C: `NOVUS_LLM_PROVIDER=opencode` y las keys en
`~/.novus/.env`; el fallback es modelo × key (beam-free K1 → K2 → … →
deepseek K1 → K2 …) y si se agotan todas las cuentas el error lo dice cuenta por
cuenta. `[mcp] query_timeout = 150` (beam-free es ~2x más lento). Todo esto va en
`~/.novus/config.toml` y las claves en `~/.novus/.env`: el MCP los lee solo, también si el cliente
se abre desde el Dock sin pasar por el shell. Detalle en
[docs/OPERATIONS.md](docs/OPERATIONS.md).

---

## 🚀 Quickstart

```bash
git clone git@github.com:JSNavas/novus-rag.git ~/NOVUS-STACK
cd ~/NOVUS-STACK && ./install.sh     # venv, dependencias, CLI `novus-rag`, ~/.novus/config.toml

novus-rag mcp-config claude          # registra el MCP en tu agente (o codex / opencode)
cd /tu-proyecto && novus-rag sync    # indexa el proyecto (rama actual)
```

Elige proveedor de LLM y embeddings en `~/.novus/config.toml` (claves en el entorno o en
`~/.novus/.env`). Detalle: **[docs/INSTALL.md](docs/INSTALL.md)**; configuración y flujo
diario: **[docs/OPERATIONS.md](docs/OPERATIONS.md)**.

---

## 📚 Documentación

| Doc | Qué encontrarás |
|---|---|
| **[docs/INSTALL.md](docs/INSTALL.md)** | Requisitos, setup, LLM provider, Engram, verificación, troubleshooting |
| **[docs/OPERATIONS.md](docs/OPERATIONS.md)** | Flujo diario, frescura/hook post-merge, configuración por capas y exclusiones |
| **[docs/COMMANDS.md](docs/COMMANDS.md)** | Referencia de comandos |
| **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** | Componentes, tipos de chunk, 6 pillars, pipeline, detector de stack |
| **[docs/MCP-TOOLS.md](docs/MCP-TOOLS.md)** | Las 7 tools, modos, catálogo de intents, tests |
| **[docs/AGENT-CONTRACT.md](docs/AGENT-CONTRACT.md)** | Contrato del agente, marcas de garantía, guía de uso |
| **[docs/INTERNALS.md](docs/INTERNALS.md)** | Anti-cuelgue, caches versionados, banner |
| **[docs/ENGRAM.md](docs/ENGRAM.md)** | Memoria persistente entre sesiones |
| **[docs/DECISIONS.md](docs/DECISIONS.md)** | Los WHY no obvios, con mediciones |
| **[test/](test/)** | Suites de contrato (pytest) + evaluación con tareas reales (`eval_*.py`) |

---

## 🔧 Compatibilidad

- **Python** 3.11+ · **Node** 18+ · **macOS** (Apple Silicon validado) / **Linux**
- **Stacks validados con tareas reales**: NestJS · Symfony · Laravel (+ DDD) · Remix · Vue · KrakenD
- **Stacks que indexa sin validar aún con tareas reales**: Next.js · React Router 7 · React
  (Vite/CRA) · Angular · Django · Node genérico
- **Embeddings**: cloud 1536d (ruta A/B) o `nomic-embed-text` 768d local (ruta C)
- **Clientes MCP**: Claude Code · OpenCode · Codex · Antigravity · Cline · Cursor

---

## 💡 Por qué existe este RAG

La mayoría de los agentes llegan ciegos a un proyecto. Tienen que leer todo
desde cero, inferir estructuras, adivinar dependencias.

Este RAG existe para cambiar eso.

No es un buscador de código. Es el arquitecto senior que ya se sabe cada
rincón del proyecto — cada dependencia real, cada comunidad del grafo, cada
tabla que escribe cada método, cada archivo que viola la Regla 500.

La diferencia entre un agente con este RAG y uno sin él:

- **Sin RAG**: llega al proyecto, lee archivos uno por uno, infiere conexiones,
  propone código con inyecciones incorrectas, toca archivos estables con la
  misma confianza que archivos que han fallado en producción.
- **Con RAG**: llega con contexto estructural instantáneo en ~131ms. Sabe qué
  existe, cómo se conecta realmente (no semánticamente — estructuralmente),
  dónde está la deuda, qué escribe en qué tabla, qué comunidad del grafo toca
  cada cambio. Y con `indexed_at`, sabe cuándo confiar ciegamente y cuándo
  verificar contra el código local.

El RAG no da código. Da contexto. Y con contexto, el código es trivial.

Eso es lo que hace la diferencia entre una herramienta y un cerebro.

