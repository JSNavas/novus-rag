[← Volver al README](../README.md)

# 🛠️ Instalación

Requisitos, setup paso a paso, configuración del LLM (rutas A/B/C), Engram y verificación post-instalación con su troubleshooting.

## 🛠️ Instalación

### LLM provider (chat)

> Todo lo de esta sección puede ir en `~/.novus/config.toml` (`[llm]` y `[embeddings]`) en vez de
> en el shell; las variables de entorno siguen funcionando y ganan al fichero. Las claves, nunca en
> el fichero: entorno o `~/.novus/.env`.

El chat (triage, summarizer, resumen de comunidad, intent y convenciones) sale
por uno de dos caminos, elegido por configuración:

- **Sin `NOVUS_LLM_BASE_URL`** (por defecto): OpenRouter, como se describe en la
  sección siguiente. Nada cambia.
- **Con `NOVUS_LLM_BASE_URL`** (ruta B): el chat va a un endpoint compatible con la API
  de mensajes de Anthropic, p. ej. un proxy de suscripción.
- **Con `NOVUS_LLM_PROVIDER=opencode`** (ruta C, gratis): el RAG llama a OpenCode Go
  directamente con tus claves `OPENCODE_API_KEY_N` de `~/.novus/.env` (la sesión
  `x-opencode-session` la pone el propio RAG), y los embeddings pueden ser locales
  (Ollama): no hace falta `NOVUS_OPENROUTER_KEY`. Ver *Rutas del RAG*.

| Variable | Obligatoria | Para qué | Ejemplo |
|---|---|---|---|
| `NOVUS_LLM_BASE_URL` | Solo para activar este camino | URL del endpoint. Sin ella se usa OpenRouter. | `http://127.0.0.1:4000` |
| `NOVUS_LLM_API_KEY` | Según el endpoint | Clave que pide el endpoint. Si no pide ninguna, déjala sin definir. | Cualquier valor (`proxy-local`) |
| `NOVUS_LLM_MODEL` | No | Modelo de todas las llamadas de chat. Por defecto `claude-haiku-5-5`. | `claude-haiku-5-5` |

Sirve cualquier proxy compatible con la API de mensajes de Anthropic (por ejemplo, uno
que use tus suscripciones de Claude en vez de saldo de OpenRouter). Con los valores de la
tabla, para usarlo basta con:

```bash
export NOVUS_LLM_BASE_URL=http://127.0.0.1:4000 NOVUS_LLM_API_KEY=proxy-local NOVUS_LLM_MODEL=claude-haiku-5-5
```

Ruta C (free): **OpenCode Go directo** (sin gateway) + embeddings locales.
Las keys de tus cuentas de OpenCode van en `~/.novus/.env` (ignorado por
git, permisos `600`), tantas como tengas; el número es el orden de fallback:

```bash
# ~/.novus/.env
OPENCODE_API_KEY_1=...
OPENCODE_API_KEY_2=...
# OPENCODE_API_KEY_3=...
```

```bash
export NOVUS_LLM_PROVIDER=opencode
export NOVUS_LLM_MODEL=opencode_go/beam-free
export NOVUS_LLM_FALLBACK_MODELS=opencode_go/deepseek-v4.1-flash   # coma, hasta 5
export NOVUS_LLM_PRIMARY_TIMEOUT=60                                 # por intento
export NOVUS_RAG_QUERY_TIMEOUT=150
export NOVUS_EMBED_BASE_URL=http://localhost:11434/v1 NOVUS_EMBED_API_KEY=ollama \
       NOVUS_EMBED_MODEL=nomic-embed-text NOVUS_EMBED_DIM=768
```

Comportamiento cuando el endpoint no responde:

- **Sin fallback a OpenRouter.** Si la URL está definida, una caída es un error
  que dice qué endpoint falló y por qué (error de conexión, timeout, 5xx,
  401/403, 429). No se gasta saldo de OpenRouter por esa vía.
- **El MCP sigue respondiendo.** El triage puntúa los chunks con 2 sin guardarlo
  en caché, y el summarizer devuelve un aviso en lugar de una sección.
- **El indexado no se detiene.** Se omite el paso que falla (resumen de
  comunidad, intent o convenciones) y el resto se indexa. El intent que falta
  se rellena en el siguiente reindex.
- **Concurrencia.** Con el endpoint, el chat se limita a 24 llamadas en paralelo
  (`ENDPOINT_MAX_PARALLEL`, medido: 32 ya no sube el caudal).
- **Thinking apagado (V11.9.111).** Todo lo que el RAG pide al LLM es transcribir,
  puntuar o reformular. Haiku 5.5 piensa por defecto con los tokens del mismo
  `max_tokens` de la respuesta, y así el triage y la variante de negocio salían
  vacíos el 100% de las veces. `llm.py` envía `thinking: disabled`; si el modelo
  no lo admite baja a `between_tools` (Sonnet 5.5) y luego a `effort: low`
  (Opus 5.5). **No se apaga en el proxy**: el proxy también puede atender a otros clientes.

### Por qué OpenRouter es la única API necesaria

> Esta sección describe el camino por defecto. Con `NOVUS_LLM_BASE_URL` definida,
> el chat deja OpenRouter (ver *LLM provider*); los embeddings siguen aquí.

**Las rutas A/B están optimizadas para usar OpenRouter como gateway único de LLMs.**
Una sola API key (`NOVUS_OPENROUTER_KEY`) cubre:

- **Embeddings** (`openai/text-embedding-3-small` vía provider Azure) — el motor
  que convierte cada chunk de código en un vector de 1536 dimensiones. En la
  ruta C el embedder es local: `nomic-embed-text` (768d, Ollama, $0).
- **Triage** (`google/gemini-2.5-flash-lite`) — modelo barato y rápido que
  puntúa cada chunk del 1 al 5 antes de pasarlo al summarizer. El mismo modelo
  genera la variante de negocio de la query y extrae las convenciones (Pillar 5).
- **Summarizer** (default `anthropic/claude-haiku-5.5`) — el que escribe la
  respuesta estructurada final que ve el agente.
- **Síntesis del indexador** (`SYNTH_MODEL_COMMUNITY` y `SYNTH_MODEL_INTENT`,
  ambos `z-ai/glm-5.3-flash`; `SYNTH_REASONING = {"effort": "low"}`;
  `intent_semaphore=28`) — dos trabajos: resumir cada comunidad del grafo
  Louvain en el chunk `architecture`, y el intent por fichero ("qué hace este
  archivo"), que es la llamada de más volumen del indexado.

  **El effort no es opcional**: este modelo tiene `reasoning.mandatory=true`
  —apagarlo da 400— y su `default_effort` es `max`, con el que gasta 5-7×
  tokens de salida y pasa a ser MÁS caro y más lento que lo que reemplaza.
  Medirlo con el default y concluir "caro" fue el error que casi cierra la
  investigación en V11.9.64.

  **Y el par modelo+semáforo va junto**: GLM genera ~2× tokens de salida por
  fichero, así que su cuello es el paralelismo (sem=8 → 32,1s; sem=28 →
  20,7s). Gemini es más rápido (8,4s a sem=8) pero 3,31× más caro aquí, y con
  sem=28 pedía 429. Entre V11.9.72 y V11.9.78 esto estuvo en gemini — ver el
  historial, porque el cambio de ida y vuelta es la lección: el modelo era el
  5% de un indexado cuyo cuello estaba en el cache de embeddings.

  **El par modelo+semáforo va junto.** Entre V11.9.64 y V11.9.71 los dos
  trabajos fueron a `z-ai/glm-5.3-flash` con `effort=low` (3,31× más barato en
  el intent y un resumen de comunidad algo más preciso), y el semáforo subió a
  28 porque GLM genera ~2× tokens de salida y su cuello era el paralelismo. En
  V11.9.72 se revierte **por velocidad**, decisión del usuario: el intent con
  gemini tarda 7,4s contra 10,8s de GLM sobre los 54 ficheros de un proyecto de prueba
  (medido el 03-nov-2026), a cambio de pagar 3,31× más en esa llamada. Si
  vuelve GLM, sube el semáforo a 28 con él y pon
  `reasoning: {"effort": "low"}`: ese modelo tiene `reasoning.mandatory=true`
  —apagarlo da 400— y su `default_effort` es `max`, con el que gasta 5-7×
  tokens de salida y es más caro *y* más lento que lo que reemplaza.
- **Cambio de modelo** — `[llm] summarizer_model` en `~/.novus/config.toml` (o
  `NOVUS_SUMMARIZER_MODEL`) cambia el summarizer sin tocar código; después,
  `novus-rag restart`. La key sigue siendo la misma porque todos los modelos pasan por
  OpenRouter.

> **Las rutas A/B usan OpenRouter como gateway único**: no se necesita key
> separada de OpenAI, Anthropic, Google ni Z.AI. La **ruta C free** cambia eso
> a propósito: OpenCode Go directo con tus cuentas + Ollama local para los embeddings.

> ⚠️ **Por qué `NOVUS_OPENROUTER_KEY` y no `OPENROUTER_API_KEY`.** `OPENROUTER_API_KEY`
> es un nombre muy común: muchos proyectos lo exportan en su `.env` o en el
> `.zshrc`, a veces apuntándolo a **otro proveedor** compatible con el SDK de
> OpenAI (NVIDIA NIM, Groq, Together…) para reutilizar código. Si eso pasa, el
> indexador manda un token que OpenRouter no reconoce y **todas** las llamadas
> mueren con `401 - Missing Authentication header`. El stack lee su propia
> variable para quedar aislado de ese choque, con fallback a la antigua:
>
> ```python
> os.getenv("NOVUS_OPENROUTER_KEY") or os.getenv("OPENROUTER_API_KEY")
> ```
>
> El valor debe ser una key real de OpenRouter (empieza por `sk-or-v1-`).

### Requisitos del sistema

- **Python 3.11+** — el MCP corre en este intérprete con `asyncio` moderno.
- **Node.js 18+** — runtime de Repomix (packer) y Graphify (extractor de grafo).
- **`jq`** — el detector de stack lee `package.json` con esta herramienta.
  Instalación: `brew install jq` (macOS) o `apt install jq` (Linux).
- **`git`** — solo para detectar la rama actual. El re-index incremental NO depende de git.
- **`ruff`** — verificador estático de Python que usa `verify_file`.
  Instalación: `brew install ruff` (macOS) o `pipx install ruff` (Linux).
  **Debe estar en el PATH global**, no en el venv del proyecto: `verify_file`
  lo resuelve con `shutil.which` desde el proceso MCP. Sin él, todo archivo
  `.py` pasa por `verify_file` **sin analizarse** (ver aviso abajo).
- **`NOVUS_OPENROUTER_KEY`** — saca la tuya en [openrouter.ai/keys](https://openrouter.ai/keys).
  Si no está definida, el stack cae a `OPENROUTER_API_KEY` (ver aviso abajo).
- **`NOVUS_LLM_BASE_URL`**, **`NOVUS_LLM_API_KEY`**, **`NOVUS_LLM_MODEL`** (opcionales)
  — para mandar el chat a un endpoint compatible con Anthropic.
  Ver *LLM provider (chat)*.
- **Sin Ollama, sin Docker, sin Postgres, sin Redis** para las rutas A/B:
  todo corre embebido. La ruta C free solo añade Ollama local con `nomic-embed-text`
  (embeddings); el chat va directo a OpenCode Go, sin servicios intermedios.

### Tecnologías instaladas y por qué

| Paquete | Comando de instalación | Para qué se usa |
|---|---|---|
| **`lancedb`** | `pip install lancedb` | Base vectorial local (Apache Arrow). Cada proyecto indexado vive en la base de su modelo de embeddings (`~/.novus_rag_db` para el cloud; `~/.novus_rag_db_nomic-embed-text` para nomic). Soporta búsqueda vectorial + FTS en la misma query. |
| **`openai`** (SDK) | `pip install openai` | Cliente HTTP async para llamar a OpenRouter. El SDK de OpenAI es compatible (`base_url=openrouter.ai/api/v1`). Usado para embeddings, triage y summarizer. |
| **`mcp` + `fastmcp`** | `pip install mcp fastmcp` | Protocolo MCP (Model Context Protocol) + servidor sobre stdio. Es lo que conecta `novus_mcp.py` con Claude Code / Cline / Cursor. |
| **`tree-sitter==0.21.3`** + **`tree-sitter-languages==1.10.2`** | `pip install tree-sitter==0.21.3 tree-sitter-languages==1.10.2` | Parser AST multi-lenguaje (TS/JS/Python/PHP). **Versiones fijadas** — las grammars rompen retro-compatibilidad. |
| **`repomix`** | `npm install -g repomix@1.18.1` | Packer que toma N archivos del proyecto y emite UN solo XML estructurado (`repomix-output.xml`). Es la fuente única de verdad que come el indexador. **Versión fijada a propósito**: el indexador parsea ese XML para calcular cada `path:line`, y repomix no versiona su formato de salida. Antes de subirla, corré `./venv_v9/bin/python test/test_repomix_contract.py`; `mix` avisa si la instalada no coincide con `NOVUS_REPOMIX_EXPECTED`. |
| **`graphify`** | `pipx install graphifyy` (lo instala `install.sh` en `.graphify-venv/`) | Extrae el grafo de dependencias del proyecto a `graph.json`. Sobre ese grafo se calculan las comunidades (Louvain) que llenan los chunks `architecture`. |
| **`ruff`** | `brew install ruff` / `pipx install ruff` | Linter+analizador estático de Python que ejecuta `verify_file` (Compiler-in-the-Loop). Binario único, sin dependencias. Va **global**, no en el venv: se resuelve por PATH. |
| **`engram`** (MCP separado) | Ver setup más abajo | Memoria persistente entre sesiones. NO es parte del repo, es otro servidor MCP que corre en paralelo y guarda decisiones/bugs/best-practices. |

### Setup completo paso a paso

```bash
git clone git@github.com:JSNavas/novus-rag.git ~/NOVUS-STACK
cd ~/NOVUS-STACK && ./install.sh
```

`install.sh` crea el venv, instala `requirements.txt`, instala `repomix` con npm y `graphify` en su propio venv (`.graphify-venv/`),
enlaza `novus-rag` en `~/.local/bin` y lanza `novus-rag init`, un **asistente en la terminal** que
pregunta idioma, proveedor de LLM, claves, embeddings y workspace (sin terminal interactiva escribe la
plantilla comentada). Se puede repetir sin miedo. Para cambiar un valor después:
`novus-rag config set output.language en`. Luego:

```bash
novus-rag status                     # configuración efectiva
novus-rag mcp-config claude          # registro del MCP (o codex / opencode)
cd ~/mi-proyecto && novus-rag sync   # indexar
novus-rag eval                       # suite + evaluaciones (sin regresiones)
```

Sin ninguna clave configurada el MCP y la CLI arrancan igual: solo las llamadas al LLM fallan, con
un error claro.

**Reinstalar o actualizar es seguro.** Con una instalación existente, `install.sh` reutiliza el venv,
actualiza dependencias y la CLI, y **no toca** la configuración, las claves ni el índice (base
vectorial, hashes, caches). `novus-rag init` pregunta antes de reconfigurar (Enter = no); si dices que
sí, parte de tu configuración actual (Enter conserva cada valor, lo que no pregunta se mantiene, y
guarda una copia `.bak`) y avisa si cambiar de embeddings te llevaría a otra base vectorial.

> ⚠️ Las versiones de tree-sitter están fijadas (`0.21.3` + `1.10.2`). NO
> actualizar — las grammars de los lenguajes rompen retro-compatibilidad y el
> extractor de AST queda mudo en archivos modernos.

> `NODE_OPTIONS=--max-old-space-size=8192` sube el heap de Node a 8GB para que
> la extensión Claude Code en VS Code (que procesa el stream stdio del MCP en
> V8) no se quede sin memoria en auditorías largas.

### Configurar Engram (memoria persistente)

Engram es **otro servidor MCP** que corre en paralelo a Novus RAG. No es
opcional: el contrato del agente asume que está disponible para guardar
planes, bugs y best-practices entre sesiones.

```bash
# Instalación oficial — sigue las instrucciones del repo de Engram.
# Versión recomendada: la más reciente con soporte de mem_save proactivo.
# Engram corre como proceso aparte gestionado por Claude Code.
```

### Configurar MCP en Claude Code

`~/.claude/settings.json` (Linux/macOS) o `%APPDATA%\Claude\settings.json` (Windows):

```json
{
  "mcpServers": {
    "novus-rag": {
      "command": "/Users/<tu-user>/NOVUS-STACK/venv_v9/bin/python3",
      "args": ["-u", "/Users/<tu-user>/NOVUS-STACK/novus_mcp.py"],
      "env": {
        "NOVUS_LLM_PROVIDER": "opencode",
        "NOVUS_LLM_MODEL": "opencode_go/beam-free",
        "NOVUS_LLM_FALLBACK_MODELS": "opencode_go/deepseek-v4.1-flash",
        "NOVUS_RAG_QUERY_TIMEOUT": "150",
        "NOVUS_EMBED_BASE_URL": "http://localhost:11434/v1",
        "NOVUS_EMBED_API_KEY": "ollama",
        "NOVUS_EMBED_MODEL": "nomic-embed-text",
        "NOVUS_EMBED_DIM": "768"
      }
    },
    "engram": {
      "command": "engram",
      "args": ["mcp"]
    }
  },
  "permissions": {
    "defaultMode": "acceptEdits",
    "allow": [
      "mcp__novus-rag__search_novus_knowledge",
      "mcp__novus-rag__list_indexed_projects",
      "mcp__novus-rag__verify_file",
      "mcp__engram__mem_search",
      "mcp__engram__mem_save",
      "mcp__engram__mem_get_observation",
      "mcp__engram__mem_session_summary",
      "mcp__engram__mem_session_start",
      "mcp__engram__mem_session_end",
      "mcp__engram__mem_update",
      "mcp__engram__mem_stats",
      "mcp__engram__mem_timeline",
      "mcp__engram__mem_capture_passive",
      "mcp__engram__mem_merge_projects",
      "mcp__engram__mem_judge",
      "mcp__engram__mem_suggest_topic_key",
      "mcp__engram__mem_save_prompt",
      "mcp__engram__mem_current_project",
      "mcp__engram__mem_context"
    ]
  }
}
```

> **Por qué `-u`**: fuerza `stdout`/`stderr` en modo unbuffered. Sin él, Python
> acumula responses largas en buffer y dispara `MCP error -32000: Connection closed`
> en el cliente VS Code.

> **Por qué `defaultMode: "acceptEdits"`**: con las 17 tools de Engram + las 3
> tools de Novus en la allowlist, Claude Code deja de pedir permiso en cada
> llamada. Crítico para que el pipeline obligatorio del heredoc (consulta RAG +
> mem_search en paralelo al inicio de cada sesión) sea fluido.

### Configurar MCP en OpenCode, Codex y Antigravity

El registro de arriba es el de Claude Code. Cada cliente guarda SU propio registro;
`novus-rag mcp-config <cliente>` imprime el de `claude`, `codex` u `opencode`.

**Ya no hace falta embeber el `env`:** el MCP lee `~/.novus/config.toml` y `~/.novus/.env` por su
cuenta, también cuando el cliente se abre desde el Dock sin pasar por el shell. Las variables
`NOVUS_*` en el registro siguen funcionando y ganan al fichero; los ejemplos de abajo son de
instalaciones anteriores y sirven si prefieres fijar valores por cliente.

**OpenCode** — `~/.config/opencode/opencode.jsonc` (o `opencode mcp add` y
luego editar el `environment`):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "novus-rag": {
        "type": "local",
        "command": ["/Users/<tu-user>/NOVUS-STACK/venv_v9/bin/python3",
                    "-u", "/Users/<tu-user>/NOVUS-STACK/novus_mcp.py"],
        "environment": { "NOVUS_LLM_PROVIDER": "opencode",
          "NOVUS_LLM_MODEL": "opencode_go/beam-free",
          "NOVUS_LLM_FALLBACK_MODELS": "opencode_go/deepseek-v4.1-flash",
          "NOVUS_RAG_QUERY_TIMEOUT": "150",
          "NOVUS_EMBED_BASE_URL": "http://localhost:11434/v1",
          "NOVUS_EMBED_API_KEY": "ollama", "NOVUS_EMBED_MODEL": "nomic-embed-text",
          "NOVUS_EMBED_DIM": "768" }
      },
      "engram": { "type": "local", "command": ["/opt/homebrew/bin/engram", "mcp"] }
    }
  }
}
```

> OpenCode **recarga los MCP solo** al guardar el config (watcher). No hace
> falta reiniciar el cliente.

**Codex** — `~/.codex/config.toml`:

```toml
[mcp_servers.novus-rag]
command = "/Users/<tu-user>/NOVUS-STACK/venv_v9/bin/python3"
args = ["-u", "/Users/<tu-user>/NOVUS-STACK/novus_mcp.py"]
env = { NOVUS_LLM_PROVIDER = "opencode", NOVUS_LLM_MODEL = "opencode_go/beam-free", NOVUS_LLM_FALLBACK_MODELS = "opencode_go/deepseek-v4.1-flash", NOVUS_RAG_QUERY_TIMEOUT = "150", NOVUS_EMBED_BASE_URL = "http://localhost:11434/v1", NOVUS_EMBED_API_KEY = "ollama", NOVUS_EMBED_MODEL = "nomic-embed-text", NOVUS_EMBED_DIM = "768" }

[mcp_servers.engram]
command = "/opt/homebrew/bin/engram"
args = ["mcp"]
```

**Antigravity** — `~/Library/Application Support/Antigravity/User/settings.json`
(esquema VS Code: `mcp.servers`, `"type": "stdio"` y `env` en objeto):

```jsonc
{ "mcp": { "servers": { "novus-rag": { "type": "stdio",
  "command": "/Users/<tu-user>/NOVUS-STACK/venv_v9/bin/python3",
  "args": ["-u", "/Users/<tu-user>/NOVUS-STACK/novus_mcp.py"],
  "env": { "NOVUS_LLM_PROVIDER": "opencode", "NOVUS_LLM_MODEL": "opencode_go/beam-free",
    "NOVUS_LLM_FALLBACK_MODELS": "opencode_go/deepseek-v4.1-flash",
    "NOVUS_RAG_QUERY_TIMEOUT": "150", "NOVUS_EMBED_BASE_URL": "http://localhost:11434/v1",
    "NOVUS_EMBED_API_KEY": "ollama", "NOVUS_EMBED_MODEL": "nomic-embed-text",
    "NOVUS_EMBED_DIM": "768" } } } } }
```

> **Al cambiar de ruta o de modelo:** edita `~/.novus/config.toml` (y los registros solo si
> fijaste variables en ellos). Un cliente ya abierto conserva el proceso viejo en memoria:
> `novus-rag restart` lo detiene y cada cliente relanza el suyo en la próxima query.

### Verificación post-instalación

```bash
# 1. Configuración efectiva, herramientas y dónde están las claves
novus-rag status

# 2. Suite de tests (no necesita claves ni índice)
novus-rag eval

# 2-bis. ¿Los verificadores de verify_file están? (su ausencia es SILENCIOSA)
which ruff || echo "⚠️ sin ruff: los .py pasan verify_file sin analizarse"
which tsc  || echo "ℹ️ sin tsc global: se usa el local del proyecto (node_modules/.bin)"

# 3. ¿La API key responde? (usa la MISMA variable que lee el indexador)
curl -s https://openrouter.ai/api/v1/key \
  -H "Authorization: Bearer ${NOVUS_OPENROUTER_KEY:-$OPENROUTER_API_KEY}" | jq '.data.usage'
# Debería devolver el gasto acumulado de la key. Si sale 401, la variable
# está vacía o apunta a un proveedor que no es OpenRouter.

# 4. Indexar un proyecto de prueba:
cd /tu-proyecto-real
novus-rag sync
# Debería terminar con: 💎 ESTRUCTURA CONSOLIDADA: ...
```

#### `401 - Missing Authentication header` en cada archivo

Síntoma: la indexación lista los archivos, pero todos fallan con ese 401 y el
resumen final dice `API calls: 0 | Textos: 0`.

Es **siempre** un problema de key, no de OpenRouter caído. Comprueba en este orden:

```bash
# a) ¿Qué key está viendo realmente el indexador?
printenv NOVUS_OPENROUTER_KEY OPENROUTER_API_KEY | cut -c1-12
# Debe empezar por 'sk-or-v1-'. Si ves 'nvapi-', 'gsk_' o 'sk-proj-',
# alguien repuntó la variable a otro proveedor: define NOVUS_OPENROUTER_KEY.

# b) ¿Hay un export tardío en tu shell que la pise? (el entorno gana a ~/.novus/.env)
grep -n 'OPENROUTER_API_KEY' ~/.zshrc ~/.bashrc 2>/dev/null

# c) ¿La key sigue viva y con crédito?
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $NOVUS_OPENROUTER_KEY"
```

Tras cambiar la clave (en `~/.novus/.env` o en tu shell), reinicia el MCP con `novus-rag restart`
para que recoja el valor.

#### `404 - Provider returned error` / `Model not exist` en Graph-Intelligence

Síntoma: todos los archivos se indexan bien, y el run muere justo en
`🕸️ [Graph-Intelligence] Procesando Grafo` con un traceback de
`openai.NotFoundError: 404` que nombra un `provider_name` y
`provider_error_code: model_not_found`.

No es la key ni el modelo: es **el provider concreto** que dejó de servir ese
modelo. En `index_graph_semantically()` la lista `PROVIDERS` se manda como
**preferencia**, no como pin:

```python
extra_body={"provider": {"order": PROVIDERS}, "reasoning": {"enabled": False}}
```

Sin `allow_fallbacks: False`, OpenRouter intenta el provider de cabeza y, si
responde 404, enruta al siguiente de los ~17 que sirven el modelo. Si alguna vez
vuelves a clavar el provider, recuerda que ese paso corre en un
`asyncio.gather` sin `try/except`: una sola comunidad que falle aborta el
indexado completo, incluidos los chunks de código ya embebidos.

Para comprobar qué providers sirven hoy un modelo:

```bash
curl -s https://openrouter.ai/api/v1/models/z-ai/glm-5.3-flash/endpoints \
  | jq -r '.data.endpoints[].provider_name'
```

Y para saber **si un modelo deja apagar el razonamiento y qué efforts admite**
—el dato que decidió V11.9.64 y que no se ve en la tabla de precios:

```bash
curl -s https://openrouter.ai/api/v1/models \
  | jq -r '.data[] | select(.id=="z-ai/glm-5.3-flash") | .reasoning'
# {"mandatory": true, "supported_efforts": ["max","high","low"],
#  "default_effort": "max"}
```

---

## 🔧 Compatibilidad

- **Python**: 3.11+
- **OS**: macOS (Apple Silicon validado), Linux (debería funcionar)
- **Embedding**: `openai/text-embedding-3-small` (1536d, OpenRouter Azure) **o**
  `nomic-embed-text` (768d, Ollama local, ruta C free)
- **Triage / convenciones**: `google/gemini-2.5-flash-lite` (OpenRouter Google)
- **Síntesis del indexador**: `z-ai/glm-5.3-flash` con
  `reasoning: {effort: "low"}` e `intent_semaphore=28` — ver V11.9.79 antes
  de cambiar el modelo o el effort
- **Summarizer default**: `anthropic/claude-haiku-5.5` (OpenRouter Anthropic,
  `reasoning: {effort: "low"}`, sin `temperature` — ver V11.9.60)
- **tree-sitter**: `0.21.3` + `tree-sitter-languages` `1.10.2` (versiones fijadas)

---

