[← Volver al README](../README.md)

# 🔄 Operación y configuración

El flujo de trabajo del día a día (frescura, hook post-merge), los comandos de mantenimiento, la configuración por capas y las exclusiones.

## 🔄 Flujo de trabajo

La pregunta que resuelve este flujo es una sola: **¿cuándo el índice deja de
describir la realidad?** La respuesta no es "cuando editas un fichero", es
"cuando el tip de la rama indexada se mueve".

### Puesta en marcha, una vez por máquina

```bash
cd ~/NOVUS-STACK && ./venv_v9/bin/python novus_hooks.py install
```

Instala el `post-merge` **global** (esta máquina tiene `core.hooksPath`, así que
`.git/hooks` es papel mojado) y no lleva ningún proyecto dentro: en cada merge
pregunta si `proyecto::rama` está en `~/.novus_rag_hashes.json`. Instalado una
vez, vale para todos tus repos presentes y futuros, y no hace nada en los que no
usan el RAG. `novus_hooks.py status` para verlo, `uninstall` para quitarlo.

### Por proyecto, una vez

```bash
cd ~/mi-proyecto && novus-rag sync     # en la rama que quieras indexar (normalmente main)
```

Eso deja el proyecto dado de alta: a partir de ahí el hook lo reconoce.

### El día a día

1. **Trabajas**: sacas tu rama de `main`, editas 20 ficheros, commiteas, pusheas
   a tu rama. **No toques nada del RAG.** El índice sigue describiendo `main`, que
   es la verdad que necesitas de referencia. El RAG responde con normalidad:
   - en tu rama, con la chapa 🌿 *"OTRA RAMA — verificado contra el índice"*,
     diciéndote qué rama describe;
   - en la rama indexada con cambios sin commitear, con la chapa ✅ *"RAG
     FRESCO"* más el aviso de qué ficheros tienes tocados, para que el agente los
     relea antes de editarlos.
   No hace falta indexar tu rama: si no tiene chunks, el RAG responde contra la
   rama indexada y te lo dice. Solo se niega si el proyecto no tiene **ninguna**
   rama indexada.
2. **Mergeas a `main`** (o `git pull`): el hook se dispara solo, toma un lock
   atómico en `.git/novus-reindex.lock`, lanza `novus-rag sync` en segundo plano y
   escribe el log en `$repo/.novus-reindex.log`. Sin comandos extra.
3. **Si el hook falla** (sin red, sin key, repomix roto): el `commit_sha` del
   índice ya no coincide con `git rev-parse main`, y entonces —y solo
   entonces— el RAG **se niega a responder** y te dice `abc12345 → def67890`
   con el comando que lo arregla.

### Cuándo tocar cada comando a mano

| Situación | Comando |
|---|---|
| Merge a la rama indexada | **nada** — el hook |
| El hook falló y el RAG se niega | `novus-rag sync` (merge: el grafo cambió) |
| Commiteaste directo en la rama indexada, sin merge | `novus-rag update` (o `novus-rag sync` si moviste ficheros) |
| Quieres frescura continua mientras editas | `novus-watch` (opcional; ya no hace falta para que el RAG responda) |
| Cambiaste el extractor de UN lenguaje (p.ej. PHP) | `novus-rag relang php` desde la carpeta del proyecto: reprocesa solo esos ficheros ya indexados (medido: 156 ficheros PHP en ~7 min frente a ~86 min de un `novus-rag sync` completo). Nunca toca `graph.json`, el grafo ni las convenciones |
| Cambiaste la versión de repomix | `./venv_v9/bin/python test/test_repomix_contract.py` **antes** de confiar en el índice |

### Antes de dar por bueno un cambio del resolver (no regresiones)

```bash
./venv_v9/bin/python -m pytest -q test                 # suite
./venv_v9/bin/python test/eval_implementation_guide.py # guía de punta a punta (casos del repo)
./venv_v9/bin/python test/eval_casos_locales.py        # tareas REALES del usuario (~/.novus/casos_reales.json)
```

`eval_casos_locales.py` lee los casos de un fichero local que no se versiona (tareas de los
proyectos de cada usuario). Cada caso nuevo que se arregla se añade ahí: así ningún cambio
posterior puede bajarlo sin que se note.

### Lo que ya NO hay que hacer

- **No** hace falta un `novus-rag sync` tras cada tanda de edits: editar no desfasa.
- **No** hace falta reindexar al cambiar de rama: el RAG te dice qué rama
  describe y responde igual.
- **No** hace falta acordarse de nada tras un merge: lo hace el hook.

## 🛠️ Aliases de mantenimiento

Consulta también la [referencia de comandos](COMMANDS.md).

Todos son subcomandos de `novus-rag`; los nombres con guion (`novus-rag sync`, `novus-rag clean-cache`…) son
atajos opcionales del shell (ver *Lo mínimo en el shell*).

| Comando | Qué hace |
|---|---|
| `novus-rag` | Muestra el menú de comandos y el contrato. |
| `novus-list` | Proyectos indexados en la base activa: ramas, chunks y fecha. La base depende del modelo de embeddings (`~/.novus_rag_db_nomic-embed-text` con Nomic; `~/.novus_rag_db` con el modelo por defecto). |
| `novus-rag sync` | **Sync total**: limpia artefactos, extrae el grafo, empaqueta (`novus_pack.py`) y re-indexa todo. **No** escribe `CLAUDE.md`: el contrato lo entrega el MCP (`novus_rules.py`). Por `proyecto::rama`. |
| `novus-rag update` | **Incremental (`--smart-all`)**: compara el hash de disco con el `file_hash` de LanceDB e indexa SOLO lo que cambió; borra de la base lo que ya no existe en disco. Usa las mismas exclusiones que el sync. Requiere un sync inicial. |
| `novus_hooks.py install` | Hook `post-merge` **global** (si hay `core.hooksPath`): en cada merge pregunta si `proyecto::rama` está indexado y, si lo está, lanza en segundo plano `novus-rag update` + `novus-rag graph`. `status` / `uninstall`. |
| `novus-rag watch` | Incremental en bucle con debounce (`--debounce`, `--intervalo`, `--once`); vigila exactamente lo que el indexador indexa (mismas exclusiones). |
| **Frescura** | El índice describe **la rama commiteada**, no tu árbol de trabajo: editar sin commitear no lo desfasa (el RAG avisa de qué ficheros tienes tocados). Lo desfasa que el tip de la rama se **mueva** (merge, pull, commit), y eso se detecta comparando con el `commit_sha` de la rama indexada. |
| `novus-rag clean` | Elimina artefactos locales (`repomix-output.xml`, `graph.json`, `.graphify_analysis.json`). **No** toca `graphify-out/` (cache del AST del grafo). |
| `novus-rag clean-cache` | **Solo caches** de la ruta de embeddings activa (embeddings del indexador y del MCP, summarizer, hashes, log). Detiene el MCP. **El índice queda intacto: no hay que reindexar.** No toca engram. |
| `novus-rag clean-db --yes` | **Destructivo**: borra la base **activa** (la de `novus-rag status`) y sus caches; después hay que reindexar todo. Sin `--yes` solo avisa. Una base remota (fase 2) no se borra desde la CLI. |
| `novus-rag restart [--cliente PID]` | Detiene el MCP; se relanza en la próxima consulta. Con `--cliente` solo el de esa sesión (no tumba el de otra sesión abierta). |
| `novus-rag stats` | Líneas y tokens del `repomix-output.xml` actual. |

### `clean-cache` vs `clean-db` — cuál usar

- **`novus-rag clean-cache`**: liberar espacio o forzar respuestas frescas **sin perder el índice**.
- **`novus-rag clean-db --yes`**: solo si quieres tirar la base activa entera. Cambiar de modelo de
  embeddings **no** requiere borrar nada: cada modelo tiene su propia base.

---

## ⚙️ Configuración

**La lógica vive en el repo** (`novus-rag`,
`novus_cli.py`, `novus_pack.py`), no en el shell. La configuración va en ficheros:

| Dónde | Qué |
|---|---|
| `~/.novus/workspaces/<nombre>.toml` | Lo común de una empresa/workspace (el `[workspace] name` activo). |
| `~/.novus/config.toml` | Lo crea el asistente `novus-rag init`; un valor suelto se cambia con `novus-rag config set sección.clave valor`. Tus valores: almacenamiento, embeddings, proveedor de LLM, idioma de salida (`[output] language = "en" | "es"` (por defecto `en`)), exclusiones extra. Lo crea `novus-rag init` con todo comentado. |
| `.novus.toml` (en un proyecto) | Lo que ese proyecto necesite distinto (opcional). |
| `~/.novus/.env` | **Claves** (`OPENCODE_API_KEY_1.._N`, etc.). Nunca en `config.toml`. |
| Variables `NOVUS_*` | Siguen funcionando y **ganan** a los ficheros. |

Precedencia: entorno > `.novus.toml` del proyecto > `~/.novus/workspaces/<ws>.toml` > `~/.novus/config.toml` > valores por defecto.
`novus-rag status` muestra la configuración efectiva.

### Lo mínimo en el shell

```zsh
export PATH="$HOME/.local/bin:$PATH"          # install.sh enlaza ahí `novus-rag`
# Atajos opcionales con los nombres de siempre:
novus-rag sync()   { novus-rag sync "$@"; }
novus-rag update() { novus-rag update "$@"; }
novus-rag relang() { novus-rag relang "$@"; }
novus-graph()  { novus-rag graph "$@"; }
novus-watch()  { novus-rag watch "$@"; }
novus-rag clean()  { novus-rag clean "$@"; }
mix()          { novus-rag pack "$@"; }
# Tests de integración contra un proyecto tuyo ya indexado (opcional):
export NOVUS_TEST_PROJECT="$HOME/ruta/a/un/proyecto-indexado"
```

### Exclusiones del pack

**Una sola lista** para el pack y para el indexador (`sync`, `update`, auto-parche): `novus_pack.ignore_list()`.
Por defecto, `novus_pack.DEFAULT_IGNORE` (dependencias, builds, tests, fuentes, SVG, CSS, changelogs,
plantillas de PR, `.gitignore`, `DataFixtures/`, `PHPUnit/`, `lang/vendor/`, `database/factories/`…).
Cada capa la ajusta en `[pack]`, de menos a más fuerte:

| Capa | Fichero | Para |
|---|---|---|
| Usuario | `~/.novus/config.toml` | Tus exclusiones personales |
| Empresa / workspace | `~/.novus/workspaces/<nombre>.toml` (el `[workspace] name` activo) | Las comunes de una empresa |
| Proyecto | `.novus.toml` en la raíz del repo | Lo propio de ese proyecto |

```toml
[pack]
ignore_extra  = ["**/legacy/**"]     # añade
ignore_remove = ["**/tests/**"]      # quita una de las anteriores (p. ej. indexar tests)
# ignore = [...]                     # reemplaza la lista entera desde esta capa
```

`NOVUS_MASTER_IA_IGNORE`, si existe en el entorno, **reemplaza** todo (compatibilidad). `novus-rag pack
--dry-run` muestra cuántos patrones aplican.

## Modelos de chat: principal, respaldos y cuentas (ruta C)

Desde el 26-nov-2026 el RAG llama a **OpenCode Go directamente**, sin FCC
(`llm.py`, `NOVUS_LLM_PROVIDER=opencode`). Motivo medido: con la key 1 agotada
(`GoUsageLimitError`, cuota semanal) FCC ponía el proveedor entero en
"recovery" ~50 min (3155 s en su log) y la key 2, que respondía en <1 s, nunca
se usaba; cada llamada del RAG se quedaba colgada 60–100 s.

**Keys** — `~/.novus/.env` (ignorado por git, permisos `600`):

```bash
OPENCODE_API_KEY_1=...
OPENCODE_API_KEY_2=...
# OPENCODE_API_KEY_3=...   ← añade las cuentas que tengas; el número es el orden
```

`OPENCODE_API_KEY` sin número cuenta como la 1, un hueco en la numeración no
corta la lista, y una variable de entorno con el mismo nombre manda sobre el `.env`.

**Modelos** — en `~/.novus/config.toml` (`[llm]`); el equivalente en variables de entorno, que ganan al fichero:

```bash
export NOVUS_LLM_PROVIDER="opencode"
export NOVUS_LLM_MODEL="opencode_go/beam-free"                     # principal
export NOVUS_LLM_FALLBACK_MODELS="opencode_go/deepseek-v4.1-flash" # coma, hasta 5
export NOVUS_LLM_PRIMARY_TIMEOUT="60"                               # plazo por intento
```

**Orden de fallback: modelo × key.** Con 2 cuentas:
`beam-free#1 → beam-free#2 → deepseek-v4.1-flash#1 → deepseek-v4.1-flash#2`.
Cada intento tiene su plazo (`NOVUS_LLM_PRIMARY_TIMEOUT`) y la primera
respuesta válida se devuelve en cuanto llega. Según el error, esa key/modelo
queda en pausa:

| Error de OpenCode | Qué significa | Pausa |
|---|---|---|
| 429 `rate_limit_error` | demasiadas peticiones por minuto (ritmo) | **20 s**, y si toda la cadena está en ese caso se **espera y reintenta** en vez de rendirse |
| 429 `GoUsageLimitError` | cuota semanal/mensual de la cuenta agotada | 1 h |
| 401 / 403 | key inválida o revocada | 1 h |
| sin respuesta en el plazo | modelo lento o caído | 5 min |

El mensaje final distingue los casos ("cuota agotada", "limite de peticiones
(429)", "key invalida o sin permiso").

**Paralelismo.** En modo OpenCode el indexador lanza como máximo **6**
llamadas a la vez (`NOVUS_OPENCODE_MAX_PARALLEL`, por defecto 6). Con 24
—el valor del modo endpoint— la cuenta frenaba la ráfaga con 429 de ritmo y el
sync abortaba (medido 26-nov en un microservicio NestJS).

**Coste.** `beam-free` es gratuito en OpenCode Go; `deepseek-v4.1-flash`
descuenta de la cuota del plan (solo cobra si activas Extra Usage). Por eso
beam-free va primero: mientras alguna cuenta lo sirva, no se gasta cuota.

**Qué cuenta y modelo se están usando.** Cada salto de la cadena queda en el
log del sync o del MCP:

```
⚠️ LLM opencode:beam-free#1 no disponible dentro del plazo; usando opencode:beam-free#2.
```

`#N` es el número de la key. Sin ninguna línea así, está respondiendo el
primer eslabón (beam-free con la key 1). Para contarlo en un sync:
`grep -o "usando opencode:[^ ]*" <log> | sort | uniq -c`.

**Si se agotan todas**, el error lo dice por cuenta, por ejemplo:

> OpenCode: las cuentas 1 y 2 estan agotadas o no responden; ningun fallback
> quedo. Detalle: cuenta 1 -> beam-free: cuota agotada, deepseek-v4.1-flash:
> cuota agotada; cuenta 2 -> beam-free: limite de peticiones (429), …
> Añade otra OPENCODE_API_KEY_N al .env o espera a que se renueve la cuota.

Comprobar qué responde cada cuenta (sin imprimir las keys):

```bash
cd ~/NOVUS-STACK && venv_v9/bin/python -c "
import asyncio, llm
print(len(llm._opencode_keys()), 'keys')
print(asyncio.run(llm.complete('di hola', timeout=120, openrouter=None, openrouter_model='')).text)"
```

FCC ya no se usa (apagado el 26-nov-2026). El grafo se extrae del AST sin LLM
(`GRAPHIFY_NO_SEMANTIC=1`); solo si reactivas la fase semántica hace falta un backend de chat en
`GRAPHIFY_LLM_BASE_URL`. Al cambiar modelos o cuentas no hace falta reindexar; sí reiniciar el MCP
(`novus-rag restart`, o `./novus-mcp-restart $PPID` desde un agente para no tocar otras sesiones).
Los embeddings Nomic y su base son independientes de esta selección.


### Validación del fallback (26-nov-2026)

Se comprobó la generación directa con DeepSeek por FCC, la sincronización
completa de AuraTagger con Nomic y la suite de chat/protección del índice
(28 pruebas aprobadas). El indexador limita el tiempo total de cada resumen,
incluidos los reintentos del SDK, y aborta antes del grafo cuando demasiados
archivos quedan sin resumen, conservando el índice anterior.

`NOVUS_LLM_PRIMARY_RETRY_AFTER` permite omitir el principal hasta una fecha
Unix conocida; no está activo en la configuración temporal DeepSeek primero.
Cada modelo dispone de su propio plazo. En el indexador son hasta 90 segundos
para el principal y otros 90 para el respaldo; el límite externo permite ambos.
Los clientes con un plazo global menor pueden cancelar antes. La pausa de cinco minutos vive en cada proceso;
las solicitudes que ya estaban en vuelo pueden agotar su propio plazo.


Las rutas exactas no requieren nuevas llamadas de síntesis; los roles se leen
de los resúmenes ya generados en el sync. Reinicia el MCP para cargar el cambio.

Las constantes requieren reindexación de los archivos afectados (`novus-rag update` o el modo
parche con la lista de ficheros).
