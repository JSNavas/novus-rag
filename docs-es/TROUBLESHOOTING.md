[← Volver al README](../README.es.md) · [Instalación](INSTALL.md) · [Proveedores](PROVIDERS.md) · [Clientes](CLIENTS.md)

# 🩺 Verificación y solución de problemas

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

## Problemas comunes

### `sync` se detiene porque falta el LLM o los embeddings

`novus-rag sync` necesita un LLM y embeddings. Si falta alguno se detiene antes de indexar y dice cuál es, apuntando a `novus-rag init`. Ejecuta `novus-rag init` (o configura `[llm]` / `[embeddings]`) y después `novus-rag sync` otra vez. Para CI, `novus-rag sync --structure-only` indexa solo la estructura (rutas, llamadas, tablas y convenciones de nombres) sin modelos: sin resúmenes de ficheros y sin búsqueda semántica. No se recomienda para el trabajo diario.

`init --defaults` sin ninguna clave solo configura embeddings locales (`nomic-local`). Usa `novus-rag status` para ver la configuración efectiva y dónde está el fichero de claves.

### Fallan los embeddings con la configuración local

Ollama no está corriendo o falta el modelo: `ollama serve` y `ollama pull nomic-embed-text`.

### `401 - Missing Authentication header` en cada fichero (OpenRouter)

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

### `404 - Provider returned error` / `Model not exist` (OpenRouter)

No es la clave ni el modelo: **ese proveedor concreto** dejó de servir el modelo. La lista de
proveedores se envía como **preferencia**, así que OpenRouter pasa al siguiente que lo sirva. Para ver
quién lo sirve hoy:

```bash
curl -s https://openrouter.ai/api/v1/models/<modelo>/endpoints | jq -r '.data.endpoints[].provider_name'
```

### Faltan comunidades del grafo o convenciones tras un clon limpio

`--graph-only` solo lee `graph.json` en la raíz del proyecto o en `graphify-out/graph.json`. Si graphify lo escribió en `src/graphify-out/`, cópialo a la raíz antes de indexar. Una corrida puede terminar con código 0 aunque falten comunidades o convenciones; revisa el estado por pilar, no solo el código de salida.

Si la fase de convenciones devuelve una respuesta vacía, reintenta solo esa fase con un modelo que responda, por ejemplo `NOVUS_LLM_MODEL=opencode-go/deepseek-v4.1-flash python -m index_project --conventions-only`. No reindexes el proyecto entero por esto.

## Demo como usuario nuevo

Puedes probar Novus Rag exactamente como un usuario nuevo, sin tocar tu instalación real: su propio
venv, `NOVUS_HOME` e índice. `novus-rag demo` hace esto en un solo comando: crea los proyectos de
demostración en un directorio aislado, termina sin ningún proveedor y acaba con una revisión real
de un cambio defectuoso plantado.

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db"
mkdir -p "$NOVUS_HOME"
cd /ruta/al/proyecto
"$root/venv/bin/novus-rag" init          # idioma, proveedores y claves solo para esta demo
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "¿dónde está la lógica de facturación?"
```

`init` escribe su configuración dentro de `$NOVUS_HOME`, así que tu `~/.novus-rag` real no se lee
ni se cambia.

## Cambiar el modelo de embeddings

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
