[← Volver al README](../README.es.md)

# 🔧 Internals

Detalles de implementación que importan al operar Novus Rag: protección contra cuelgues del cliente,
cachés versionadas y el banner.

## 🛡️ Protección contra cuelgues del cliente

Algunos clientes MCP procesan el stream stdio del servidor en serie. Cuando las respuestas llegaban
muy rápido (cache hits de menos de 1 s seguidos) la UI no alcanzaba a dibujar y aparecía
`MCP error -32000: Connection closed`.

- **Llamadas a la vez**: el wrapper público atiende `max_parallel` + 1 consultas a la vez (mínimo 4),
  para que un planificador y sus subagentes no hagan cola. Antes era UNA cada vez, un límite que
  venía de un cliente de IDE antiguo; `[server] max_concurrent` (o `NOVUS_MAX_CONCURRENT`) lo
  recupera para un cliente que lo necesite.
- **Pausa antes de un cache hit**: 0 por defecto. `[server] cache_hit_pause_ms` (o
  `NOVUS_CACHE_HIT_PAUSE_MS`) la añade para un cliente cuya UI no alcanza a dibujar respuestas
  instantáneas.
- **Defensa de stdio**: `sys.stdout.reconfigure(line_buffering=True)` al inicio de `novus_mcp.py`,
  para que el cliente reciba los frames JSON-RPC al momento aunque el shell olvide `-u` o
  `PYTHONUNBUFFERED=1`. Nada más puede escribir en stdout: los logs van a stderr.
- **Flag `-u`** en el registro del MCP.

---

## 💾 Cachés versionadas

Tras arreglos que cambian la forma del pipeline o cómo se interpreta el contexto, las respuestas
cacheadas seguían sirviendo resultados de antes del arreglo. Las **3 cachés persistentes** llevan
`NOVUS_RAG_VERSION` en su clave, así que subir `_version.py` las invalida todas:

- **Caché multiproyecto** (`_engram_cache_tag`).
- **Caché de un proyecto** (`_single_tag`, incluye `type_filter` + un hash de las keywords).
- **Caché del summarizer** (`summarizer_cache_key`). Un cambio en el prompt o en cómo se arma el CODE
  INDEX dejaba `raw_context` idéntico y daba cache hit con una respuesta vieja. La clave lleva también
  **`SUMMARIZER_MODEL`**: sin él, cambiar de modelo devolvía las respuestas del modelo anterior y un
  A/B entre modelos medía un modelo contra sí mismo. Con el modelo en la clave, cada uno tiene su
  caché y se puede volver atrás sin perder lo calculado.

Cachés que NO se versionan a propósito: `_embed_cache` (un embedding no cambia), `_lancedb_cache` y
`_triage_score_cache` (viven en RAM y se vacían al reiniciar el MCP, y cada subida de versión implica
reiniciar).

Ojo con `_triage_score_cache`: al vivir en RAM, qué chunks entran al lote de triage
(`pending_indices`) depende de si está fría o caliente. Mientras el lote se truncaba, eso bastaba
para que la MISMA consulta diera puntuaciones distintas y, en cascada, contextos y respuestas
distintas en el mismo proceso. Con el lote completo ya no depende del estado de la caché, pero es la
primera sospechosa ante cualquier no-determinismo nuevo.

**Regla de versión**: subir el patch en `_version.py` cuando un cambio afecte a qué contenido entra
en la respuesta o a cómo se interpreta. NO subirlo por cambios cosméticos.

---

## 🎨 Banner

`novus_banner.py` dibuja el rótulo **NOVUS RAG** al arrancar el indexador (`novus-rag sync`,
`novus-rag update`, `--conventions-only`, o llamándolo directo).

```bash
python novus_banner.py
```

Se **genera a partir de las letras**, no de un `.txt` pegado: así la línea inferior cuadra siempre
con el ancho real del dibujo. Y se degrada solo: en una terminal más estrecha que el banner, o sin
UTF-8, imprime `── NOVUS RAG ──` en vez de partir cada fila. El banner es cosmético: un fallo suyo
nunca puede tumbar un indexado, así que el import y la impresión van en `try/except`.

El color se apaga con `NO_COLOR=1` o `NOVUS_BANNER=plain`, y fuera de una tty no se imprime (no
ensucia un log redirigido). El proyecto, la rama y la versión los imprimen las líneas de debajo
(`🔍 Stack Detector`, `🌿 Branch`).

## Selección de cuenta y espacio en disco

`novus_config.account_selection()` resuelve una **cuenta entera** para los dos proveedores:
`("pinned", N)` desde `NOVUS_ACCOUNT=N` o `[accounts] mode="pinned"; account=N`; si no,
`("auto", None)`. `llm._opencode_keys()` devuelve solo esa clave cuando está fijada (sin rotación
modelo × cuenta) y `novus_embeddings.opencode_keys()` devuelve la misma: la cuenta fijada gana
incluso sobre un `NOVUS_EMBED_API_KEY` explícito, así que todas las llamadas usan esa cuenta. En
`auto`, el LLM y los embeddings prueban las cuentas en orden numérico; si una cuenta paga falla
por cuota, ambos pasan a la siguiente (la cuota paga la comparten los embeddings).
`novus_embeddings.clients()` crea un cliente por clave candidata viva y tanto el embedding de
consulta como el indexador rotan en el primer error de cuota/auth. `mark_exhausted()` pausa esa
cuenta (por huella, nunca la clave) para que la siguiente llamada arranque en una cuenta viva sin
pagar otro 429; `mark_alive()` lo limpia tras un éxito. No hay `sleep` al detectar cuota: el switch
es inmediato. `NOVUS_ACCOUNT_MODE` / `NOVUS_ACCOUNT` sobrescriben el archivo para un proceso.
Ver `INSTALL.md`.

`index_project._disk_headroom_bytes()` reserva `max(256 MiB, tamaño del directorio de la DB)`
antes de que LanceDB reescriba o compacte el índice; un `DB_PATH` URI (`file://…`) no reserva
espacio local. `_require_disk_headroom()` lanza `DiskHeadroomError`; el punto de entrada de
`index_project.py` lo captura e imprime `disk_headroom_message()`: la actualización queda
**pausada**, con los GiB libres/necesarios y el siguiente paso, en vez de un traceback. El índice
existente no se modifica. Ver `OPERATIONS.md`.
