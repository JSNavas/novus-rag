[← Volver al README](../README.es.md)

# 🛠️ Instalación

Requisitos, instalación paso a paso, proveedores de LLM y embeddings, registro del MCP en cada cliente
y verificación posterior con los problemas más comunes.

## Requisitos

- **Python lo gestiona `install.sh`**: usa [`uv`](https://docs.astral.sh/uv/) para instalar
  Python 3.13 automáticamente, incluso si el sistema trae 3.11/3.12. No hace falta instalar Python
  a mano. Novus Rag soporta **Python 3.12–3.15**; con `uv tool install`, `uv` usa el `python3` por
  defecto que encuentre, así que fija uno si ese intérprete queda fuera del rango
  (`uv tool install --python 3.15 novus-rag`).
- **Node.js 18+** (opcional), solo para Repomix, el fallback XML legacy y oráculo del contrato; el empaquetador por defecto es nativo en Python.
- **`git`**, para detectar la rama actual y su commit.
- **Ollama** con `nomic-embed-text`, solo si eliges los embeddings locales gratuitos
  (`ollama pull nomic-embed-text`). El perfil OpenCode por defecto usa Gemini 3072d y no
  necesita Ollama.
- **`ruff`** (opcional pero recomendado), el verificador de Python que usa `review_change`
  (`brew install ruff` o `pipx install ruff`). Si falta, `review_change` prueba **`mypy`**; con
  ninguno de los dos, los `.py` pasan **sin analizarse** (`VERIFY_SKIP`). Ambos deben estar en el
  PATH global.
- Sin Docker, sin Postgres, sin Redis: todo lo demás corre embebido.

### Matriz de Python medida

| Python | Estado | Evidencia |
|---|---|---|
| 3.11 | No soportado | `uv pip install -r requirements.txt` falla: `numpy==2.5.5` exige Python ≥3.12 |
| 3.12 | Soportado | Suite completa en 3.12.10: 1243 pasadas, 3 omitidas; CLI `--help` e imports OK. Metadatos: `requires-python = ">=3.12,<3.16"`, classifiers 3.12–3.15. |
| 3.13 / 3.14 / 3.15 | Soportado | Matriz de CI y ejecución local en 3.15 |

La ruta sin clave también está verificada: `init --defaults` elige `nomic-local`, `doctor` indica
`Ollama + nomic-embed-text: listo` y el endpoint local `/api/embeddings` devuelve un vector de 768d.

**Antes de los comandos:** instala `uv`, ten `git` y elige un cliente MCP. **OpenCode es el cliente recomendado**; Claude Code, Codex, Cursor, Antigravity y Pi también funcionan. **OpenCode también es el proveedor recomendado** porque una cuenta cubre el LLM y los embeddings Gemini; `novus-rag init` pide la clave. Si no sabes qué elegir en el asistente, elige **1) OpenCode** y **1) OpenCode Gemini 3072d**. Al terminar, `novus-rag doctor` debe mostrar todos los checks obligatorios ✅ (una instalación de PyPI puede mostrar un ⚠️ opcional por Graphify; solo faltan las comunidades del grafo), `novus-rag list` tu proyecto y `ask`/`task` referencias `path:line`.

## Instalación

**El camino limpio (PyPI, sin tocar el shell rc):**

```bash
uv tool install novus-rag    # o, en un solo paso: uvx novus-rag@latest init
novus-rag init               # el asistente: idioma, proveedor, claves, embeddings, workspace
```

`init` escribe todo en `~/.novus-rag/`: `config.toml` (valores) y `.env` (claves, modo `600`).
**Tu configuración de shell nunca se lee ni se modifica** — no hacen falta líneas `export` en
`.zshrc`/`.bashrc`, y no se usan: la instalación es idéntica con cualquier shell, y los clientes
que lanzan el MCP desde una GUI (que no hereda el entorno del terminal) leen el mismo `.env`.

O desde el repo (desarrollo):

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
```

`install.sh` crea los venvs bajo `~/.novus-rag` (Python 3.13 con `uv`), instala `requirements.txt`,
instala `graphify` en su propio venv (`~/.novus-rag/.graphify-venv/`), enlaza
`novus-rag` en `~/.local/bin` y lanza `novus-rag init`, un
**asistente interactivo** que pregunta idioma, proveedor de LLM, claves, embeddings, workspace y si
activar la memoria Engram (`[memory] enabled = true/false`; sin terminal interactiva escribe la
plantilla comentada). También pregunta por los extras opcionales de abajo, incluso cuando conservas
tu configuración. En una instalación nueva la memoria queda desactivada por defecto (`n`); si la
configuración existente ya tenía `[memory] enabled = true`, Enter la conserva activada y responder
que no la apaga. Cuando la memoria está activada y falta el binario `engram`, `extras` pregunta
aparte si instalarlo (por defecto No) y solo entonces usa Homebrew o Go; con la memoria desactivada
no se pregunta nada de Engram ni se toca nada.

- **Hooks de git** (recomendado): un `pre-commit` global que ejecuta `novus-rag review --staged` (el
  compilador del proyecto y su propio patrón de nombres sobre las líneas que cambiaste; un ❌
  bloquea el commit), un `post-commit` global que reindexa tras un commit directo en la rama
  indexada y un `post-merge` global que reindexa y cierra en la memoria las tareas terminadas.
  Se instalan una vez por máquina y solo actúan en proyectos indexados. Funcionan igual haga el
  commit quien lo haga: Claude Code, Codex, Cursor, OpenCode o una persona. En un repo con un
  `core.hooksPath` local (husky), la instalación lo detecta y escribe el bloque `post-commit` en
  `.husky/post-commit`: los hooks propios del proyecto siguen intactos y no se fija ningún
  `core.hooksPath` global. `novus-rag hooks status|uninstall`.
- **Engram** (memoria entre chats, opt-in): el asistente puede activar `[memory] enabled = true`;
  si falta el binario `engram`, `extras` pregunta aparte (por defecto No) antes de instalarlo con
  Homebrew o Go. Ver [ENGRAM.md](ENGRAM.md).

El asistente no pregunta por un workflow de Novus ni por subagentes: el MCP es una herramienta
técnica neutral. La memoria del proyecto es opt-in (`[memory] enabled = false` es el valor por
defecto) y, mientras está desactivada, nada lee, escribe, ejecuta ni abre Engram. Actívala
explícitamente con `[memory] enabled = true`; los datos antiguos quedan intactos, el reindexado es
independiente, los hooks de memoria no hacen nada mientras está desactivada y el estado se ve en
`novus-rag status` y `novus-rag doctor`.

Las secciones antiguas `[workflow]` y `[executors]` siguen cargando sin error pero se ignoran, nunca
reactivan nada y no se reescriben automáticamente; la CLI muestra un aviso visible y la plantilla
nueva no las escribe, mientras se conservan `[llm]`/`[embeddings]` y los modos de consulta. Consulta
[PROJECT-NAMES.md](PROJECT-NAMES.md) antes de pasar `projects=`: el nombre del repo en GitHub, el
del proyecto indexado y el de la memoria de Engram no son el mismo.

Después:

```bash
novus-rag status                     # configuración efectiva
novus-rag mcp-config opencode        # registro del MCP (recomendado; o codex / claude)
cd ~/mi-proyecto && novus-rag sync   # indexar
novus-rag eval                       # tests + evaluaciones (sin regresiones)
```

Sin ninguna clave, el MCP y la CLI arrancan igual; `sync` se detiene al principio y te dice que
ejecutes `novus-rag init`.

`novus-rag sync` es **progresivo**: el índice estructural (AST, esquema, reglas de negocio) se puede
consultar en torno a un minuto (READY), mientras los embeddings, resúmenes, grafo y convenciones
terminan en segundo plano (COMPLETE) y se reanudan donde se quedaron si se interrumpen. Usa
`novus-rag sync --wait` para esperar a las fases LLM, o `--force` para reindexar desde cero. El indexado
muestra una sola barra de progreso en todas las fases (el mismo diseño incluso si se captura la salida)
con una estimación de cuándo termina; `novus-rag status` muestra ese mismo ETA mientras el trabajo en
segundo plano sigue activo. Antes de indexar, `sync` recomienda excluir directorios de ruido
(`backtest/`, `research/`…) y
`novus-rag config --exclude <ruta>` lo aplica.
El pack también ignora por defecto informes generados, catálogos de traducción, snapshots de tests,
fixtures, datasets, notebooks, salidas de cobertura, apps de ejemplo y suites de integración
(`**/reports/**`, `**/locales/**`, `**/__snapshots__/**`, `**/*.snap`, `**/fixtures/**`,
`**/datasets/**`, `**/coverage/**`, `**/sample/**`, `**/examples/**`, `**/integration/**`…). Estos
patrones se midieron en los proyectos indexados y en los repos públicos fijados: añadían ficheros
y coste de embeddings sin lógica de producto (solo nestjs metía 706 ficheros de `sample/` y 518 de
`integration/`). Si un proyecto guarda código real ahí, quita el patrón en `[pack] ignore_remove`;
son defaults, no bloqueos. Los docs de negocio y las migraciones SQL siguen incluidos porque
contienen reglas y esquema.

**Reinstalar o actualizar es seguro.** Con una instalación existente, `install.sh` reutiliza el venv,
actualiza dependencias y la CLI, y **no toca** tu configuración, tus claves ni tu índice (base
vectorial, hashes, cachés). `novus-rag init` pregunta antes de reconfigurar (Enter = no); si dices que
sí, parte de tu configuración actual (Enter conserva cada valor, lo no preguntado se mantiene y guarda
una copia `.bak`) y avisa si cambiar de embeddings te llevaría a otra base.

## Proveedores de LLM y embeddings

Todo esto va en `~/.novus-rag/config.toml` (`[llm]` y `[embeddings]`), que escribe el asistente; las
secciones antiguas `[workflow]` y `[executors]` se ignoran si están presentes. Las variables de entorno siguen funcionando y ganan al fichero, así que no dejes exports
legacy de `NOVUS_LLM_*` en el rc del shell: pisan `config.toml`. Pon la cadena en `[llm]` y las
claves en `~/.novus-rag/.env` (permisos 600).

`novus-rag init` pregunta qué usas y escribe la configuración adecuada:

```
¿Qué usas para los modelos?
  1) OpenCode (por defecto)
  2) OpenRouter (clave API)
  3) Claude (suscripción vía Clauxy/FCC, o clave API)
  4) OpenAI / Codex (suscripción vía Clauxy/FCC, o clave API)
  5) Otro endpoint (URL)
```

| Perfil | LLM para indexar | Embeddings (tú eliges) |
|---|---|---|
| OpenCode | solo de pago: `hy4-flash` → `deepseek-v4.1-flash`, directo con tus claves | **OpenCode Gemini 3072d (por defecto)**, `nomic-embed-text` local o `text-embedding-3-small` por OpenRouter |
| OpenRouter | un modelo de su catálogo | OpenCode Gemini 3072d (con key de OpenCode), `nomic-embed-text` local o `text-embedding-3-small` por OpenRouter |
| Claude | `claude-haiku-5-5` por tu endpoint local (Clauxy, FCC…) o la API de Anthropic | OpenCode Gemini 3072d (con key de OpenCode), `nomic-embed-text` local o `text-embedding-3-small` por OpenRouter |
| OpenAI / Codex | `gpt-6-luna` por tu endpoint local o la API de OpenAI | OpenCode Gemini 3072d (con key de OpenCode), `nomic-embed-text` local o `text-embedding-3-small` de OpenAI con la misma clave |
| Otro endpoint | lo que sirva esa URL | OpenCode Gemini 3072d (con key de OpenCode), `nomic-embed-text` local o `text-embedding-3-small` por OpenRouter |

OpenCode tiene una capa de bajo coste (un solo cubo compartido para las claves API del RAG) y modelos Go de pago; OpenRouter, Claude y OpenAI se facturan por token o cuota del plan. Los `$0` del benchmark vienen de la capa de bajo coste; los embeddings locales son gratis.

### Cliente MCP vs proveedores de Novus Rag

Novus Rag es un servidor MCP: Claude Desktop, Cursor, Antigravity, OpenCode o cualquier otro cliente
MCP es solo quien llama. El modelo del cliente **no** paga el summarizer ni los embeddings de
Novus Rag; son dos proveedores independientes que se configuran en `[llm]` y `[embeddings]`.

| Montaje | LLM del summarizer | Embeddings |
|---|---|---|
| **Recomendado todo-en-uno** | OpenCode | **OpenCode Gemini 3072d** |
| Claude/Cursor + OpenRouter | OpenRouter (tus IDs de modelo) | `text-embedding-3-small` por OpenRouter, o nomic local |
| Claude/Cursor sin embeddings en la nube | OpenRouter u otra key de LLM | `nomic-embed-text` gratis en Ollama (768d) |
| Key de OpenAI | OpenAI/Codex | `text-embedding-3-small` con la misma key de OpenAI |

Así que un usuario solo de Claude necesita igualmente una key para el summarizer (OpenRouter u
otro proveedor) y un proveedor de embeddings (nomic local o una key de embeddings). El paquete
OpenCode es la referencia porque cubre las dos cosas con una sola cuenta; no es un requisito del
cliente MCP.

Si traes tu propia key de OpenRouter, el asistente pone por defecto el summarizer
`z-ai/glm-5.3-flash` y los embeddings `openai/text-embedding-3-small`; puedes escribir cualquier
otro ID de modelo de OpenRouter. El cliente (Claude, Cursor, Antigravity…) solo cambia cómo se
lanza Novus Rag, no qué proveedores usa.

Una instalación nueva no tiene nada que reindexar; solo cambiar el modelo de embeddings de un
índice existente obliga a reindexar, porque cada modelo tiene su propia base vectorial.

**Una URL para cualquier cosa.** Con un endpoint local (Clauxy, FCC, LiteLLM, Ollama…) el RAG solo
necesita su URL y el formato que habla: `[llm] base_url = "http://127.0.0.1:4000"` y
`api = "anthropic"` u `"openai"`. Lo que haya detrás (una suscripción, OpenRouter, OpenCode, una
clave) es cosa del endpoint; si ya salta entre modelos, el RAG no necesita su propia cadena. Pasar el
token de una suscripción por un proxy, y sobre todo juntar varias cuentas, puede chocar con los
términos de servicio del proveedor: es decisión tuya, nunca algo por defecto.

**Endpoints locales de referencia.** Dos proxies de código abierto que le dan al RAG (y a tus
agentes) una sola URL delante de tus modelos:

| Proyecto | Qué hace | Habla |
|---|---|---|
| [Clauxy](https://github.com/JSNavas/clauxy) | Junta una o varias **suscripciones de Claude** detrás de una URL y pasa a la siguiente cuenta cuando una se queda sin cuota. Su tráfico solo sale por una **ruta VPN verificada o un proxy configurado** (HTTP CONNECT o SOCKS5), sin modo directo desprotegido: **si se cae la VPN o el proxy, no envía nada a Claude** en vez de pasar a tu conexión directa | Anthropic (Messages) |
| [free-claude-code (FCC)](https://github.com/alishahryar1/free-claude-code) | Un endpoint local delante de ~60 proveedores (OpenRouter, OpenCode Go, DeepSeek, modelos locales, una suscripción de ChatGPT…) con respaldo de modelos y claves; además asigna los niveles opus/sonnet/haiku de Claude Code a cualquier modelo | Anthropic, OpenAI, Gemini |

Apunta `[llm] base_url` a cualquiera de los dos (Clauxy por defecto en `http://127.0.0.1:4000`, FCC
en `http://127.0.0.1:8082`) y pon en `api` el formato que uses. Son proyectos independientes: lee
sus docs y sus términos antes de pasar una suscripción por ellos.

**Clauxy no necesita clave en el RAG.** Normalmente cada petición lleva una credencial que le dice
al proveedor quién eres. Con Clauxy en medio, la credencial que manda tu herramienta se descarta:
Clauxy elige una de *tus* cuentas que todavía tenga cuota y pone en la petición el token de esa
cuenta antes de enviarla a Claude. Esos tokens salen de iniciar sesión en cada cuenta con
`clauxy add`. Así que, cuando el asistente pida la clave del endpoint, pulsa Enter. Si alguna
herramienta no arranca sin una clave, vale cualquier texto (`placeholder`): Clauxy la descarta
igualmente. Tus credenciales reales viven solo dentro de Clauxy, nunca en los ficheros del RAG.

**Delegación y límites.** El MCP y la skill NOVUS no orquestan ni delegan trabajo, y no imponen
límites operativos: los límites operativos 15/5/2 y la delegación pertenecen al cliente o a T3. El
asistente no escribe ninguna sección `[executors]`; las secciones antiguas `[workflow]` y
`[executors]` se ignoran sin reescribirse automáticamente, con un aviso visible.

**Llamadas a la vez.** Un servidor del RAG atiende a todos los agentes de su cliente, así que pueden
llegar varias llamadas a la vez. Solo si un cliente se cuelga con respuestas rápidas, bájalo:

```toml
[server]
max_concurrent = 1        # o NOVUS_MAX_CONCURRENT
cache_hit_pause_ms = 800   # pausa antes de las respuestas en caché; 0 por defecto
```

### Tus propias comprobaciones de la revisión

`review_change` y el pre-commit corren todas las comprobaciones por defecto (`novus-rag review-checks`
las lista, activas o no). Cualquier capa quita alguna o añade las suyas: tu `~/.novus-rag/config.toml`,
el workspace de la empresa o el `.novus-rag.toml` de un proyecto. Las listas se suman entre capas.

```toml
[review]
disable = ["idor", "hardcoded-localhost"]   # nombres de `novus-rag review-checks`
mode = "warn"                                # solo en un proyecto: avisar en vez de bloquear

[[review.rules]]
id = "no-moment"
pattern = "from ['\"]moment['\"]"
message = "usamos date-fns, no moment"
level = "block"                              # o "warn" (por defecto)
files = "src/*"                              # glob opcional
```

`novus-rag init` pregunta qué comprobaciones quitar; Enter las deja todas.

### Por defecto: OpenCode + embeddings locales

El RAG llama a OpenCode directamente con tus claves `OPENCODE_API_KEY_N`, y los embeddings corren en
local con Ollama. No hace falta clave de OpenRouter. **De dónde salen las claves:** en OpenCode,
**Settings → Account → Personal API keys** — ahí se crea una clave por cada cuenta que tengas; ese
valor es el que va en `~/.novus-rag/.env`:

```bash
# ~/.novus-rag/.env — tantas cuentas como tengas; el número es el orden de respaldo
OPENCODE_API_KEY_1=...
OPENCODE_API_KEY_2=...
```

```toml
# ~/.novus-rag/config.toml
[llm]
provider = "opencode"
# La cadena propia del RAG es solo de pago y tiene exactamente dos modelos.
model = "opencode-go/hy4-flash"
fallback_models = ["opencode-go/deepseek-v4.1-flash"]

[embeddings]
provider = "opencode"    # OpenCode Gemini 3072d (por defecto)
# provider = "nomic-local"   # gratis/offline: Ollama + nomic-embed-text 768d
# provider = "openrouter"    # text-embedding-3-small 1536d

[mcp]
# query_timeout = 600   # plazo OPCIONAL; si no está, el modelo no tiene plazo
# stale_policy = "warn"    # warn: responde desde el commit indexado con aviso; refuse: no responde
# exploration_budget = 12 # llamadas a search_novus_knowledge por proceso MCP; 0 desactiva el tope
```

### Embeddings locales (sin cuota de OpenCode)

Los embeddings pueden correr en tu máquina con Ollama en vez del endpoint de
OpenCode (Gemini). Con `bge-m3` el índice es totalmente local y no gasta cuota de
OpenCode:

```bash
ollama pull bge-m3             # 1024d, ~1.2 GB
ollama pull nomic-embed-text   # 768d, ~274 MB (alternativa más ligera)
novus-rag config set embeddings.provider nomic-local
novus-rag config set embeddings.model bge-m3
novus-rag config set embeddings.dim 1024
```

Medido sobre un conjunto auditado de 50 preguntas, `bge-m3` recupera mejor que
`nomic-embed-text`: hit@5 0.80 vs 0.54, recall@5 0.631 vs 0.396 y MRR 0.623 vs
0.461. Indexar un proyecto de 3.265 chunks tardó 1.212 s con `bge-m3` en Ollama y
852 s con el endpoint alojado de Gemini (~42 % más lento), sin gastar cuota de
OpenCode. Cambiar el modelo de embeddings obliga a reindexar: cada modelo tiene
su propio directorio de índice y los vectores no son intercambiables.

No se impone ningún presupuesto de tiempo a la respuesta del modelo. Si quieres uno, define
`query_timeout` arriba o `primary_timeout` bajo `[llm]`; ambos son opcionales y respetan
`NOVUS_RAG_QUERY_TIMEOUT` / `NOVUS_LLM_PRIMARY_TIMEOUT` en el entorno. Los límites del proveedor
y del cliente están en `docs-es/TIMEOUTS.md`.

`stale_policy` decide qué pasa cuando la rama indexada se movió: `warn` (por defecto) responde
desde el commit indexado y muestra ambos commits; `refuse` mantiene el comportamiento anterior
de no responder. `exploration_budget` limita `search_novus_knowledge` por proceso MCP
(`NOVUS_EXPLORATION_BUDGET`, `0` lo desactiva); `analyze_implementation_task`, `analyze_feature`,
`review_change` y el modo literal nunca se limitan.

Los mismos valores como variables de entorno (mandan sobre el fichero): `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_BASE_URL`, `NOVUS_EMBED_DIM` y `NOVUS_EMBED_API_KEY` (para Ollama local vale cualquier
texto como clave; `ollama` es la convención).

Dos ajustes de fail-fast: `NOVUS_LLM_TIMEOUT_COOLDOWN` (segundos que un modelo que no respondió
queda en pausa, 120 por defecto; aplica aunque el presupuesto de quien llama sea menor) y
`NOVUS_PLAN_PREFLIGHT=0` para desactivar la comprobación de plan existente en
`analyze_implementation_task`.

**Modelos de bajo coste y Go.** Los que terminan en `-free` (`opencode/deepseek-v4.1-flash-free`,
`opencode/hy4-flash-free`, `opencode/seaglass-alpha-free`…) son la capa de bajo coste; `opencode-go/…` es
OpenCode Go. No están en la misma ruta: los `*-free` responden en `/zen/v1` y los Go en `/zen/go/v1`,
con las **mismas** `OPENCODE_API_KEY_N`. `llm.py` enruta cada modelo a su ruta solo.

**Hay dos cubos free distintos.** Para las claves API del RAG, la cuota free es un único cubo
compartido por todas las claves de la máquina: rotar claves o listar varios modelos free no da cuota
extra, y por eso la cadena histórica usaba **un modelo free y después los de pago**. El default actual
es solo de pago (`hy4-flash` → `deepseek-v4.1-flash`); al primer
`FreeUsageLimitError` el RAG pausa todas las entradas free 1 h y salta directo al respaldo de pago.
Las sesiones OAuth del cliente son otra cosa: cada cuenta tiene su propia cuota free y un cliente
como T3 puede hacer handoff a la siguiente cuenta cuando una se agota. El RAG no ve ese cubo.

La cadena de pago sigue siendo modelo × cuenta (hy4-flash en la cuenta 1 → cuenta 2 → … → deepseek
en la cuenta 1…), y eso sí ayuda cuando cada cuenta tiene su propio plan Go. Un `429
rate_limit_error` es solo el límite de peticiones por minuto, no cuota agotada. Si fallan todas las
opciones, el error dice por qué, cuenta por cuenta.

**Fijar una cuenta para todo (sin cambio automático).** Por defecto el RAG rota modelo × cuenta.
Si quieres que embeddings *y* LLM usen la misma cuenta y nunca cambien a otra, fíjala:

```bash
novus-rag config set accounts.mode pinned
novus-rag config set accounts.account 3      # la cuenta que elijas
# o, para un proceso: NOVUS_ACCOUNT=3 novus-rag ask "..."
```

```toml
# ~/.novus-rag/config.toml
[accounts]
mode = "pinned"     # "auto" (por defecto) rota cuando se agota una cuenta
account = 3
```

En modo `pinned`, cada llamada al proveedor usa esa clave; si la cuenta se agota, el RAG lo dice
en vez de cambiar silenciosamente a otra. La cuenta elegida necesita cuota para el modelo de chat
y para el de embeddings: gana incluso sobre un `NOVUS_EMBED_API_KEY` explícito. En modo `auto`,
el LLM y los embeddings prueban las cuentas en orden numérico siguiendo la cadena configurada (ambas
son solo de pago); si una cuenta falla por cuota, ambos pasan a la siguiente. `NOVUS_ACCOUNT_MODE` / `NOVUS_ACCOUNT`
sobrescriben el archivo para una sola ejecución.

**OAuth no es transferible.** El cliente de OpenCode (tu chat y sus subagentes) entra con OAuth y
tiene su propio cubo: puede seguir respondiendo mientras las claves API están a 429. El RAG no puede
usarlo; su credencial es `OPENCODE_API_KEY_N`. Los subagentes que lanza un planificador sí van
por el cliente, pero su cadena también es solo de pago (`hy4-flash` → `deepseek-v4.1-flash`).

### OpenRouter (de pago)

Una clave (`NOVUS_OPENROUTER_KEY`) cubre embeddings (`openai/text-embedding-3-small`, 1536d) y chat.
Se saca en [openrouter.ai/keys](https://openrouter.ai/keys). Elige "OpenRouter" en el asistente
(escribe `provider = "openrouter"`, para que el default de OpenCode no lo intercepte), o ponlo a mano en
`[llm]`. El modelo del summarizer se fija con `[llm] summarizer_model` (o
`NOVUS_SUMMARIZER_MODEL`); después, `novus-rag restart`.

> ⚠️ **Por qué `NOVUS_OPENROUTER_KEY` y no `OPENROUTER_API_KEY`.** `OPENROUTER_API_KEY` es un nombre
> muy común: muchos proyectos lo exportan, a veces apuntando a **otro proveedor** compatible con el
> SDK de OpenAI. Si pasa, el indexador manda un token que OpenRouter no reconoce y **todas** las
> llamadas mueren con `401 - Missing Authentication header`. Novus Rag lee su propia variable y solo usa
> la común si la suya no existe. El valor debe ser una clave real de OpenRouter (empieza por
> `sk-or-v1-`).

### Cualquier endpoint (formato Anthropic u OpenAI)

`[llm] base_url` (o `NOVUS_LLM_BASE_URL`) manda todo el chat a ese endpoint. `[llm] api` (o
`NOVUS_LLM_API`) dice qué formato habla: `"anthropic"` (por defecto: API de mensajes, p. ej. Clauxy, FCC o
un proxy de Anthropic) u `"openai"` (Chat Completions: OpenRouter, la API de OpenAI, Ollama, LiteLLM,
FCC). `NOVUS_LLM_API_KEY` si el endpoint la pide, `[llm] model` para el modelo.

### Cuando el LLM no responde

- **Sin respaldo silencioso a un proveedor de pago.** Un fallo es un error que dice qué endpoint
  falló y por qué (conexión, timeout, 5xx, 401/403, 429).
- **El MCP sigue respondiendo.** El triage puntúa sin guardar en caché y el summarizer devuelve un
  aviso en lugar de una sección.
- **El indexado no te deja peor.** Si demasiados ficheros se quedan sin resumen, se conserva el
  índice anterior y el sync lo dice; esos ficheros se reintentan en el siguiente `novus-rag update`.
- **Thinking apagado.** Todo lo que el RAG pide al LLM es transcribir, puntuar o reformular. `llm.py`
  apaga el thinking (o baja el esfuerzo donde no se puede apagar), porque con el thinking encendido los
  tokens de razonamiento se comían el presupuesto y las llamadas pequeñas volvían vacías.

## Qué se instala y para qué

| Paquete | Instalación | Para qué sirve |
|---|---|---|
| **`lancedb`** | `requirements.txt` | Base vectorial local (Apache Arrow). Cada modelo de embeddings tiene la suya (`~/.novus_rag_db_nomic-embed-text`, `~/.novus_rag_db`). Búsqueda vectorial + full-text en la misma consulta. |
| **`openai`**, **`anthropic`** (SDKs) | `requirements.txt` | Clientes HTTP async para OpenRouter, Ollama (compatible con OpenAI) y endpoints compatibles con Anthropic. |
| **`mcp` + `fastmcp`** | `requirements.txt` | Servidor Model Context Protocol sobre stdio. |
| **`tree-sitter==0.27.0`** + **`tree-sitter-language-pack==1.28.0`** | `requirements.txt` | Parser AST multilenguaje (gramáticas modulares). El paquete parser soporta Python 3.11–3.13; Novus Rag corre en 3.12–3.15. |
| **packer nativo** | (incluido en Python) | Empaqueta los ficheros del proyecto en memoria (sin Node ni XML). Reemplaza a repomix; `test_repomix_contract.py` se mantiene como oráculo mientras sea posible. |
| **`graphify`** (opcional) | `install.sh` lo deja en `~/.novus-rag/.graphify-venv/` (o `uv tool install graphifyy` / `pipx install graphifyy`) | Extrae el grafo de dependencias a `graph.json` desde el AST local (sin claves). De ahí salen las comunidades Louvain de los chunks `architecture`. Va en su propio venv porque necesita un tree-sitter más nuevo; por eso no es dependencia PyPI de `novus-rag`: sin él el índice sigue respondiendo y `doctor` muestra un aviso (no un fallo). |
| **`ruff`** | `brew install ruff` / `pipx install ruff` | Verificador de Python que ejecuta `review_change` (si falta, usa `mypy`). Global, se resuelve por el PATH. |
| **`engram`** (opcional, MCP aparte) | Ver [ENGRAM.md](ENGRAM.md) | Memoria entre sesiones. No forma parte de este repo. |

> ℹ️ Las gramáticas de tree-sitter son ahora modulares (`tree-sitter-language-pack`); el extractor mantiene paridad con el conjunto anterior fijado. No mezcles el paquete legacy `tree-sitter-languages` con el nuevo.

## Registro del MCP

`novus-rag mcp-config <cliente>` imprime el registro exacto para tu máquina (con tus rutas ya
puestas). Clientes: `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`,
`claude-desktop`, `pi`. **No** hace falta incrustar variables de entorno: el MCP lee
`~/.novus-rag/config.toml` y `~/.novus-rag/.env` por su cuenta, aunque el cliente se abra desde el Dock sin
shell. Las variables `NOVUS_*` en un registro siguen funcionando y ganan al fichero.

En clientes compatibles (`codex`, `claude`, `opencode`), `mcp-config` instala la skill preferente
`novus-rag` por defecto en la ruta exacta del cliente sin sobrescribir personalizaciones ni
modificar tus flujos; `--no-skill` la omite y guarda esa preferencia. Una skill previa con contenido
distinto nunca se sobrescribe: `novus-rag skill install --to <destino>` exporta la copia exacta a una
carpeta de destino nueva. La skill viene de una fuente única versionada en inglés para la skill, el brief
`client-brief.md`, las instrucciones, las descripciones MCP y `novus_rag_contract` por sección
cuando falte o esté desfasada; `novus_rag_contract()` sin argumentos devuelve el overview y
`section='all'` el manual completo. Las guías humanas siguen en ES/EN y los mensajes a la persona
usuaria en su idioma, y la fuente operativa única evita cargar traducciones duplicadas. Los
clientes sin skills usan `novus_rag_contract()` como respaldo; una versión desfasada entre
skill, manual y contrato se avisa como obsoleta.

La instalación de la skill nunca se ejecuta en un postinstall ni al arrancar el MCP, y nunca edita
`AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones personalizadas de clientes ni tu skill
personal.

**Usa `novus-rag mcp-config <cliente>`** y deja que imprima el intérprete y la ruta del servidor exactos para tu instalación. Los ejemplos manuales `PY`/`SRV` de abajo son para un clon del repo (`install.sh`); con `uv tool install` / `uvx` no hay checkout ni venv local: uv guarda el entorno en `~/.local/share/uv/tools/novus-rag/`. El empaquetador nativo es el de por defecto; Repomix es opcional.

### Claude Code

```bash
claude mcp add novus-rag --scope user -- PY -u SRV
```

Para no aprobar cada llamada, permite las tools en `~/.claude/settings.json` → `permissions.allow`
(`mcp__novus-rag__analyze_implementation_task`, `mcp__novus-rag__review_change`,
`mcp__novus-rag__remember`, `mcp__novus-rag__project_memory`, …).

### Codex — `~/.codex/config.toml`

```toml
[mcp_servers.novus-rag]
command = "PY"
args = ["-u", "SRV"]
```

### OpenCode (v2)

```bash
opencode mcp add --global novus-rag -- PY -u SRV
```

Escribe `~/.config/opencode/opencode.json` con el servidor dentro de `mcp.servers`:

```json
{ "mcp": { "servers": { "novus-rag": { "type": "local", "command": ["PY", "-u", "SRV"] } } } }
```

OpenCode solo arranca sus servidores MCP al iniciar su servicio: reinícialo después de añadirlo y
tras actualizar Novus Rag (`novus-rag restart` para los servidores, pero OpenCode no los relanza
hasta reiniciar su servicio).

### Cursor, Antigravity, Gemini CLI, Claude Desktop, Pi

Comparten la forma `mcpServers`; solo cambia el fichero:

| Cliente | Fichero |
|---|---|
| Cursor | `~/.cursor/mcp.json` |
| Antigravity | `~/.gemini/antigravity/mcp_config.json` (MCP → Manage → View raw config) |
| Gemini CLI | `~/.gemini/settings.json` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Pi | `~/.pi/agent/mcp.json` |

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

[Gentle Shell](https://github.com/Gentleman-Programming/gentle-shell#readme) lee la misma forma `mcpServers` desde su propio fichero, `~/.gentle-shell/agent/mcp.json` por defecto, o `~/.pi/agent/mcp.json` si se lanzó con `--link`. Ejecuta `novus-rag mcp-config pi` para imprimir la entrada. Después añade solo la clave `novus-rag` dentro del objeto `mcpServers` que ya existe, junto a los servidores que ya tengas. No reemplaces el fichero. Reinicia Gentle Shell y comprueba que aparecen las herramientas de novus-rag. El Engram propio de Novus Rag está apagado por defecto, así que el Engram que ya uses en Gentle Shell se queda tal cual. El registro de arriba sale de la documentación de Gentle Shell y no se ha ejecutado de punta a punta aquí.

### Cualquier otro cliente compatible con MCP

Cualquier cliente que soporte MCP por stdio puede usar el RAG: añade una entrada `novus-rag` a su
configuración `mcpServers` con el intérprete y la ruta del servidor que resuelve
`novus-rag mcp-config`. La entrada tiene la misma forma que el JSON de arriba; solo cambia el fichero
del cliente.

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

### Varias cuentas del mismo agente

Dos cuentas de un agente (dos cuentas de OpenCode, dos perfiles de Claude o de Codex) suelen
correr con **otro `HOME`** o carpeta de config, por ejemplo la que ya use tu segunda cuenta
(`<account-config-dir>`). De ahí salen dos cosas:

1. **Cada cuenta tiene su propio config**: registra el MCP en cada cuenta, dentro del `HOME` de esa
   cuenta (en OpenCode: `HOME=<ese home> opencode mcp add --global …`).
2. **El servidor tiene que ver tu `HOME` real**: si no, busca `~/.novus`, tu índice y Engram dentro
   de la carpeta de la cuenta y no encuentra nada. Pasa `HOME=$HOME` en el entorno del
   servidor. `novus-rag mcp-config <cliente> --home <ese home>` lo imprime ya puesto:

```bash
novus-rag mcp-config opencode --home <account-config-dir>
# opencode mcp add --global --env HOME=$HOME novus-rag -- PY -u SRV
```

Así todas las cuentas comparten un solo índice y una sola memoria del proyecto.

### Engram (opt-in)

La memoria del proyecto está desactivada por defecto (`[memory] enabled = false`): mientras está
desactivada hay acceso cero a Engram (sin lectura, escritura, subproceso, binario ni SQLite),
`remember`, `forget` y `project_memory` devuelven un aviso y los hooks de memoria no hacen nada.
Actívala explícitamente con `[memory] enabled = true`; los datos antiguos quedan intactos y el
reindexado es independiente. Su estado se ve en `novus-rag status` y `novus-rag doctor`.

Activada, puedes decidir usar la memoria del proyecto con `remember`, `forget` y
`project_memory`; usar memoria es voluntario y solo explícito, así que **no hace falta el MCP de
Engram**: solo el binario `engram`.
`novus-rag init` pregunta si activar la memoria (desactivada por defecto en una instalación nueva;
Enter conserva un `[memory] enabled = true` existente y responder que no la apaga); cuando la memoria
está activada y falta `engram`, `extras` pregunta aparte si instalarlo (por defecto No) y solo
entonces usa Homebrew o Go. Registra el MCP propio de Engram solo si además quieres sus
herramientas de memoria genéricas.

> **Por qué `-u`**: `stdout`/`stderr` sin buffer. Sin él, Python acumula las respuestas largas y el
> cliente muestra `MCP error -32000: Connection closed`.

> **Tras cambiar de proveedor o modelo**, un cliente ya abierto conserva el proceso viejo en memoria:
> `novus-rag restart` lo detiene y cada cliente relanza el suyo en la siguiente consulta.

## Verificación tras instalar

```bash
# 1. Configuración efectiva, herramientas y dónde están las claves
novus-rag status

# 2. Tests (no necesitan claves ni índice; desde un checkout con los extras dev)
novus-rag eval

# 3. ¿Están los verificadores de review_change? (su ausencia es SILENCIOSA)
which ruff || which mypy || echo "⚠️ sin ruff/mypy: los .py pasan review_change sin analizarse"
which tsc  || echo "ℹ️ sin tsc global: se usa el del proyecto (node_modules/.bin)"

# 4. Indexar un proyecto real
cd /tu-proyecto && novus-rag sync
# Debe terminar con: 💎 ESTRUCTURA CONSOLIDADA: ...
```

`eval` se ejecuta desde un checkout con los extras dev (`uv sync --extra dev` o
`pip install -e '.[dev]'`): pytest y `test/` no se incluyen en el wheel. Desde un wheel imprime ese
diagnóstico y termina, en lugar de mostrar un traceback.

### Problemas comunes

#### `Falta configurar: LLM` al ejecutar `sync`

No hay un proveedor de LLM o de embeddings utilizable. Ejecuta `novus-rag init`, o mira con
`novus-rag status` dónde está el fichero de claves.

#### Fallan los embeddings con la configuración local

Ollama no está corriendo o falta el modelo: `ollama serve` y `ollama pull nomic-embed-text`.

#### `401 - Missing Authentication header` en cada fichero (OpenRouter)

Siempre es un problema de clave, no de OpenRouter caído:

```bash
# a) ¿Qué clave ve realmente el indexador?
printenv NOVUS_OPENROUTER_KEY OPENROUTER_API_KEY | cut -c1-12
# Debe empezar por 'sk-or-v1-'. Si ves 'nvapi-', 'gsk_' o 'sk-proj-',
# la variable apunta a otro proveedor: define NOVUS_OPENROUTER_KEY.

# b) ¿La clave sigue viva y con crédito?
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $NOVUS_OPENROUTER_KEY"
```

Tras cambiar la clave, `novus-rag restart`.

#### `404 - Provider returned error` / `Model not exist` (OpenRouter)

No es la clave ni el modelo: **ese proveedor concreto** dejó de servir el modelo. La lista de
proveedores se envía como **preferencia**, así que OpenRouter pasa al siguiente que lo sirva. Para ver
quién lo sirve hoy:

```bash
curl -s https://openrouter.ai/api/v1/models/<modelo>/endpoints | jq -r '.data.endpoints[].provider_name'
```

#### Faltan comunidades del grafo o convenciones tras un clon limpio

`--graph-only` solo lee `graph.json` en la raíz del proyecto o en `graphify-out/graph.json`. Si graphify lo escribió en `src/graphify-out/`, cópialo a la raíz antes de indexar. Una corrida puede terminar con código 0 aunque falten comunidades o convenciones; revisa el estado por pilar, no solo el código de salida.

Si la fase de convenciones devuelve una respuesta vacía, reintenta solo esa fase con un modelo que responda, por ejemplo `NOVUS_LLM_MODEL=opencode-go/deepseek-v4.1-flash python -m index_project --conventions-only`. No reindexes el proyecto entero por esto.

## Compatibilidad

- **Python** 3.12–3.15 (gestionado automáticamente por `uv`; no se requiere Python del sistema) · **SO**: macOS (validado en Apple Silicon), Linux
- **Embeddings**: OpenCode Gemini 3072d (por defecto), `nomic-embed-text` (768d, Ollama
  gratis/offline) u `openai/text-embedding-3-small` (1536d, OpenRouter)
- **LLM**: OpenCode (`hy4-flash` → `deepseek-v4.1-flash`, ambos de pago), OpenRouter o cualquier endpoint compatible
  con Anthropic
- **tree-sitter**: `0.27.0` + `tree-sitter-language-pack` `1.28.0` (modular; el paquete parser soporta Python 3.11-3.13, Novus Rag corre en 3.12-3.15)

### Índice compartido e indexación progresiva

Novus Rag resuelve su directorio de datos por defecto desde la cuenta del sistema operativo. Los distintos homes de los procesos cliente comparten la configuración, las credenciales y el índice del usuario. Usa `novus-rag status` o `novus-rag doctor` para verificar el home de Novus Rag y la ruta efectiva de la base. Status muestra además el snapshot y la cobertura por capa. Para pruebas aisladas, usa rutas explícitas `NOVUS_HOME`, `NOVUS_RAG_DB` y `NOVUS_RAG_HASHES`. Novus Rag usa el directorio de Engram de la cuenta salvo que `ENGRAM_DATA_DIR` o `NOVUS_ENGRAM_DB` seleccionen otro.

La continuación publica los embeddings del código antes de pedir los resúmenes. `NOVUS_INTENT_WORKERS` limita cuántos archivos se enriquecen a la vez (16 con OpenCode, 8 con otros proveedores). El límite HTTP `NOVUS_OPENCODE_MAX_PARALLEL` vale 8 y es independiente del número de workers. `NOVUS_INTENT_TIMEOUT` fija el plazo por resumen: 120 segundos con OpenCode y 45 con otros proveedores. Deja margen al proveedor y al fallback sin reducir workers ni truncar el resumen. `NOVUS_CONVENTIONS_TIMEOUT` fija el presupuesto independiente de convenciones: 180 segundos con OpenCode y 90 con otros proveedores.

Para un índice suite-first que publica estructura, vectores de código y grafo
sin resúmenes por archivo, define `NOVUS_SKIP_INTENT=1`. Combínalo con
`NOVUS_SKIP_CONVENTIONS=1` cuando no necesites la fase de convenciones. Un
`--llm-continuation` posterior enriquece los archivos pendientes.

Define `NOVUS_QUERY_GLOSSARY=1` para expandir términos de negocio en español
al vocabulario inglés/código durante `ask` (por ejemplo, coseguro → coinsurance).
La expansión es determinista y no llama al LLM.

`NOVUS_INTENT_INCLUDE` apunta a un fichero de texto con una ruta o glob por
línea; solo esos archivos reciben resúmenes. Úsalo para mantener la capa
semántica en los archivos de alto valor mientras el resto queda estructural.

Controles de ejecución de embeddings: `NOVUS_EMBED_BATCH_SIZE` (50), `NOVUS_EMBED_BATCH_TIMEOUT` (0,30 s), `NOVUS_EMBED_MAX_PARALLEL_BATCHES` (8), `NOVUS_EMBED_TIMEOUT` (60 s), `NOVUS_EMBED_CACHE` (fichero de caché), `NOVUS_EMBED_SESSION` (cabecera de sesión de OpenCode) y `NOVUS_EMBED_NOMIC_URL` (URL local de Ollama).

`NOVUS_MCP_LOG` selecciona el log del MCP (por defecto `~/.novus_mcp.log`). La demo lo redirige a su directorio de datos y copia la configuración del workspace seleccionado con permisos 600.

`NOVUS_SUMMARIZER_CACHE` selecciona el fichero de caché del resumidor de consultas (por defecto `~/.novus_summarizer_cache.json`). La demo aislada configura esta ruta junto con su índice y caché de embeddings propios.


La fusión híbrida da 2x a los registros `code`/`contract` cuando la consulta trae un verbo
HTTP o una ruta (`/`); las preguntas de negocio mantienen pesos iguales. Define
`NOVUS_RRF_CODE_WEIGHT` para cambiar el boost (1 restaura la fusión anterior).

Cuando la pregunta nombra un verbo HTTP y una ruta (`GET /payments/invoices`),
`novus_routes.py` busca esa ruta en el contrato `ROUTES:` que ya está en el
índice y pone primero el controlador destino. Entiende contratos de Laravel
(`Route -> Class.method`) y de NestJS (`@Get(...)`), normaliza placeholders
(`{id}` y `:id` -> `*`) y el prefijo opcional `/api`; si la ruta no está en el
mapa, no hace nada. Define `NOVUS_ROUTE_RESOLVE=0` para desactivarlo. Sin LLM y
sin cuota.

Los resúmenes pesan 2x en la fusión RRF (`NOVUS_RRF_SUMMARY_WEIGHT`, por
defecto 2; 1 restaura el peso igual). Cada contribución de recuperación suma
`1/(60 + rank)`: con `rephrase=False` una pregunta fusiona texto completo y
vectorial, así que una fila puede reunir como máximo `2/61`; con
`rephrase=True` la pregunta reformulada añade hasta dos contribuciones más
(`4/61`). Con 2x, un resumen hallado por una sola contribución no supera a código
o contrato hallado por ambos recuperadores de una pregunta. Un peso mayor sí
invirtió ese acuerdo en el benchmark hermético (sin rutas, `rephrase=False`).
Los resúmenes siguen explicando en lenguaje de negocio qué hace un archivo. Hay
un boost aditivo pequeño por identificador (`NOVUS_PATH_BOOST`, por defecto
0,03) que premia los archivos
cuyo nombre repite la acción/sustantivo de la pregunta (`StoreComment`,
`DownloadPaymentFile`, `RecordBalance`), manda los verbos de escritura a
`CommandHandler` y las preguntas de listar a `GetAll`/`List`/`Index`. No es un
reranker: solo ajusta el orden RRF y está acotado. La instrucción literal
`file:line` se elimina antes de tokenizar, para que no dé una coincidencia extra
a archivos tipo `order-lines`; los términos reales `file`/`line` de dominio,
alias o ruta siguen contando. Define `NOVUS_PATH_BOOST=0` para desactivarlo.

Un proyecto puede añadir su propio glosario en
`~/.novus-rag/glossary/<proyecto>.json` con `{"español": "términos código"}`.
Se fusiona sobre los términos base y lo usa `ask` cuando
`NOVUS_QUERY_GLOSSARY=1`; se lee bajo demanda y se cachea, sin llamar al LLM.
El código se asume en inglés, así que el glosario generado traduce los términos
españoles de la pregunta a los identificadores ingleses que el proyecto usa de
verdad (por ejemplo `retiros -> withdrawal`), aunque la palabra española no
aparezca en el código. La expansión se omite en preguntas de ruta con verbo HTTP
o `/`, donde solo añade ruido. El glosario se regenera desde identificadores y rutas. Cada resumen
incluye además una línea `KEYWORDS:` con términos de negocio bilingües, rutas,
validaciones, modelos y eventos.

Los embeddings de OpenCode Go usan `/zen/v1/embeddings` con el prefijo
`opencode-go/`, por ejemplo `opencode-go/gemini-embedding-2` (3072d). Define
`NOVUS_EMBED_BASE_URL=https://opencode.ai/zen/v1`, `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_DIM` y `NOVUS_EMBED_API_KEY`. La ruta `/zen/go/v1/embeddings` no
existe.

Define `NOVUS_NO_BANNER=1` para ocultar el banner ASCII (útil en logs no interactivos).

`NOVUS_EMBED_PROVIDER` selecciona un preset: `opencode` (por defecto cuando hay
una key de OpenCode; Gemini 3072d), `nomic-local` (Ollama gratis/offline) u
`openrouter`. El preset define la URL base, el modelo y la dimensión; usa
`NOVUS_EMBED_BASE_URL_OVERRIDE`, `NOVUS_EMBED_MODEL_OVERRIDE` y
`NOVUS_EMBED_DIM_OVERRIDE` para overrides avanzados. `NOVUS_EMBED_API_KEY` sigue
aplicándose. El `novus-rag init` interactivo recomienda y selecciona `provider =
"opencode"`; sin key de OpenCode en una ejecución no interactiva (incluido `init
--defaults`) escribe `provider = "nomic-local"` para que una instalación nueva
nunca arranque con un proveedor que no puede usar.

El perfil OpenCode es el perfil de calidad por defecto: Gemini 3072d, núcleo de
alta conexión (`NOVUS_CORE_TOP=250`) y 16 workers de intent. Para el perfil
rápido usa `NOVUS_CORE_TOP=220 NOVUS_INTENT_WORKERS=24`; con
`NOVUS_CORE_TOP=0` se resumen todos los archivos pendientes.

### Demo como usuario nuevo

Puedes probar Novus Rag exactamente como un usuario nuevo, sin tocar tu instalación real: su propio
venv, `NOVUS_HOME`, índice y directorio de Engram.

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db" \
       NOVUS_ENGRAM_DB="$root/engram/engram.db" ENGRAM_DATA_DIR="$root/engram"
mkdir -p "$NOVUS_HOME" "$ENGRAM_DATA_DIR"
cd /ruta/al/proyecto
"$root/venv/bin/novus-rag" init          # idioma, proveedores y claves solo para esta demo
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "¿dónde está la lógica de facturación?"
```

`init` escribe su configuración dentro de `$NOVUS_HOME`, así que tu `~/.novus-rag` real no se lee
ni se cambia. La memoria sigue desactivada por defecto (`[memory] enabled = false`), así que Engram
no se toca; con las dos variables de Engram y `[memory] enabled = true` en la config de esta demo, la
memoria vive también en el directorio de la demo.

Engram es opcional. `novus-rag init` pregunta si activar la memoria (desactivada por defecto en una
instalación nueva; Enter conserva un `[memory] enabled = true` existente y responder que no la
apaga) y, solo cuando la memoria está activada y falta el binario, `extras` pregunta aparte si
instalarlo con Homebrew o Go (por defecto No). Instálalo con `brew install gentleman-programming/tap/engram` o
`go install github.com/Gentleman-Programming/engram/cmd/engram@latest` y activa la memoria
explícitamente con `[memory] enabled = true`; sin él el RAG funciona igual. Ver [ENGRAM.md](ENGRAM.md).

Cambiar el modelo de embeddings es una nueva identidad de índice:
`nomic-embed-text` (768d), `opencode-go/gemini-embedding-2` (3072d) y
`opencode-go/text-embedding-3-small` (1536d) no comparten vectores. Novus Rag
mantiene una base separada por modelo, pero no convierte los vectores viejos:
tras cambiar de proveedor o modelo, ejecuta un `novus-rag sync` completo para
reindexar. Consulta e índice deben usar el mismo modelo y dimensión; si no, el
guard de dimensión aborta con `EmbeddingDimensionError` en vez de mezclar en
silencio. No hay fallback de embeddings en consulta: si el proveedor no
responde, reintenta o construye un índice nuevo con otro modelo; nunca cambies
de modelo en silencio. La base anterior se conserva, así que volver atrás reutiliza su índice.

## Windows (WSL2)

Windows nativo no está soportado. **WSL2 (Ubuntu)** es una opción basada en Linux que puedes probar, pero esta versión no se ha validado en WSL2. Ejecuta estos comandos dentro de Ubuntu y revisa el diagnóstico antes de usarlo con tus proyectos:

```bash
# Dentro de tu terminal Ubuntu en WSL2
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install novus-rag
novus-rag init && novus-rag doctor
```

Mantén tus repositorios dentro del sistema de archivos Linux (`~/projects/...`). Un cliente MCP del lado de Windows necesita un comando `wsl.exe` que resuelva el ejecutable Linux `novus-rag`; el registro normal para Windows del cliente no configura por sí solo ese puente.

## Dependencias de desarrollo

El paquete publicado instala solo dependencias de ejecución. Para las pruebas, crea un entorno de desarrollo desde el checkout:

```bash
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python -m pytest test
```

`pip install '.[dev]'` instala las mismas herramientas de prueba con el paquete; `uv run pytest test` usa el grupo de dependencias de desarrollo. Las dependencias nativas conservan versiones exactas; los rangos de SDK permiten actualizaciones compatibles, pero solo están probadas las versiones registradas en una validación.
