<h1 align="center">🧠 NOVUS RAG</h1>

<p align="center"><b>Tus agentes alucinan esquemas y mienten sobre la compilación. NOVUS RAG los frena.</b></p>

NOVUS RAG es un servidor MCP que indexa tus proyectos y le entrega al agente un mapa estructural —
dependencias reales (no "parecidas"), comunidades del grafo, las tablas que lee y escribe cada
método, las rutas desde el front por el gateway hasta el microservicio, eventos y observers, y las
reglas de negocio documentadas en tu proyecto — antes de tocar un solo fichero. Cada dato trae un
`path:line` verificable.

**El cerebro** conoce tu código y los patrones propios de cada proyecto. **La memoria** guarda lo
que decidiste: tareas y su estado, aplazamientos, tus convenciones, cómo se relacionan tus
proyectos — en cada chat nuevo. Tus agentes (Claude Code, Codex, Cursor…) escriben; NOVUS RAG les
dice dónde, cómo y si deben hacerlo.

No es un buscador de código. Es un mapa estructural leído del índice, no redactado por un LLM.

**Modelos pequeños, resultados de modelo grande, a bajo coste.** NOVUS RAG le da a los modelos
pequeños todo lo necesario para planificar y programar como uno grande: el mapa estructural, la
memoria del proyecto, sus propias convenciones y un paso de revisión. El stack por defecto —OpenCode
`hy4-flash` y embeddings locales con Ollama (`nomic-embed-text`)— mantiene la factura baja; el LLM se
factura por token/cuota. Una configuración a `$0` es posible con modelos propios gratuitos o de capa
gratuita, o con un endpoint local, pero los modelos free históricos de OpenCode Go (`beam-free`,
`hy4-flash-free`) ya no se sirven. OpenRouter y cualquier endpoint compatible con Anthropic siguen
siendo opciones.

> English: [README.md](README.md)

<p align="center">
  <img src="docs/img/demo.gif" alt="De una tarea a los sitios exactos que hay que cambiar, en una llamada" width="900">
</p>

## Los números (mediciones reales, no marketing)

Arriba del pliegue, porque son la única afirmación que importa:

| Lo que midió la ejecución | Resultado |
|---|---|
| Modelos que **se detuvieron** ante una tarea aplazada por la memoria del proyecto (7 de 7) | **7 / 7** |
| Feature de registro de actividad: 11 ficheros, compilado, revisado y fusionado, con un modelo pequeño | **$0** |
| Modelos pequeños que alcanzaron la calidad de un modelo grande en las mismas tareas | **los 7** |

Fuente y método: [docs-es/BENCHMARK.md](docs-es/BENCHMARK.md). Reproducible con `bench/make_demo.py`,
`bench/tasks.json` y `bench/measure.py`.

<p align="center">
  <img src="docs/img/before-after.gif" alt="Sin el RAG el agente implementa una tarea pospuesta; con NOVUS RAG frena antes de escribir una línea" width="900">
</p>

*El antes y el después, misma tarea, mismo modelo pequeño: sin el RAG implementa una tarea que la
memoria del proyecto tenía pospuesta; con el RAG frena antes de escribir una línea. Transcripciones
reales y cómo reproducirlas: [docs-es/COMPARATIVE.md](docs-es/COMPARATIVE.md).*

```
┌──────────────┐     ┌─────────────────┐     ┌──────────────────┐     ┌──────────────┐
│ Tus proyectos│ ──► │ novus-rag sync  │ ──► │  Índice local    │ ──► │ Tu agente    │
│ (stacks      │     │ AST + grafo +   │     │  (LanceDB)       │     │ por MCP      │
│  soportados) │     │ convenciones    │     │  por rama        │     │ (cualquiera) │
└──────────────┘     └─────────────────┘     └──────────────────┘     └──────────────┘
```

## Inicio rápido

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh          # venv, dependencias, la CLI `novus-rag` y un asistente
novus-rag doctor                      # verifica el entorno e imprime el arreglo exacto de lo que falte
novus-rag demo                        # opcional: un análisis real sobre un proyecto demo en /tmp, sin claves

novus-rag mcp-config claude           # registra el MCP en tu agente (o codex, opencode, cursor…)
cd ~/code/tu-proyecto && novus-rag sync
```

`sync` es progresivo: en torno a un minuto el índice estructural (AST, esquema,
reglas de negocio) ya es consultable y puedes empezar a trabajar; las fases del
LLM (resúmenes, grafo, convenciones) terminan en segundo plano solas, y una
indexación interrumpida SE REANUDA donde se quedó — nunca empieza de cero.

```bash
novus-rag status tu-proyecto          # nivel de indexación por pilar + si el segundo plano sigue vivo
```

O, con `uv` (PyPI, sin clonar):

```bash
uv tool install novus-rag
novus-rag mcp-config claude
```

El asistente (`novus-rag init`, se puede repetir cuando quieras) pregunta idioma, proveedor de
LLM, claves y embeddings. Las claves se guardan en `~/.novus-rag/.env` (permisos 600), nunca en el repo.
Para ver todo en español: `novus-rag config set output.language es`.

### La configuración local por defecto

| Pieza | Qué | Coste |
|---|---|---|
| LLM | OpenCode con `hy4-flash` y respaldos `deepseek-v4.1-flash` → `glm-5.3-flash` → `gpt-6-luna`; varias cuentas rotan solas | coste bajo (`beam-free` fue deprecado) |
| Embeddings | `nomic-embed-text` en [Ollama](https://ollama.com), 768 dimensiones, local | $0 |
| Índice | LanceDB en tu disco | $0 |

```bash
ollama pull nomic-embed-text
novus-rag init     # OpenCode y embeddings locales son las opciones por defecto
```

¿Prefieres un proveedor de pago? Elige OpenRouter o apunta `[llm] base_url` a cualquier endpoint
compatible con Anthropic. Cada modelo de embeddings tiene su propio índice: cambiar nunca mezcla
vectores.

## Lo que le da a tu agente

- **De la tarea al código.** `analyze_implementation_task("<texto del ticket>", projects)` recibe la
  tarea tal cual (en español o en inglés, sin nombres de métodos) y devuelve dónde vive cada
  concepto, qué proyecto tocar, el mapa de propagación (quién llama, rutas, front → gateway →
  servicio, tablas y quién las escribe y las **lee**, cadenas de eventos, observers, policies), el
  esquema actual, los cuerpos literales a cambiar y las reglas del propio proyecto.
- **Una llamada, todos los ángulos.** `analyze_feature("<feature>")` devuelve reglas de negocio,
  convenciones, arquitectura, dependencias y snippets en paralelo.
- **Datos literales.** Esquema, rutas HTTP y cuerpos de métodos salen del índice. Lo que redacta un
  LLM va marcado como tal.
- **Multiproyecto de verdad.** Llamadas HTTP entre servicios, tablas compartidas y frescura por
  rama. Las preguntas de comparación ("¿cómo se hacía en X frente a Y?") responden cada proyecto
  por separado.
- **Tus reglas de negocio.** Los documentos Markdown de `docs/` que describen reglas, requisitos o
  políticas se indexan por secciones y se muestran junto al código que las implementa.
- **Aprende tu vocabulario.** Nada de un proyecto concreto vive en el código: la jerga de cada
  proyecto se aprende de su propio índice.
- **Los patrones de tu proyecto, exigidos.** Si tus métodos son `editarUsuario`/`crearUsuario`, un
  `usuarioEliminar` o un `borrarUsuario` nuevo sale marcado con el nombre a usar
  (`eliminarUsuario`); si son `editUser`, también `eliminarUsuario`. Igual con tablas, columnas,
  claves foráneas, fechas, booleanas, nombres de fichero, sufijos por carpeta y rutas, todo medido
  sobre el propio proyecto.
- **Sabe por qué el código es así.** Los commits de los ficheros que toca una tarea y que explican
  algo (incluidas las descripciones de PR mergeadas con squash) llegan con la guía de implementación.
- **Una sola revisión tras editar.** `review_change(paths)` corre el compilador o linter real,
  comprueba el patrón de nombres y las reglas por mayoría, avisa de claves, inyección SQL, ids ajenos
  en la URL, precios del cliente, webhooks sin firma, subidas, carreras y restos de depuración, y lista quién más llama al código cambiado y qué tests no se
  tocaron.
- **Cualquier cliente MCP.** Claude Code, Codex, OpenCode, Cursor, Cline, Antigravity. El contrato
  del agente viaja dentro del servidor, no en ficheros que haya que copiar.

**Validado con tareas reales:** NestJS · Symfony · Laravel (+ DDD) · Remix · Vue · KrakenD.
**Indexa además:** Next.js · React Router 7 · React · Angular · Nuxt · Svelte · Express · Python · Rust.
Lista completa y qué significa cada nivel: [docs-es/STACKS.md](docs-es/STACKS.md).

## Avanzado

<details>
<summary><b>Memoria entre chats (Engram)</b> — opcional, recomendado</summary>

Con [Engram](docs-es/ENGRAM.md), lo que decides (tareas y su estado, aplazamientos, tus propias
convenciones, qué proyecto es el front de qué back) se guarda y vuelve en cada chat nuevo. Pide
ejecutar una fase que aplazaste y el RAG se detiene a preguntar. NOVUS RAG lee y escribe la memoria
con sus propias herramientas MCP (`remember`, `forget`, `project_memory`); la CLI/MCP de Engram es
opcional para inspeccionarla directamente.

- Memoria entre chats: tareas, decisiones, convenciones, relaciones entre proyectos.
- Pide ejecutar una fase aplazada y el RAG se detiene a preguntar antes de escribir una línea.
- La memoria es la visión del proyecto del RAG; Engram es la memoria, NOVUS RAG el cerebro.

Ver [docs-es/ENGRAM.md](docs-es/ENGRAM.md) y [docs-es/ORCHESTRATION.md](docs-es/ORCHESTRATION.md).

</details>

<details>
<summary><b>Orquestación: un planificador y sus subagentes</b> — avanzado</summary>

NOVUS RAG no es solo herramienta del ejecutor. Un planificador puede descomponer una feature en
subtareas, cada una con su guía en caché, y entregarlas a subagentes que corren en sus propios
hilos y copias del proyecto. Los roles, los tickets, la guía en caché y el estilo de commit viajan
dentro del brief.

- `register_plan`, `update_subtask`, `plan_status` dirigen el plan.
- La guía de cada subtarea se prepara en la caché mientras trabaja el planificador.
- Los subagentes nunca fusionan en la rama principal; hacen commit en su propia rama.
- Ver [docs-es/ORCHESTRATION.md](docs-es/ORCHESTRATION.md).

</details>

## Documentación

| Doc | Qué encontrarás |
|---|---|
| [docs-es/INSTALL.md](docs-es/INSTALL.md) | Requisitos, proveedores, registro del MCP, verificación, problemas comunes |
| [docs-es/OPERATIONS.md](docs-es/OPERATIONS.md) | Flujo diario, frescura y hooks de git, configuración por capas, exclusiones |
| [docs-es/STACKS.md](docs-es/STACKS.md) | Stacks y lenguajes soportados |
| [docs-es/COMMANDS.md](docs-es/COMMANDS.md) | Referencia de comandos |
| [docs-es/ARCHITECTURE.md](docs-es/ARCHITECTURE.md) | Componentes, tipos de chunk, los seis pilares, pipeline, detección de stack |
| [docs-es/MCP-TOOLS.md](docs-es/MCP-TOOLS.md) | Las doce tools, modos y catálogo de intents |
| [docs-es/ORCHESTRATION.md](docs-es/ORCHESTRATION.md) | Un planificador y sus subagentes: roles, tickets, la guía en caché |
| [docs-es/BENCHMARK.md](docs-es/BENCHMARK.md) | Modelos pequeños como ejecutores, con y sin el RAG |
| [docs-es/AGENT-CONTRACT.md](docs-es/AGENT-CONTRACT.md) | El contrato que sigue cada agente, marcas de garantía |
| [docs-es/INTERNALS.md](docs-es/INTERNALS.md) | Protección contra cuelgues, cachés versionadas |
| [docs-es/ENGRAM.md](docs-es/ENGRAM.md) | Memoria opcional entre sesiones |
| [docs-es/DECISIONS.md](docs-es/DECISIONS.md) | Los porqués no obvios, con mediciones |


## Compatibilidad

- Python 3.13-3.14 · macOS y Linux
- Clientes MCP: Claude Code · Codex · OpenCode · Cursor · Cline · Antigravity

## Contribuir

Lo más valioso es un bug con una tarea reproducible. Mira [CONTRIBUTING.md](CONTRIBUTING.md) y, para
problemas de seguridad, [SECURITY.md](SECURITY.md).

## Licencia

[MIT](LICENSE)
