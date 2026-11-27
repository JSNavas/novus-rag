[← Volver al README](../README.md)

# 🔧 Internals

Detalles de implementación que importan al operar: anti-cuelgue del cliente, caches versionados y el banner.

## 🛡️ Anti-cuelgue cliente VS Code

El cliente Claude Code procesa el stream stdio del MCP serialmente. Si
llegaban respuestas RAG muy rápido (cache hits <1s en cascada) la UI no
alcanzaba a dibujar y aparecía `MCP error -32000: Connection closed`.

- **`_RAG_GLOBAL_SEM = asyncio.Semaphore(1)`** en el wrapper público —
  solo UNA query en vuelo a la vez.
- **`_CACHE_HIT_THROTTLE_MS = 800`** antes de devolver cache hits —
  añade 0.8s para que la UI dibuje la respuesta anterior.
- **Defensa stdio**: `sys.stdout.reconfigure(line_buffering=True)` al
  inicio de `novus_mcp.py` para que el cliente reciba frames JSON-RPC
  inmediatamente aunque el shell olvide `-u` o `PYTHONUNBUFFERED=1`.
- **Flag `-u`** en la config del MCP y `NODE_OPTIONS=--max-old-space-size=8192`
  como env de la extensión.

---

## 💾 Caches versionados

Tras aplicar fixes que cambian el shape del pipeline o la interpretación
del contexto, las respuestas cacheadas seguían sirviendo resultados
pre-fix. Los **3 caches persistentes** incluyen `NOVUS_RAG_VERSION`
en su key — un bump de `_version.py` los invalida todos automáticamente:

- **Cache engram multi-proyecto** (`_engram_cache_tag`).
- **Cache engram single** (`_single_tag`, incluye `type_filter` + hash de keywords).
- **Cache del summarizer** (`summarizer_cache_key`; un cambio en el prompt o
  en cómo se arma el CODE INDEX dejaba el `raw_context` idéntico → cache hit
  con respuesta vieja). Desde V11.9.60 la key lleva también
  **`SUMMARIZER_MODEL`**: sin él, cambiar de modelo devolvía las respuestas
  cacheadas del modelo anterior — un A/B entre modelos se medía contra sí
  mismo. Con el modelo en la key, cada uno tiene su propio cache y se puede
  volver al anterior sin perder lo ya calculado.

Caches que NO se versionan por diseño: `_embed_cache` (un embedding es
invariante), `_lancedb_cache` y `_triage_score_cache` (viven en RAM, se
vacían al reiniciar el MCP — y cada bump implica reinicio).

Ojo con `_triage_score_cache`: al vivir en RAM, cambia qué chunks entran al
batch de triage (`pending_indices`) según esté fría o caliente. Mientras el
batch se truncaba (hasta V11.9.61) eso bastaba para que la MISMA query diera
scores distintos y, en cascada, contextos y respuestas distintas dentro de un
mismo proceso. Con el batch completo el reparto ya no depende del estado de la
cache, pero es la primera sospechosa ante cualquier no-determinismo nuevo.

**Regla de bump**: subir patch en `_version.py` cuando un cambio afecte
qué contenido entra a la respuesta o cómo se interpreta. NO bumpar por
cambios cosméticos.

---

## 🎨 Banner

`novus_banner.py` dibuja el rótulo **NOVUS RAG** al arrancar el indexador
(`novus-rag sync`, `novus-rag update`, `--conventions-only`, o invocándolo directo).

```bash
./venv_v9/bin/python novus_banner.py       # a mano
```

Se **genera a partir de las letras**, no de un `.txt` pegado: así la línea
inferior cuadra siempre con el ancho real del dibujo, sin redibujarla a mano.
Y degrada solo — en una terminal más estrecha que el banner, o sin UTF-8,
imprime `── NOVUS RAG ──` en vez de partir cada fila y dejar un amasijo. El
banner es cosmética: un fallo suyo no puede tumbar un indexado, así que el
import va en `try/except` y la impresión también.

Color con `NO_COLOR=1` o `NOVUS_BANNER=plain` se apaga, y fuera de una tty no
se emite (no ensucia un log redirigido).

El proyecto, la rama y la versión **no** van en el banner: los imprimen las
líneas de debajo (`🔍 Stack Detector`, `🌿 Branch`).

El banner aparece cuando **arranca el indexador** (después de la limpieza, el grafo y el pack de
`novus-rag sync`). Si lo quieres también antes, llámalo tú delante del sync:

