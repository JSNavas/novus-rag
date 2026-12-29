[← Volver al README](../README.es.md) · [Instalación](INSTALL.md)

# 🧠 Proveedores de LLM y embeddings

Esta página cubre los perfiles de proveedor, credenciales, modelos, cuentas y los controles que
gobiernan embeddings e indexación. Para el registro de clientes consulta [CLIENTS.md](CLIENTS.md);
para diagnóstico, [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Configuración y perfiles

Todo esto va en `~/.novus-rag/config.toml` (`[llm]` y `[embeddings]`), que escribe el asistente; las
secciones `[workflow]` y `[executors]` se ignoran si están presentes. Las variables de entorno siguen funcionando y ganan al fichero, así que no dejes exports
legacy de `NOVUS_LLM_*` en el rc del shell: pisan `config.toml`. Pon la cadena en `[llm]` y las
claves en `~/.novus-rag/.env` (permisos 600).

`novus-rag init` pregunta qué usas y escribe la configuración adecuada:

```
¿Qué usas para los modelos?
  1) OpenCode (recomendado; de pago)
  2) OpenRouter (clave API)
  3) Claude (endpoint local o clave API)
  4) OpenAI / Codex (endpoint local o clave API)
  5) Otro endpoint (URL)
Elige
```

| Perfil | LLM para indexar | Embeddings (tú eliges) |
|---|---|---|
| OpenCode | solo de pago: `hy4-flash` → `deepseek-v4.1-flash`, directo con tus claves | **OpenCode Gemini 3072d (por defecto con una clave de OpenCode)**, `nomic-embed-text` local (sin clave) o `text-embedding-3-small` por OpenRouter |
| OpenRouter | un modelo de su catálogo | OpenCode Gemini 3072d (con clave de OpenCode), `nomic-embed-text` local (sin clave) o `text-embedding-3-small` por OpenRouter |
| Claude | `claude-haiku-5-5` por un endpoint local compatible o la API de Anthropic | OpenCode Gemini 3072d (con clave de OpenCode), `nomic-embed-text` local (sin clave) o `text-embedding-3-small` por OpenRouter |
| OpenAI / Codex | `gpt-6-luna` por un endpoint local compatible o la API de OpenAI | OpenCode Gemini 3072d (con clave de OpenCode), `nomic-embed-text` local (sin clave) o `text-embedding-3-small` de OpenAI con la misma clave |
| Otro endpoint | lo que sirva esa URL | OpenCode Gemini 3072d (con clave de OpenCode), `nomic-embed-text` local (sin clave) o `text-embedding-3-small` por OpenRouter |

Los modelos OpenCode Go son de pago y usan tu cuenta de OpenCode; OpenRouter, Claude y OpenAI usan la cuenta o el plan que configures. Sin un proveedor de embeddings explícito, se usa Gemini 3072d cuando hay una clave de OpenCode configurada y `nomic-local` cuando no existe ninguna clave. Elegir embeddings locales (`nomic-local`, incluido `bge-m3`) solo mueve los embeddings a tu máquina; el LLM sigue usando el proveedor configurado.

## Cliente MCP vs proveedores de Novus Rag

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
otro proveedor) y un proveedor de embeddings (nomic local o una key de embeddings) para resúmenes y
búsqueda semántica. `novus-rag sync` necesita un LLM y embeddings; si falta alguno se detiene antes
de indexar y dice cuál es. Puedes configurarlos con `novus-rag init` y ejecutar `sync` otra vez. El paquete
OpenCode es la referencia porque cubre las dos cosas con una sola cuenta; no es un requisito del
cliente MCP.

Si traes tu propia key de OpenRouter, el asistente pone por defecto el summarizer
`z-ai/glm-5.3-flash` y los embeddings `openai/text-embedding-3-small`; puedes escribir cualquier
otro ID de modelo de OpenRouter. El cliente (Claude, Cursor, Antigravity…) solo cambia cómo se
lanza Novus Rag, no qué proveedores usa.

Una instalación nueva no tiene nada que reindexar; solo cambiar el modelo de embeddings de un
índice existente obliga a reindexar, porque cada modelo tiene su propia base vectorial.

**Una URL para cualquier cosa.** Con un endpoint local o alojado que hable el formato Anthropic Messages o OpenAI Chat Completions, el RAG solo necesita su URL y el formato que habla: `[llm] base_url = "http://127.0.0.1:4000"` y `api = "anthropic"` u `"openai"`. Lo que haya detrás (una suscripción, un proxy, OpenRouter, OpenCode, una clave) es cosa del endpoint; si ya salta entre modelos, el RAG no necesita su propia cadena. Pasar el token de una suscripción por un proxy, y sobre todo juntar varias cuentas, puede chocar con los términos de servicio del proveedor: es decisión tuya, nunca algo por defecto.

**Endpoints compatibles genéricos.** Las opciones Claude y OpenAI / Codex del asistente preguntan si te conectas mediante un endpoint local o una clave API. Un endpoint local puede ser cualquier proxy, gateway o servidor local que exponga la API Anthropic Messages o la API OpenAI Chat Completions; configura su URL con `[llm] base_url`, elige el formato con `[llm] api` y pon en `[llm] model` un modelo que sirva. Si el endpoint ya gestiona las credenciales, deja vacía la clave del endpoint (o usa cualquier texto de relleno si alguna herramienta exige una): el RAG no envía ninguna credencial real salvo que configures `NOVUS_LLM_API_KEY`. Lee la documentación y los términos del endpoint antes de pasar una suscripción por él.

**Delegación y límites.** El MCP y la skill Novus Rag no orquestan ni delegan trabajo, y no imponen
límites operativos; esos límites pertenecen al cliente. El
asistente no escribe ninguna sección `[executors]`; las secciones `[workflow]` y
`[executors]` se ignoran sin reescribirse automáticamente, con un aviso visible.

## Llamadas a la vez

Un servidor del RAG atiende a todos los agentes de su cliente, así que pueden
llegar varias llamadas a la vez. Solo si un cliente se cuelga con respuestas rápidas, bájalo:

```toml
[server]
max_concurrent = 1        # o NOVUS_MAX_CONCURRENT
cache_hit_pause_ms = 800   # pausa antes de las respuestas en caché; 0 por defecto
```

## Por defecto: OpenCode + embeddings Gemini

El perfil por defecto llama a OpenCode directamente con tus claves `OPENCODE_API_KEY_N` para el LLM
y, cuando hay una clave de OpenCode configurada y no se define un proveedor de embeddings explícito,
usa OpenCode Gemini 3072d para los embeddings. Sin ninguna clave, los embeddings resuelven a
`nomic-local` en Ollama (sin clave). Elegir embeddings locales solo hace locales los embeddings, no
el LLM. **De dónde salen las claves:** en OpenCode, **Settings → Account → Personal API keys** — ahí
se crea una clave por cada cuenta que tengas; ese valor es el que va en `~/.novus-rag/.env`:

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
provider = "opencode"    # OpenCode Gemini 3072d (por defecto con una clave de OpenCode)
# provider = "nomic-local"   # gratis/offline: Ollama + nomic-embed-text 768d
# provider = "openrouter"    # text-embedding-3-small 1536d

[mcp]
# query_timeout = 600   # plazo OPCIONAL; si no está, el modelo no tiene plazo
# stale_policy = "warn"    # warn: responde desde el commit indexado con aviso; refuse: no responde
# exploration_budget = 12 # llamadas a search_novus_knowledge por proceso MCP; 0 desactiva el tope
```

**Rutas de modelo (`-free` vs Go).** Los nombres que terminan en `-free`
(`opencode/deepseek-v4.1-flash-free`, `opencode/hy4-flash-free`,
`opencode/seaglass-alpha-free`…) responden en `/zen/v1`; los modelos `opencode-go/…` responden en
`/zen/go/v1`. Ambos usan las **mismas** claves `OPENCODE_API_KEY_N` y `llm.py` enruta cada modelo a
su ruta automáticamente.

**Cadena por defecto y cuentas.** La cadena configurada por defecto es solo de pago (`hy4-flash` →
`deepseek-v4.1-flash`). El RAG prueba la cadena modelo × cuenta (hy4-flash en la cuenta 1 → cuenta 2
→ … → deepseek en la cuenta 1…). Un `429 rate_limit_error` es un límite de tasa del proveedor
informado por la API; si fallan todas las opciones, el error dice por qué, cuenta por cuenta. El RAG
usa solo las claves `OPENCODE_API_KEY_N` que configures, no la sesión OAuth del cliente OpenCode.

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

**OAuth no es transferible.** El cliente de OpenCode (tu chat y sus subagentes) entra con OAuth;
Novus Rag no usa esa sesión. Su credencial son las claves `OPENCODE_API_KEY_N` configuradas en
`~/.novus-rag/.env`.

## Embeddings locales (Ollama)

Los embeddings pueden correr en tu máquina con Ollama en vez del endpoint de OpenCode
(Gemini). Elegir `bge-m3` o `nomic-embed-text` solo hace locales los embeddings; el LLM sigue
usando el proveedor configurado en `[llm]`. Descarga solo el modelo que vas a usar, no los dos:

```bash
# Descarga solo el modelo que vas a usar:
ollama pull bge-m3             # 1024d, ~1.2 GB
# ollama pull nomic-embed-text # 768d, ~274 MB (en vez de bge-m3)
novus-rag config set embeddings.provider nomic-local
novus-rag config set embeddings.model bge-m3
novus-rag config set embeddings.dim 1024
```

La calidad de recuperación y el tiempo de indexado dependen del proyecto y del modelo; evalúa en tu
propio corpus antes de cambiar. Cambiar el modelo de embeddings obliga a reindexar: cada modelo
tiene su propio directorio de índice y los vectores no son intercambiables.

No se impone ningún presupuesto de tiempo a la respuesta del modelo. Si quieres uno, define
`query_timeout` arriba o `primary_timeout` bajo `[llm]`; ambos son opcionales y respetan
`NOVUS_RAG_QUERY_TIMEOUT` / `NOVUS_LLM_PRIMARY_TIMEOUT` en el entorno. Los límites del proveedor
y del cliente están en [internals/TIMEOUTS.md](internals/TIMEOUTS.md).

`stale_policy` decide qué pasa cuando la rama indexada se movió: `warn` (por defecto) responde
desde el commit indexado y muestra ambos commits; `refuse` no responde. `exploration_budget` limita `search_novus_knowledge` por proceso MCP
(`NOVUS_EXPLORATION_BUDGET`, `0` lo desactiva); `analyze_implementation_task`, `analyze_feature`,
`review_change` y el modo literal nunca se limitan.

Los mismos valores como variables de entorno (mandan sobre el fichero): `NOVUS_EMBED_MODEL`,
`NOVUS_EMBED_BASE_URL`, `NOVUS_EMBED_DIM` y `NOVUS_EMBED_API_KEY` (para Ollama local vale cualquier
texto como clave; `ollama` es la convención).

Dos ajustes de fail-fast: `NOVUS_LLM_TIMEOUT_COOLDOWN` (segundos que un modelo que no respondió
queda en pausa, 120 por defecto; aplica aunque el presupuesto de quien llama sea menor) y
`NOVUS_PLAN_PREFLIGHT=0` para desactivar la comprobación de plan existente en
`analyze_implementation_task`.

## OpenRouter (de pago)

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

## Cualquier endpoint (formato Anthropic u OpenAI)

`[llm] base_url` (o `NOVUS_LLM_BASE_URL`) manda todo el chat a ese endpoint. `[llm] api` (o
`NOVUS_LLM_API`) dice qué formato habla: `"anthropic"` (por defecto: API de mensajes de Anthropic, p. ej. un proxy o gateway local) u `"openai"` (Chat Completions de OpenAI: OpenRouter, la API de OpenAI, Ollama, LiteLLM o cualquier endpoint compatible).
`NOVUS_LLM_API_KEY` si el endpoint la pide, `[llm] model` para el modelo.

Opcionalmente, pon `NOVUS_LLM_REASONING_EFFORT=none` para un endpoint OpenAI Chat Completions que
admita ese campo: si ese endpoint gasta tokens pensando y tus resúmenes vuelven truncados, usa
`none`. Sin la variable el campo no se envía, y quítala si el endpoint no lo soporta.

## Cuando el LLM no responde

- **Sin respaldo silencioso a un proveedor de pago.** Un fallo es un error que dice qué endpoint
  falló y por qué (conexión, timeout, 5xx, 401/403, 429).
- **El MCP sigue respondiendo.** El triage puntúa sin guardar en caché y el summarizer devuelve un
  aviso en lugar de una sección.
- **El indexado no te deja peor.** Si demasiados ficheros se quedan sin resumen, se conserva el
  índice anterior y el sync lo dice; esos ficheros se reintentan en el siguiente `novus-rag update`.
- **Thinking apagado.** Todo lo que el RAG pide al LLM es transcribir, puntuar o reformular. `llm.py`
  apaga el thinking (o baja el esfuerzo donde no se puede apagar), porque con el thinking encendido los
  tokens de razonamiento se comían el presupuesto y las llamadas pequeñas volvían vacías.
  Con OpenCode, `NOVUS_LLM_REASONING_EFFORT` (`low`, `medium`...) lo vuelve a activar si lo quieres.

## Controles de indexación y recuperación

Novus Rag resuelve su directorio de datos por defecto desde la cuenta del sistema operativo. Los distintos homes de los procesos cliente comparten la configuración, las credenciales y el índice del usuario. Usa `novus-rag status` o `novus-rag doctor` para verificar el home de Novus Rag y la ruta efectiva de la base. Status muestra además el snapshot y la cobertura por capa. Para pruebas aisladas, usa rutas explícitas `NOVUS_HOME`, `NOVUS_RAG_DB` y `NOVUS_RAG_HASHES`.

La continuación publica los embeddings del código antes de pedir los resúmenes.
`NOVUS_INTENT_WORKERS` limita cuántos archivos se enriquecen a la vez (16 con OpenCode, 8 con otros
proveedores). La concurrencia de llamadas al proveedor es aparte: con OpenCode,
`NOVUS_OPENCODE_MAX_PARALLEL` limita las llamadas al modelo a 8 por defecto y es independiente del
número de workers. No se impone plazo a las peticiones de resúmenes ni de convenciones salvo que lo
definas explícitamente: `[indexing] intent_timeout` / `NOVUS_INTENT_TIMEOUT`, `[indexing]
conventions_timeout` / `NOVUS_CONVENTIONS_TIMEOUT` y `[indexing] api_timeout` /
`NOVUS_INDEXING_API_TIMEOUT` para los resúmenes de comunidad. Sin valor significa sin plazo
(`None`); consulta [internals/TIMEOUTS.md](internals/TIMEOUTS.md).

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
o contrato hallado por ambos recuperadores de una pregunta. Un peso mayor puede
cambiar ese orden, así que conserva el valor por defecto salvo que hayas medido
tu propio conjunto de consultas. Los resúmenes siguen explicando en lenguaje de
negocio qué hace un archivo. Hay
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

`NOVUS_EMBED_PROVIDER` selecciona un preset: `opencode` (Gemini 3072d; se usa
por defecto cuando hay una clave de OpenCode configurada y no se define un
proveedor explícito), `nomic-local` (Ollama, sin clave; se usa por defecto
cuando no hay clave de OpenCode) u `openrouter`. `NOVUS_EMBED_BASE_URL` sin
proveedor explícito infiere el proveedor desde la URL. La precedencia es
`*_OVERRIDE`, luego modelo/dimensión explícitos, luego el preset:
`NOVUS_EMBED_MODEL_OVERRIDE` / `NOVUS_EMBED_DIM_OVERRIDE` ganan a
`NOVUS_EMBED_MODEL` / `NOVUS_EMBED_DIM` (incluidos `[embeddings] model`/`dim`
configurados), que ganan al preset; `NOVUS_EMBED_BASE_URL_OVERRIDE` gana a la URL
base del preset. `NOVUS_EMBED_API_KEY` sigue aplicándose. El `novus-rag init`
interactivo recomienda y selecciona `provider = "opencode"`; sin clave de
OpenCode en una ejecución no interactiva (incluido `init --defaults`) escribe
`provider = "nomic-local"` para que una instalación nueva nunca arranque con un
proveedor que no puede usar. Esto solo configura embeddings locales; el LLM
se configura aparte, y `sync` necesita los dos.

Los valores por defecto de OpenCode son `NOVUS_CORE_TOP=250` para la selección
de núcleo y `NOVUS_INTENT_WORKERS=16`; los otros proveedores usan
`NOVUS_CORE_TOP=0` y `NOVUS_INTENT_WORKERS=8`. Para OpenCode, el tope de
llamadas al proveedor es `NOVUS_OPENCODE_MAX_PARALLEL=8` por defecto. Con
`NOVUS_CORE_TOP=0` se resumen todos los archivos pendientes.
