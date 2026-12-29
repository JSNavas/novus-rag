[← Volver al README](../README.es.md)

# 🔄 Operación y configuración

El flujo del día a día (frescura, hook post-merge), los comandos de mantenimiento, la configuración
por capas y las exclusiones.

## 🔄 Flujo de trabajo

Este flujo responde una sola pregunta: **¿cuándo deja el índice de describir la realidad?** No
"cuando editas un fichero", sino "cuando se mueve el tip de la rama indexada".

### Una vez por máquina

```bash
novus-rag hooks install      # el asistente init ya lo ofrece
```

Instala seis hooks de git **globales** (en tu `core.hooksPath`, o en `~/.novus-rag/git-hooks` si no
tienes) que no llevan ningún proyecto dentro: cada uno pregunta a `novus-rag indexed` si este
`proyecto::rama` está en el índice y, si no, no hace nada. Instalados una vez, valen para todos tus
repos presentes y futuros y nunca bloquean un repo que no usa el RAG.

- **`pre-commit`** actúa en cualquier rama de un proyecto indexado (se trabaja en ramas de feature,
  que nunca se indexan) y ejecuta `novus-rag review --staged`: el compilador/linter del proyecto, su
  propio patrón de nombres y las comprobaciones de higiene, seguridad y operaciones de
  `review_change`, solo sobre las líneas que cambiaste. Un ❌ o `VERIFY_FAILED` bloquea el commit,
  con el nombre a usar. `[review] mode = "warn"` en el `.novus-rag.toml` del proyecto solo avisa; para
  una emergencia, `git commit --no-verify`.
- **`commit-msg`** revisa el mensaje contra el estilo que ya sigue el repo, medido en sus últimos 40
  commits: Conventional Commits si el repo los usa, el mismo idioma, sin `Co-Authored-By` si el repo
  no los lleva, un asunto corto. Mismo modo `warn` y mismo `--no-verify`.
- **`post-commit`** reindexa en segundo plano tras un commit directo en la rama indexada, para que
  hacer commit no deje el RAG atrás. Los commits de merge se dejan a `post-merge`, así que nunca se
  pide dos veces la misma actualización.
- **`post-merge`** reindexa en segundo plano.
- **`post-rewrite`** hace el mismo reindexado tras un rebase (`git pull --rebase`, `git rebase`),
  que mueve la rama sin lanzar `post-merge`. No tras un `commit --amend`.
- **`pre-push`** registra el push para que el índice se ponga al día cuando el remoto confirme el commit (ver abajo). Nunca bloquea un push.

  Cuando se sube a una rama el commit seleccionado de una rama indexada, el hook también espera
  en segundo plano a que el remoto confirme ese commit y ejecuta `novus-rag update`. Un push
  rechazado no actualiza el índice. Un push confirmado más reciente detiene una actualización
  automática anterior e inicia la del último commit; nunca escriben dos a la vez. Merge y rebase
  usan el mismo coordinador, que omite un commit ya indexado. Una actualización iniciada manualmente
  conserva su bloqueo hasta terminar. `git config novus-rag.pushupdate off` desactiva solo la
  actualización por push.

**Velocidad y frescura.** La actualización es incremental: con pocos ficheros cambiados termina en
segundos o alrededor de un minuto (la última reindexación completa, disparada porque cambió el
módulo indexador, tardó **2 min** desde `novus-reindex-desired` hasta `novus-reindex-head`; el grafo
tardó 52 s). Para confirmar que terminó, `.git/novus-reindex-desired` y `.git/novus-reindex-head`
deben contener el mismo `refs/heads/main <sha>` y la cabecera de la respuesta del RAG debe mostrar
✅ **RAG FRESCO** con ese commit. Una actualización que falla deja su salida en `.git/novus-reindex.log`; la siguiente que funciona la borra. Si no hay
espacio suficiente para que LanceDB reescriba el índice, la actualización se **pausa** con un
mensaje claro (cuánto falta y qué hacer) en vez de un traceback; libera espacio y vuelve a hacer
push: el índice que ya tienes sigue intacto y la actualización se reanuda sola.

**Agentes con otro `HOME`.** Una segunda cuenta de un agente (o cualquier herramienta lanzada con
otro `HOME`) lee otro `~/.gitconfig`, no tiene el `core.hooksPath` global y se saltaría los hooks
globales. Por eso `novus-rag sync` y `novus-rag update` también los escriben en el `.git/hooks` del propio proyecto (si
instalaste los hooks), y llaman al CLI con tu `HOME` real. Cuando hay un `hooksPath` global activo,
la copia del repo se aparta, así que la revisión nunca corre dos veces. `novus-rag hooks repo` lo
hace a mano.

Como un `core.hooksPath` global hace que git ignore `.git/hooks`, los hooks ejecutan primero el
`.git/hooks/<nombre>` propio del repo. Un repo con su propio `core.hooksPath` local (husky) conserva
sus hooks: `novus-rag sync` (y `novus-rag hooks repo`) detecta esa ruta local y añade el bloque
marcado `post-commit` en `.husky/post-commit`, junto al hook propio del proyecto y nunca dentro de
la copia generada `.husky/_` de husky. Tu hook sigue ejecutándose y no se borra ni se reescribe;
instalar dos veces deja un solo bloque, con el CLI fijado a tu `HOME` real. A estos repos no se les
fija un `core.hooksPath` global. `novus-rag hooks status` te dice cuál está activo, y sigues
añadiendo `novus-rag review --staged` al pre-commit del repo.
En un clon o sandbox de un proyecto indexado, `git config novus-rag.postmerge off` apaga el reindexado
automático tras commits, merges y rebases (para que no pise el índice
compartido); la revisión del pre-commit sigue activa. `novus-rag hooks status` para verlos,
`uninstall` para quitarlos.

### Una vez por proyecto

```bash
cd ~/mi-proyecto && novus-rag sync     # en la rama que quieras indexar (normalmente main)
```

`sync` es **progresivo**: el índice estructural (AST, esquema, reglas de negocio) se puede consultar
en torno a un minuto (READY); los embeddings, resúmenes, grafo y convenciones siguen en segundo plano
(COMPLETE) y una ejecución interrumpida se reanuda donde se quedó. Mientras tanto puedes trabajar: las
respuestas mejoran hasta llegar al 100 %. Medido una vez en `nestjs/nest` (788 ficheros indexados,
11.728 fragmentos de código, modelos de OpenCode): READY en 49 s, COMPLETE en 10 minutos. El tiempo
depende sobre todo de tu proveedor de embeddings. `novus-rag sync --wait` espera a
las fases LLM; `--force` reindexa desde cero y `--no-hints` silencia las recomendaciones de exclusión.
Puedes hacer `sync` de varios proyectos a la vez: cada uno se puede usar en cuanto acaba su parte rápida,
y solo la parte en segundo plano va por turnos.
Tras cada escritura el indexador compacta la tabla LanceDB y poda las versiones con más de 10 minutos,
así que las actualizaciones repetidas no acumulan fragmentos sin invalidar consultas en curso (cero no
es seguro: borra fragmentos que otro lector tiene abiertos). `NOVUS_COMPACT_OLDER_THAN_MINUTES` ajusta
esa ventana y `NOVUS_COMPACT_OLDER_THAN_DAYS` la sustituye cuando se necesita viajar en el tiempo.

A partir de ahí el hook reconoce el proyecto.

### El día a día

1. **Trabajas**: sacas tu rama de `main`, editas 20 ficheros, commiteas, subes tu rama. **No toques
   el RAG.** El índice sigue describiendo `main`, que es la referencia que necesitas. El RAG responde
   con normalidad:
   - en tu rama, con la marca 🌿 *"OTRA RAMA — verificado contra el índice"*, diciéndote qué rama
     describe;
   - en la rama indexada con cambios sin commitear, con la marca ✅ *"RAG FRESCO"* más la lista de
     ficheros que has tocado, para que el agente los relea antes de editar.
   No hace falta indexar tu rama. Por defecto, el RAG solo se niega si el proyecto no tiene
   **ninguna** rama indexada.
2. **Mergeas a `main`** (o `git pull`): el hook se dispara, toma un lock atómico en
   `.git/novus-reindex.lock`, y lanza `novus-rag update` en segundo plano. No escribe
   nada en la carpeta de tu proyecto.
3. **Si el hook falla** (sin red, sin clave): el motivo queda en `.git/novus-reindex.log`, y el `commit_sha` del índice ya no coincide con
   `git rev-parse main`. Por defecto (`[mcp] stale_policy = "warn"`) el RAG sigue respondiendo
   desde el commit indexado, mostrando `abc12345 → def67890` y el comando que lo arregla; con
   `stale_policy = "refuse"` no responde en ese caso.

### Cuándo lanzar cada comando a mano

| Situación | Comando |
|---|---|
| Merge a la rama indexada | **nada** — el hook |
| El hook falló (índice por detrás de la rama) | `novus-rag sync` |
| Commiteaste directo en la rama indexada | `novus-rag update` (o `sync` si moviste ficheros) |
| Quieres frescura continua mientras editas | `novus-rag watch` (opcional) |
| Cambiaste el extractor de UN lenguaje (p. ej. PHP) | `novus-rag relang php` desde la carpeta del proyecto: reprocesa solo esos ficheros indexados (156 ficheros PHP en ~7 min frente a ~86 min de un sync completo). Nunca toca el grafo ni las convenciones |
| Sigues usando el fallback Repomix y lo actualizaste | `python -m pytest test/test_repomix_contract.py` **antes** de fiarte del índice, desde el checkout del repo: `novus-rag sync` usa el empaquetador nativo (`novus_pack`) y lee `repomix-output.xml` solo si `novus_pack` no está disponible |

### Antes de dar por bueno un cambio (sin regresiones)

```bash
novus-rag eval
```

Ejecútalo desde un checkout con los extras dev (`uv sync --extra dev`): pytest y `test/` no están en
el wheel, que muestra un diagnóstico claro en lugar de un traceback.

Corre los tests y `test/eval_local_cases.py`, que lee **tus propias tareas reales** de un fichero
local que nunca se versiona (`~/.novus-rag/casos_reales.json`). Cada caso que arreglas se añade ahí, así
ningún cambio posterior puede romperlo sin que lo notes.

### Lo que Novus Rag mantiene al día por ti

- Editar no desfasa el índice, así que no hace falta un `sync` tras cada tanda de cambios.
- Cambiar de rama no exige reindexar: el RAG te dice qué rama describe.
- Tras un merge el hook actualiza el índice; no hay que hacer nada.

## 🛠️ Comandos de mantenimiento

Mira también la [referencia de comandos](COMMANDS.md).

| Comando | Qué hace |
|---|---|
| `novus-rag list` | Proyectos indexados en la base activa: ramas, chunks y fecha. La base depende del modelo de embeddings. |
| `novus-rag sync` | **Sync completo**: limpia artefactos, extrae el grafo, empaqueta y reindexa todo, por `proyecto::rama`. **No** escribe `CLAUDE.md`: el contrato lo entrega el MCP. |
| `novus-rag update` | **Incremental**: compara el hash de disco con el `file_hash` de LanceDB e indexa SOLO lo que cambió; borra del índice lo que ya no existe en disco. Mismas exclusiones que el sync. Requiere un sync inicial. |
| `novus-rag watch` | Incremental en bucle con debounce (`--debounce`, `--intervalo`, `--once`); vigila exactamente lo que indexa el indexador. |
| `novus-rag clean` | Elimina artefactos locales (`repomix-output.xml`, `.graphify_analysis.json`, `graph.json`). **No** toca `graphify-out/` (la caché del AST del grafo) ni la configuración de los clientes (`.claude/settings.json`, `.claude/settings.local.json`, `.claudecode.json`, `CLAUDE.md`). |
| `novus-rag clean-cache` | **Solo cachés** de la ruta de embeddings activa (embeddings del indexador y del MCP, summarizer, guías de implementación en caché, hashes, log). Detiene el MCP. **El índice queda intacto: no hay que reindexar.** |
| `novus-rag clean-db --yes` | **Destructivo**: borra la base **activa** (la de `novus-rag status --all`) y sus cachés; después hay que reindexar todo. Sin `--yes` solo avisa. |
| `novus-rag restart [--cliente PID]` | Detiene el MCP; se relanza en la próxima consulta. Con `--cliente`, solo el de esa sesión. |
| `novus-rag stats` | Ficheros y tokens estimados del pack nativo actual. |
| `novus-rag skill install --to <destino>` | Instala una copia exacta de la skill `novus-rag` incluida; las copias idénticas no se reescriben y los destinos personalizados se conservan. |

**`clean-cache` o `clean-db`:** usa `clean-cache` para liberar espacio o forzar respuestas frescas
**sin perder el índice**. Usa `clean-db --yes` solo para tirar la base activa entera. Cambiar de
modelo de embeddings **no** requiere borrar nada: cada modelo tiene su propia base.

---

## ⚙️ Configuración

**La lógica vive en el repo** (`novus-rag`, `novus_cli.py`, `novus_pack.py`), no en tu shell. La
configuración va en ficheros:

| Dónde | Qué |
|---|---|
| `~/.novus-rag/config.toml` | Lo escribe `novus-rag init`; un valor suelto se cambia con `novus-rag config set sección.clave valor`. Almacenamiento, embeddings, proveedor de LLM, idioma de salida (`[output] language = "en" \| "es"`, por defecto `en`), exclusiones extra. |
| `~/.novus-rag/workspaces/<nombre>.toml` | Lo que comparte una empresa o workspace (el `[workspace] name` activo). |
| `.novus-rag.toml` (en un proyecto) | Lo que ese proyecto necesite distinto (opcional). |
| `~/.novus-rag/.env` | **Claves** (`OPENCODE_API_KEY_1.._N`, `NOVUS_OPENROUTER_KEY`…). Nunca en `config.toml`. |
| Variables `NOVUS_*` | Siguen funcionando y **ganan** a los ficheros. |

Precedencia: entorno > `.novus-rag.toml` del proyecto > `~/.novus-rag/workspaces/<ws>.toml` >
`~/.novus-rag/config.toml` > valores por defecto. `novus-rag status --all` muestra la configuración efectiva.

Las convenciones del proyecto van en `[conventions] rules` (ver [REVIEW.md](REVIEW.md)). `[memory] enabled = true` permite que guías y revisiones lean tu memoria de Engram, en solo lectura; está apagado por defecto (ver [ENGRAM.md](ENGRAM.md)). Las secciones heredadas `[workflow]` y `[executors]` se ignoran si están presentes y nunca se reescriben automáticamente. `novus-rag mcp-config` instala la skill `novus-rag` por defecto en clientes compatibles sin sobrescribir personalizaciones ni editar `AGENTS.md`, `CLAUDE.md`, `.cursorrules` ni configuraciones personalizadas; `novus_rag_contract()` es el respaldo cuando no hay skill.

**Idioma.** `[output] language` (`en` por defecto, o `es`) decide todo lo que lee una persona o un agente: mensajes de la CLI y del indexador, el contrato del agente, las descripciones de las tools, las respuestas, y los resúmenes y convenciones que escribe el LLM al indexar. Tras cambiarlo, `novus-rag restart`; los resúmenes y las convenciones cambian en el siguiente `novus-rag sync`.

Lo único que necesita tu shell es `~/.local/bin` en el PATH (`install.sh` enlaza ahí `novus-rag`).

### La CLI ve el índice y el MCP lo ve vacío

La CLI y el servidor MCP pueden leer bases distintas aunque ambos estén instalados. `NOVUS_RAG_DB`
es la sobrescritura de almacenamiento de mayor prioridad: si está definida, `storage_uri()` la usa
tal cual (expandida) antes de leer `[storage] uri`, así que no se aplica la ruta por modelo.
`novus-rag mcp-config` imprime el comando del cliente y, con `--home`, una entrada `HOME`; no fija ni
borra `NOVUS_RAG_DB`.

1. Ejecuta `novus-rag status --all` y anota el `HOME` del proceso, `Home Novus Rag`, el directorio de config y
   la base efectiva. Compáralos con el perfil del cliente y el entorno del proceso MCP (`HOME`,
   `NOVUS_HOME`, `NOVUS_RAG_DB`), incluidas las variables heredadas del lanzador. Un perfil/`HOME`
   distinto, `NOVUS_HOME` o un `NOVUS_RAG_DB` antiguo pueden dejar a la CLI y al MCP leyendo
   configuraciones y bases distintas.
2. Retira solo la sobrescritura obsoleta que manda al cliente a la base equivocada. Conserva los
   aislamientos intencionales (`NOVUS_RAG_DB`/`NOVUS_HOME` para un piloto temporal o un índice
   compartido) y haz que ambos lados apunten a la base deseada.
3. Reinicia el proceso MCP (`novus-rag restart` o reinicia el cliente) para que lea el entorno nuevo.
   Después llama a `list_indexed_projects()` antes de reindexar. Si aparece el proyecto esperado, el
   problema era la base o el proceso, no un índice ausente; solo si sigue ausente en la base deseada
   ejecuta `novus-rag sync` (primer índice) o `novus-rag update` (índice existente).

Si una actualización se detiene con `Branch moved during enrichment; rerun novus-rag update.`, la
rama o el `HEAD` del checkout cambiaron mientras se generaban resúmenes/embeddings (el indexador
comprueba ambos antes de publicar cada lote para no mezclar commits). Vuelve a la rama/`HEAD`
deseada y estable (por ejemplo `git switch main`) y ejecuta `novus-rag update` para reanudar desde la
rama que quieres indexar.

### Qué entra en el pack

Cada stack tiene su plantilla (NestJS: `src/`, Laravel: `app/`, `routes/`, `database/migrations/`…).
Además, sea cual sea el stack, entran las carpetas donde un proyecto define sus tablas si existen
(`migrations/`, `db/migrations/`, `database/migrations/`, `database/schema/`, `prisma/`, `sql/`,
`schema/`), y también los documentos Markdown. Las llamadas de nivel superior de un módulo
(`onMounted(...)`, `watch(...)`, `app.use(...)`) se indexan como código, así que una vista que
carga sus datos ahí aparece como llamadora de la función de la API.

### Exclusiones del pack

**Una sola lista** para el pack y el indexador (`sync`, `update`, auto-parche):
`novus_pack.ignore_list()`. Por defecto `novus_pack.DEFAULT_IGNORE` (dependencias, builds, tests,
fuentes, SVG, CSS, changelogs, plantillas de PR, `.gitignore`, `DataFixtures/`, `PHPUnit/`,
`lang/vendor/`, `database/factories/`…). Los service workers (`sw.js`, `service-worker.js`,
`firebase-messaging-sw.js`) son código, no recursos estáticos: se indexan aunque estén en
`public/**`, que sí se excluye. Un repo Symfony (`composer.json` + `src/` + `config/` +
`templates/`) empaqueta también rutas, DI y vistas Twig, no solo `src/`. Cada capa la ajusta en
`[pack]`, de menos a más fuerte:

| Capa | Fichero | Para |
|---|---|---|
| Usuario | `~/.novus-rag/config.toml` | Tus exclusiones personales |
| Empresa / workspace | `~/.novus-rag/workspaces/<nombre>.toml` | Lo que comparte una empresa |
| Proyecto | `.novus-rag.toml` en la raíz del repo | Lo propio de ese proyecto |

```toml
[pack]
ignore_extra  = ["**/legacy/**"]     # añade
ignore_remove = ["**/tests/**"]      # quita una de las anteriores (p. ej. para indexar tests)
# ignore = [...]                     # reemplaza la lista entera desde esta capa
```

El pack también ignora por defecto informes generados, catálogos de traducción, snapshots de tests,
fixtures, datasets, notebooks, salidas de cobertura, apps de ejemplo y suites de integración
(`**/reports/**`, `**/locales/**`, `**/__snapshots__/**`, `**/*.snap`, `**/fixtures/**`,
`**/datasets/**`, `**/coverage/**`, `**/sample/**`, `**/examples/**`, `**/integration/**`…). Estos
patrones se midieron en los proyectos indexados y en los repos públicos fijados: añadían ficheros
y coste de embeddings sin lógica de producto (solo nestjs metía 706 ficheros de `sample/` y 518 de
`integration/`). Si un proyecto guarda código real ahí, quita el patrón en `[pack] ignore_remove`;
son defaults, no bloqueos. Los docs de negocio y las migraciones SQL siguen incluidos porque
contienen reglas y esquema.

`NOVUS_MASTER_IA_IGNORE`, si existe, **reemplaza** todo (compatibilidad). `novus-rag pack --dry-run`
muestra cuántos patrones aplican.

## Detalles de instalación

Esta sección cubre Python soportado, paquetes, qué hace `install.sh`, instalación desde el repo,
dependencias de desarrollo y compatibilidad.

### Matriz de Python medida

| Python | Estado | Evidencia |
|---|---|---|
| 3.11 | No soportado | `uv pip install -r requirements.txt` falla: `numpy==2.5.5` exige Python ≥3.12 |
| 3.12 | Soportado | Suite completa en 3.12.10: 1243 pasadas, 3 omitidas; CLI `--help` e imports OK. Metadatos: `requires-python = ">=3.12,<3.16"`, classifiers 3.12–3.15. |
| 3.13 / 3.14 / 3.15 | Soportado | Matriz de CI y ejecución local en 3.15 |

`init --defaults` sin ninguna clave configura embeddings locales (`nomic-local`) en `config.toml`,
pero no configura un LLM. `sync` necesita un LLM y embeddings y se detiene antes de indexar si
falta alguno, apuntando a `novus-rag init`. Con Ollama en marcha, `doctor` indica
`Ollama + nomic-embed-text: listo`.

### Paquetes

| Paquete | Instalación | Para qué sirve |
|---|---|---|
| **`lancedb`** | `requirements.txt` | Base vectorial local (Apache Arrow). Cada modelo de embeddings tiene la suya (`~/.novus_rag_db_nomic-embed-text`, `~/.novus_rag_db`). Búsqueda vectorial + full-text en la misma consulta. |
| **`openai`**, **`anthropic`** (SDKs) | `requirements.txt` | Clientes HTTP async para OpenRouter, Ollama (compatible con OpenAI) y endpoints compatibles con Anthropic. |
| **`mcp` + `fastmcp`** | `requirements.txt` | Servidor Model Context Protocol sobre stdio. |
| **`tree-sitter==0.27.0`** + **`tree-sitter-language-pack==1.28.0`** | `requirements.txt` | Parser AST multilenguaje (gramáticas modulares). Novus Rag corre en Python 3.12–3.15. |
| **packer nativo** | (incluido en Python) | Empaqueta los ficheros del proyecto en memoria (sin Node ni XML). Es el único empaquetador que usa `sync`; no requiere binario externo. |
| **`graphify`** (opcional) | `install.sh` lo deja en `~/.novus-rag/.graphify-venv/` (o `uv tool install graphifyy` / `pipx install graphifyy`) | Extrae el grafo de dependencias a `graph.json` desde el AST local (sin claves). De ahí salen las comunidades Louvain de los chunks `architecture`. Va en su propio venv porque necesita un tree-sitter más nuevo; por eso no es dependencia PyPI de `novus-rag`: sin él el índice sigue respondiendo y `doctor` muestra un aviso (no un fallo). |
| **`ruff`** | `brew install ruff` / `pipx install ruff` | Verificador de Python que ejecuta `review_change` (si falta, usa `mypy`). Global, se resuelve por el PATH. |

> ℹ️ Las gramáticas de tree-sitter son modulares (`tree-sitter-language-pack`) y el extractor mantiene paridad con el conjunto fijado. Usa `tree-sitter-language-pack`, no `tree-sitter-languages`.

### install.sh e instalación desde el repo

O desde el repo (desarrollo):

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
```

`install.sh` crea los venvs bajo `~/.novus-rag` (Python 3.13 con `uv`), instala los requisitos del
checkout (`requirements-dev.txt` si existe; si no, `requirements.txt`), instala `graphify` en su propio venv (`~/.novus-rag/.graphify-venv/`), enlaza
`novus-rag` en `~/.local/bin` y lanza `novus-rag init`, un
**asistente interactivo** que pregunta idioma, proveedor de LLM, claves, embeddings y workspace
(sin terminal interactiva escribe la plantilla comentada). También pregunta por los extras
(hooks de Git y paquetes opcionales, descritos en [INSTALL.md](INSTALL.md)), incluso cuando
conservas tu configuración.

**Reinstalar o actualizar es seguro.** Con una instalación existente, `install.sh` reutiliza el venv,
actualiza dependencias y la CLI, y **no toca** tu configuración, tus claves ni tu índice (base
vectorial, hashes, cachés). `novus-rag init` pregunta antes de reconfigurar (Enter = no); si dices que
sí, parte de tu configuración actual (Enter conserva cada valor, lo no preguntado se mantiene y guarda
una copia `.bak`) y avisa si cambiar de embeddings te llevaría a otra base.

### Dependencias de desarrollo

El paquete publicado instala solo dependencias de ejecución. Para las pruebas, crea un entorno de desarrollo desde el checkout:

```bash
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python -m pytest test
```

`pip install '.[dev]'` instala las mismas herramientas de prueba con el paquete; `uv run pytest test` usa el grupo de dependencias de desarrollo. Las dependencias nativas conservan versiones exactas; los rangos de SDK permiten actualizaciones compatibles, pero solo están probadas las versiones registradas en una validación.

### Compatibilidad

- **Python** 3.12–3.15 (gestionado automáticamente por `uv`; no se requiere Python del sistema) · **SO**: macOS (validado en Apple Silicon), Linux
- **Embeddings**: OpenCode Gemini 3072d (por defecto), `nomic-embed-text` (768d, Ollama
  gratis/offline) u `openai/text-embedding-3-small` (1536d, OpenRouter)
- **LLM**: OpenCode (`hy4-flash` → `deepseek-v4.1-flash`, ambos de pago), OpenRouter o cualquier endpoint compatible
  con Anthropic
- **tree-sitter**: `0.27.0` + `tree-sitter-language-pack` `1.28.0` (modular; Novus Rag corre en Python 3.12-3.15)

## Modelos de chat: principal, respaldos y cuentas (OpenCode)

Con `provider = "opencode"` el RAG llama a OpenCode directamente (`llm.py`), sin intermediarios.

**Valores por defecto** — en `novus_config.py`, `[llm]` usa por defecto `provider = "opencode"`, `model = "opencode-go/hy4-flash"` y `fallback_models = ["opencode-go/deepseek-v4.1-flash"]`. `primary_timeout` vale `None` por defecto: no se impone plazo al modelo configurado salvo que quien llama defina un plazo explícito. Las variables de entorno ganan al fichero.

**Claves** — `~/.novus-rag/.env` (permisos 600):

```bash
OPENCODE_API_KEY_1=...
OPENCODE_API_KEY_2=...
# OPENCODE_API_KEY_3=...   ← añade las cuentas que tengas; el número es el orden
```

`OPENCODE_API_KEY` sin número cuenta como la 1, un hueco en la numeración no corta la lista, y una variable de entorno con el mismo nombre gana al `.env`.

**Modelos** — en `~/.novus-rag/config.toml` (`[llm]`); el equivalente en variables de entorno gana al fichero:

```bash
export NOVUS_LLM_PROVIDER="opencode"
export NOVUS_LLM_MODEL="opencode-go/hy4-flash"
export NOVUS_LLM_FALLBACK_MODELS="opencode-go/deepseek-v4.1-flash"
export NOVUS_LLM_PRIMARY_TIMEOUT="240"  # plazo opcional por intento; sin definir por defecto
# Endpoints (rara vez hace falta): free en /zen/v1, Go en /zen/go/v1
export NOVUS_OPENCODE_FREE_URL="https://opencode.ai/zen/v1/chat/completions"
export NOVUS_OPENCODE_URL="https://opencode.ai/zen/go/v1/chat/completions"
```

Los modelos cuyo nombre termina en `-free` se sirven en `/zen/v1`; los `opencode-go/*` en `/zen/go/v1`, con las mismas claves. `llm.py` elige la ruta por modelo.

**Orden de respaldo: modelo × clave.** En `llm.py` la cadena es modelo × clave: cada modelo prueba las claves configuradas en orden (`K1 -> K2 -> ...`) antes de pasar al siguiente modelo. Cada intento tiene su plazo cuando se configura uno, y la primera respuesta válida se devuelve en cuanto llega. Según el error, esa clave/modelo queda en pausa:

| Error de OpenCode | Qué significa | Pausa |
|---|---|---|
| 429 `rate_limit_error` | demasiadas peticiones por minuto | **20 s**; si toda la cadena está así, **espera y reintenta** en vez de rendirse |
| 429 `FreeUsageLimitError` | límite de uso free informado por OpenCode | 1 h, **para todas las entradas free** |
| 429 `GoUsageLimitError` | límite de uso informado por OpenCode | 1 h |
| 401 / 403 | clave inválida o revocada | 1 h |
| sin respuesta en el plazo explícito | modelo lento o caído | **120 s** (`NOVUS_LLM_TIMEOUT_COOLDOWN`), incluso si el presupuesto de quien llama es menor que `PRIMARY_TIMEOUT` |

**Un timeout del proveedor no es cuota agotada.** Un modelo que no responde dentro de un plazo explícito queda enfriado; la siguiente consulta falla en milisegundos con "the whole model chain is cooling down" en vez de esperar otra vez. El mensaje distingue `did not answer within the timeout (not a quota error)` de una cuota agotada real. El triage no escala el plazo del socket ni del `wait_for` con el tamaño del lote: el modelo configurado se espera todo lo que tarde, y la cancelación del cliente sigue llegando al llamador. Véase `docs-es/internals/TIMEOUTS.md` para los plazos opcionales y los límites concretos del proveedor y del cliente.

**Paralelismo.** En modo OpenCode `parallel_limit()` en `llm.py` limita las llamadas concurrentes del indexador a `NOVUS_OPENCODE_MAX_PARALLEL`, por defecto **8**, nunca por encima del límite de quien llama.

**Qué cuenta y modelo responden.** Cada salto de la cadena queda en el log (por stderr):

```
⚠️ LLM opencode:hy4-flash#1 not available in time; using opencode:hy4-flash#2.
```

`#N` es el número de la clave. Sin ninguna línea así, responde el primer eslabón (el modelo primario configurado con la clave 1). Para contarlo en un sync: `grep -o "using opencode:[^ ]*" <log> | sort | uniq -c`.

**Si fallan todas las cuentas**, el error dice por qué, cuenta por cuenta, y sugiere añadir otra `OPENCODE_API_KEY_N` o esperar a que se restablezca el límite.

El grafo se extrae del AST sin LLM. Cambiar de modelo o de cuentas no requiere reindexar; reinicia el MCP (`novus-rag restart`). Los embeddings Nomic y su base son independientes de esta elección.

Las actualizaciones incrementales reutilizan el grafo si no cambia el contenido del código fuente. Se excluyen las copias de empaquetado Python en build/lib. El pre-commit revisa cambios, el pre-push lanza la actualización tras un push confirmado y los hooks de commit/merge/rebase actualizan el índice. Un commit directo en la rama indexada también lo refresca.

Las releases se construyen en un directorio nuevo. Antes de publicar se verifican ambos archivos, se excluyen ficheros de benchmark de los mantenedores que no están publicados y restos de build, y se prueban la CLI instalada y el generador de demo fuera del checkout.

## Medición local de consumo

Define `NOVUS_USAGE_LOG=/ruta/absoluta/usage.jsonl` para registrar las peticiones al
proveedor localmente. `NOVUS_USAGE_PHASE` etiqueta la ejecución; el indexador separa
grafo y código, y las llamadas de chat identifican resúmenes del grafo, de archivos,
triage y respuesta final. Se guardan tokens/caché, coste y `opencode.allowance` cuando
el proveedor los reporte, duración, fallos y tamaño de lote. No se guardan prompts,
respuestas, credenciales ni mensajes de error. Un coste ausente es **desconocido**,
no significa gratis. Una respuesta de Go puede reportar coste API cero y consumir el plan;
sin allowance reportado o lecturas de Console antes/después, esa cuota es desconocida.
El log tiene permisos 0600 y no se envía a ningún servicio.

`NOVUS_TELEMETRY=0` desactiva para un proceso los contadores locales de cumplimiento y las
muestras de latencia (equivalente a `[telemetry] enabled = false` en `config.toml`). Las pruebas
A/B controladas lo usan para que el brazo medido no escriba telemetría mientras el arnés registra
su propio ledger.

Cada fila lleva además `caller_consumed`: `false` cuando el proveedor respondió pero
quien llamó ya había abandonado por un plazo o una cancelación (sus tokens siguen
contando: el gasto ocurrió, pero el resultado de quien llamó no es un éxito), y `null`
cuando el worker no puede probar que se consumió. El código de producción **no** escribe
`true` actualmente: sólo lo registran pruebas o simulaciones explícitas, así que un
`caller_consumed_requests` distinto de cero marca procedencia, no demuestra que las
respuestas reales se consumieron. La atribución es mejor esfuerzo: un worker que registró
antes de ver la cancelación no puede reclasificarse después.

`summarize()` informa `coverage.caller_consumed_requests` y
`coverage.caller_abandoned_requests`. Avisa cuando hay respuestas abandonadas, cuando no
se reportó consumo, cuando los tokens cubren sólo algunas peticiones y cuando coste o
allowance están parciales. Un campo ausente es **desconocido**, nunca cero ni gratis;
compara ejecuciones sólo después de leer esos avisos. Un lote cuyas respuestas se
abandonaron no es el mismo resultado que uno cuyas respuestas se consumieron, aunque los
totales de tokens coincidan.

El triage de consultas registra su resultado de forma explícita: un plazo explícito del
usuario o un timeout de proveedor envuelto es `TRIAGE_TIMEOUT` — un timeout que llega a
`llm.complete` conserva `cause=timeout` en el error agregado, incluso cuando la cadena
termina en una pausa por timeout —; un modelo no disponible o rechazado es
`TRIAGE_SIN_LLM`, y cualquier otra excepción es `TRIAGE_ERROR`. Una cadena que mezcla
timeouts con fallos de cuota, ritmo o autenticación no es un timeout puro y no se informa
como tal. Los tres marcan el lote como baja confianza y nunca se guardan como score. Una
fila correcta de `TRIAGE_USAGE` registra el tamaño del lote y del prompt, `max_tokens` y
`timeout=none` (`timeout=<valor>s` sólo si el usuario lo definió). `TRIAGE_RESULT` registra
los tokens de salida reportados y el tiempo transcurrido, para atribuir la latencia desde
tu propio log. Aquí no se afirma ningún tiempo ni resultado de A/B, no se impone plazo al
modelo y ninguna línea de log contiene el prompt ni el texto crudo del error del proveedor.

Las pruebas simuladas/offline usan `NOVUS_USAGE_MODE=simulated` y un log separado de
las peticiones reales: sus tokens ficticios no representan consumo facturado.
Instalación/descargas, CPU, memoria y tiempo total se miden aparte en el ejecutor del
experimento. El resumen se obtiene con
`python -c 'import novus_usage; print(novus_usage.summarize("/ruta/absoluta/usage.jsonl"))'`.

La actualización incremental conserva activa la caché SQLite de embeddings. Guarda
cada lote exitoso antes de publicar, para reutilizar sus vectores si falla la
preparación posterior. No purga la caché de archivos que no hayan cambiado.
Las comunidades del grafo usan identidades estables y firmas completas: renumerarlas
no obliga a pagar otra vez sus vectores y resúmenes. Los cambios fuera de los miembros
y dependencias mostrados, o en líneas de origen, sí invalidan la evidencia. Las
comunidades antiguas sin firma completa se regeneran una vez por seguridad.

## Piloto de Novus Rag dentro de otro harness

Usa `list_indexed_projects()` primero: el nombre indexado no es necesariamente el nombre del
repo en GitHub: se indexa con el nombre del proyecto, no con el nombre del repositorio. Un proyecto
inexistente ya lista los candidatos válidos.

Para un piloto aislado: apunta `NOVUS_HOME` y `NOVUS_RAG_DB` a un directorio temporal, pon
`NOVUS_TELEMETRY=0` y `NOVUS_USAGE_LOG` a un ledger privado, y no instales los hooks de git (o
desinstálalos antes). Si el host permite listas blancas, expón solo las tools de consulta.
El usuario decide el flujo; los límites operativos y la delegación pertenecen al cliente y su harness, no al MCP ni a la skill, y el cliente controla su propio flujo y sus reintentos. Las sondas son opcionales y Novus Rag solo aporta evidencia.

Compara la misma tarea, modelo y commit inicial con y sin índice. Mide recuperación fría y
caliente, tokens de entrada, bytes de contexto y cuántas veces se releen archivos. El índice es
un mapa del estado **commiteado**: con worktrees o cambios sin commitear, vuelve a leer el
`path:line` exacto antes de editar. En esa comparación `rg`/`fd` es la línea base más rápida para un
fichero conocido; con ruta o símbolo conocido `literal=True` devuelve el texto indexado en ~1 s sin
llamada al modelo. Novus Rag está pensado para preguntas que cruzan capas o proyectos.

