[← Volver al README](../../README.es.md)

# 🔧 Internals

Detalles de implementación que importan al operar Novus Rag: protección contra cuelgues del cliente,
cachés versionadas y el banner.

## 🛡️ Protección contra cuelgues del cliente

Algunos clientes MCP procesan el stream stdio del servidor en serie. Cuando las respuestas llegaban
muy rápido seguidas (cache hits) la UI no alcanzaba a dibujar y aparecía
`MCP error -32000: Connection closed`.

- **Llamadas a la vez**: el wrapper público atiende cuatro consultas a la vez por defecto, un
  límite fijo que no sigue la cantidad de ejecutores configurada; los agentes del mismo cliente no
  hacen cola. `NOVUS_MAX_CONCURRENT` (sobre `[server] max_concurrent`) lo cambia; 1 serializa cada llamada.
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

- **Caché multiproyecto**.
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
(`pending_indices`) depende de si está fría o caliente. Con el lote completo el reparto no
depende del estado de la caché, pero es la primera sospechosa ante cualquier no-determinismo nuevo.

**Regla de versión**: subir el patch en `_version.py` cuando un cambio afecte a qué contenido entra
en la respuesta o a cómo se interpreta. NO subirlo por cambios cosméticos.

---

## 🗂️ Caché local de contexto

El contexto producido se guarda en `<USER_DIR>/cache/contexts` (por defecto `~/.novus-rag/cache/contexts`); `NOVUS_CONTEXT_CACHE_DIR` sobrescribe ese directorio. Un `context_id` opaco identifica cada entrada, el TTL por defecto es de 24 horas y también se invalida al cambiar el índice, la configuración o el ámbito. La caché guarda evidencia con `path:line`, frescura y estado de caché. El ámbito común contiene evidencia compartida; el ámbito local añade la raíz del worktree, gitdir, rama y estado dirty. Un `CACHE_MISS` nunca dispara trabajo implícito (ni modelo, ni embeddings, ni indexado, ni lectura de filesystem).

`get_cached_context(context_id, sections=None, symbols=None, max_tokens=None)` solo lee contenido almacenado. `sections` y `symbols` filtran bloques guardados, `max_tokens` acota la respuesta JSON serializada completa y un fallo devuelve un `CACHE_MISS` estructurado con un motivo estable como `UNKNOWN_CONTEXT`, `EXPIRED`, `INDEX_CHANGED`, `INDEX_INCOMPLETE`, `SCOPE_MISMATCH`, `SCOPE_UNPROVEN`, `CONFIG_CHANGED`, `MEMORY_CHANGED`, `CORRUPT_ENTRY`, `MISSING_SECTION`, `MISSING_SYMBOL` o `BUDGET_TOO_SMALL`. Un GAP declara la consulta pendiente para lanzarla después en vez de entrar en bucle.

---

## 🧠 Entrega de la skill

La skill `novus-rag` es el recurso operativo preferente, empaquetado desde una fuente única versionada en inglés para la skill, el brief `client-brief.md`, las instrucciones, las descripciones MCP y `novus_rag_contract` por sección cuando falte o esté desfasada; las guías humanas siguen en ES/EN y los mensajes a la persona usuaria en su idioma, y la fuente operativa única evita cargar traducciones duplicadas. `novus-rag mcp-config` la instala por defecto en clientes compatibles sin sobrescribir personalizaciones y sin editar `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones personales del cliente ni una skill personal; `novus-rag skill install --to <destino>` instala una copia exacta. Los clientes sin skills usan `novus_rag_contract()` como respaldo, y se detecta el desfase de versiones entre skill, manual y cabecera del contrato para que el agente pueda volver al manual vigente. La instalación nunca ocurre en postinstall ni al arrancar el MCP.

Los límites operativos y la delegación pertenecen al cliente y su harness, no al MCP ni a la skill; el cliente controla su propio flujo y sus reintentos, y decidir el flujo es decisión del usuario.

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
Ver [INSTALL.md](../INSTALL.md).

`index_project._disk_headroom_bytes()` reserva `max(256 MiB, tamaño del directorio de la DB)`
antes de que LanceDB reescriba o compacte el índice; un `DB_PATH` URI (`file://…`) no reserva
espacio local. `_require_disk_headroom()` lanza `DiskHeadroomError`; el punto de entrada de
`index_project.py` lo captura e imprime `disk_headroom_message()`: la actualización queda
**pausada**, con los GiB libres/necesarios y el siguiente paso, en vez de un traceback. El índice
existente no se modifica. Ver [OPERATIONS.md](../OPERATIONS.md).
