[← Volver al README](../README.es.md)

# 🛠️ Instalación

Instalación corta desde cero hasta la primera revisión. Los detalles de proveedores están en [PROVIDERS.md](PROVIDERS.md), el registro de clientes MCP en [CLIENTS.md](CLIENTS.md), y la verificación y el diagnóstico en [TROUBLESHOOTING.md](TROUBLESHOOTING.md); consulta [REVIEW.md](REVIEW.md) para la guía de revisión.

## Requisitos

- **Python 3.12–3.15**: `install.sh` usa [`uv`](https://docs.astral.sh/uv/) para instalar Python 3.13 automáticamente. Con `uv tool install`, fija un Python dentro del rango si el `python3` por defecto queda fuera (`uv tool install --python 3.15 novus-rag`).
- **`git`**, para detectar la rama actual y su commit.
- **Ollama** con `nomic-embed-text`, solo si eliges embeddings locales (`nomic-local`). Sin un proveedor de embeddings explícito, Novus Rag usa **OpenCode Gemini 3072d** cuando hay una clave de OpenCode configurada y `nomic-local` si no hay ninguna.
- **`ruff`** (opcional pero recomendado) para la revisión de Python (`brew install ruff` o `pipx install ruff`); `review_change` prueba **`mypy`** si falta, y con ninguno de los dos los `.py` pasan como `VERIFY_SKIP`. Ambos deben estar en el PATH global.
- Sin Node.js, Repomix, Docker, Postgres ni Redis: el empaquetador es nativo en Python y todo lo demás corre embebido.

**Antes de los comandos:** instala `uv`, ten `git` y elige un cliente MCP. **OpenCode es el cliente y proveedor recomendado** porque una cuenta cubre el LLM y los embeddings Gemini; si no sabes qué elegir en el asistente, elige **1) OpenCode** y **1) OpenCode Gemini 3072d**. La matriz de Python, los paquetes, `install.sh` y la compatibilidad están en [Detalles de instalación](OPERATIONS.md#detalles-de-instalación).

## Instalación

**El camino limpio (PyPI, sin tocar el shell rc):**

```bash
uv tool install novus-rag    # o, en un solo paso: uvx novus-rag@latest init
```

`init` escribe todo en `~/.novus-rag/`: `config.toml` (valores) y `.env` (claves, modo `600`). **Tu configuración de shell nunca se lee ni se modifica**: los clientes que lanzan el MCP desde una GUI leen el mismo `.env`. La instalación desde el repo y los detalles de `install.sh` están en [Detalles de instalación](OPERATIONS.md#detalles-de-instalación).

## `novus-rag init`

```bash
novus-rag init               # el asistente: idioma, proveedor, claves, embeddings, workspace
```

El asistente pregunta idioma, proveedor de LLM, claves, embeddings y workspace. Las secciones antiguas `[workflow]` y `[executors]` siguen cargando pero se ignoran; consulta [PROJECT-NAMES.md](PROJECT-NAMES.md) antes de pasar `projects=`.

## `novus-rag doctor`

```bash
novus-rag doctor             # todos los checks obligatorios deben mostrar ✅
```

Una instalación de PyPI puede mostrar un ⚠️ opcional por Graphify; solo faltan las comunidades del grafo. `novus-rag status --all` muestra la configuración efectiva y `novus-rag list` los proyectos indexados.

## `novus-rag sync`

```bash
cd ~/mi-proyecto && novus-rag sync   # indexar
```

`novus-rag sync` necesita un LLM y embeddings, configurados con `novus-rag init` (locales o alojados). Si falta alguno se detiene antes de indexar y dice cuál es, apuntando a `novus-rag init`. Sin ellos no hay resúmenes de ficheros ni búsqueda semántica. Para CI, `novus-rag sync --structure-only` es una opción explícita que indexa solo la estructura (rutas, llamadas, tablas y convenciones de nombres) sin modelos: sin resúmenes y sin búsqueda semántica. No se recomienda para el trabajo diario. Sin ninguna clave, el MCP y la CLI arrancan igual. El primer `sync` se puede usar en cerca de un minuto y se completa en segundo plano: unos 10 minutos para los 788 ficheros indexados de `nestjs/nest`. Para el sync progresivo y las exclusiones por defecto ver [OPERATIONS.md](OPERATIONS.md).

## Primera revisión

```bash
novus-rag review
```

Ver [REVIEW.md](REVIEW.md) para qué detecta, códigos de salida y CI.

## Hooks opcionales

```bash
novus-rag hooks install      # el asistente init ya lo ofrece
```

Los hooks globales de Git actúan solo en proyectos indexados: `pre-commit` ejecuta `novus-rag review --staged` (un ❌ bloquea el commit), `post-commit` reindexa tras un commit directo y `post-merge` reindexa. `novus-rag hooks status|uninstall`. Ver [OPERATIONS.md](OPERATIONS.md).

## Conectar un agente

```bash
novus-rag mcp-config opencode        # o codex / claude
```

El registro de cada cliente está en [CLIENTS.md](CLIENTS.md).

## Actualizar

**Reinstalar o actualizar es seguro.** En una instalación de PyPI, ejecuta `uv tool upgrade novus-rag` y después `novus-rag doctor`; `novus-rag restart` detiene el MCP y cada cliente lo relanza en la siguiente consulta (reinicia OpenCode tras actualizar). Actualizar no toca tu configuración, claves ni índice: tus proyectos siguen funcionando sin otro `sync`. La excepción es la skill `novus-rag`, que actualizas tú porque nunca se sobrescribe tu copia: si `novus-rag doctor` dice que está desactualizada, borra la carpeta que indica y ejecuta `novus-rag mcp-config <cliente>`. Cuando una versión nueva lee mejor el código, `novus-rag status` lo dice, y `novus-rag sync` en ese proyecto lo aplica: vuelve a leer todos los archivos, pero reutiliza los resúmenes y embeddings de los que no cambiaron.

## Windows (WSL2)

Windows nativo no está soportado. **WSL2 (Ubuntu)** es una opción basada en Linux que puedes probar, pero esta versión no se ha validado en WSL2. Ejecuta estos comandos dentro de Ubuntu y revisa el diagnóstico antes de usarlo con tus proyectos:

```bash
# Dentro de tu terminal Ubuntu en WSL2
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install novus-rag
novus-rag init && novus-rag doctor
```

Mantén tus repositorios dentro del sistema de archivos Linux (`~/projects/...`). Un cliente MCP del lado de Windows necesita un comando `wsl.exe` que resuelva el ejecutable Linux `novus-rag`; el registro normal para Windows del cliente no configura por sí solo ese puente.

## Enlaces

- [PROVIDERS.md](PROVIDERS.md): perfiles de LLM y embeddings, credenciales, cuentas, modelos de embeddings y controles de indexación.
- [CLIENTS.md](CLIENTS.md): registro del MCP, rutas de configuración de clientes, instalación de la skill y varias cuentas.
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md): lista de verificación, fallos comunes y la demo aislada.
- [REVIEW.md](REVIEW.md): guía y lista de revisión.
- [OPERATIONS.md](OPERATIONS.md): flujo diario, frescura, capas de configuración, exclusiones y detalles de instalación.
- [AGENT-CONTRACT.md](internals/AGENT-CONTRACT.md) · [INTERNALS.md](internals/INTERNALS.md) · [DECISIONS.md](internals/DECISIONS.md) · [EVALUATION.md](internals/EVALUATION.md) · [TIMEOUTS.md](internals/TIMEOUTS.md): manuales internos del contrato del agente, notas de implementación, decisiones clave, evaluación offline y plazos.
- [ENGRAM.md](ENGRAM.md), [PROJECT-NAMES.md](PROJECT-NAMES.md), [COMMANDS.md](COMMANDS.md), [ARCHITECTURE.md](ARCHITECTURE.md), [MCP-TOOLS.md](MCP-TOOLS.md), [STACKS.md](STACKS.md), [BENCHMARK.md](BENCHMARK.md): referencias de Engram, nombres, comandos, arquitectura, tools, stacks y benchmark.
