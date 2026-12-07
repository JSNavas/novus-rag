# 🧠 Novus Rag

> **Mira qué puede afectar un cambio de código —rutas, llamadores, tablas y reglas— antes de que tu agente edite.**

Novus Rag es un servidor MCP que analiza tus repositorios y entrega a OpenCode, Codex, Claude Code,
Antigravity y otros agentes un mapa estructural del código: dependencias reales, rutas, tablas, reglas de negocio
documentadas y las convenciones propias del proyecto. Las referencias `path:line` permiten comprobar
la evidencia; algunas señalan un bloque de código en lugar de la sentencia exacta.

No es un buscador de código genérico. Cuando cambias de proyecto o empiezas una tarea, le dice al
agente qué debe modificar y qué puede romperse; con la memoria opcional de Engram también recupera
decisiones y tareas pendientes de sesiones anteriores. README en inglés: [README.md](https://github.com/JSNavas/novus-rag/blob/main/README.md).
Empieza por el [Inicio rápido](#inicio-rápido).

![Novus Rag: instalación limpia, índice aislado y una tarea MCP real de OpenCode](https://raw.githubusercontent.com/JSNavas/novus-rag/main/docs/img/demo-en-clean.gif)

*Procedencia: el comando visible es exactamente `uv tool install novus-rag` (sin opciones), pero
resuelve a un wheel compilado localmente a partir de este código —una versión previa a su
publicación, no el paquete publicado en PyPI— mediante un índice de paquetes temporal. La grabación
no muestra texto explicativo; usa un HOME, directorio de herramientas y base de datos aislados y una
clave real (solo cuenta 4). No se publica ni se sube nada y no se cambia ninguna configuración
global.*

La grabación muestra el comando exacto `uv tool install novus-rag` (sin opciones), `init`, `doctor`
(pasa de verdad), `sync --wait` de tres proyectos de ejemplo generados (`bench-web`, `bench-gateway`,
`bench-api`) —la cobertura semántica termina al 100 % con llamadas reales de embeddings, no es una
promesa en segundo plano; durante una sincronización progresiva puede mostrar un 0 % transitorio
hasta que terminen los embeddings—, después `status`, `list`, `mcp-config opencode` y una
llamada real a `analyze_implementation_task` a través del servidor MCP de OpenCode. El índice y sus
embeddings se construyen en directo en la grabación, no están preparados de antemano; el coste
inicial de indexación se mide aparte. Si el proveedor devuelve un error real 429/cuota, la
sincronización y la grabación fallan a la vista: nunca se presentan como una llamada MCP correcta.
La respuesta es una guía consolidada con el contexto disponible —no garantiza que un único fichero
contenga todo; lista lo que encontró y lo que falta. La grabación y los datos de ejemplo están en
inglés, salvo las etiquetas bilingües del asistente (por ejemplo `Language / idioma (en/es)`) y los
identificadores de modelo, rutas y URL reales, que aparecen tal cual. El [evaluador público](https://github.com/JSNavas/novus-rag/blob/main/docs-es/EVALUATION.md)
mide cobertura de archivos y anclas de código sin depender de nuestro benchmark privado.

## En qué somos mejores

- **Impacto entre repositorios:** un cambio que empieza en una pantalla Vue, cruza el gateway y termina en un método de la API, su tabla y su regla.
- **La cadena de rutas:** llamada del frontend → ruta pública del gateway → ruta del backend → handler, con evidencia `ruta:línea`.
- **Base de datos y reglas:** qué tablas lee o escribe el cambio, la entidad/esquema y las reglas de negocio documentadas que lo condicionan.
- **Convenciones del proyecto:** naming, capas, logging y DTOs medidos sobre el código real del proyecto.
- **Memoria:** decisiones y tareas aplazadas recuperadas entre sesiones con Engram.
- **Un modelo pequeño con mejor contexto:** un modelo barato puede planificar con el mapa en vez de pagar por redescubrirlo con grep y lecturas de archivos.

No es un buscador de código genérico ni un trazador en ejecución: el mapa es estático y depende de un índice fresco. Para un repositorio pequeño y uniforme, leer directamente puede bastar. El valor crece con varios repositorios, rutas, tablas y convenciones.

## Ejemplo ilustrativo

Pide “modifica la política de cancelación de pedidos”. Novus Rag devuelve los métodos implicados, sus
llamadores y las rutas expuestas, las tablas que el cambio lee y escribe, las reglas documentadas y
los tests relacionados (encontrar un fichero no demuestra cobertura) — antes de que el agente edite
un fichero. Es un ejemplo condensado, no una transcripción capturada.

```text
TAREA: modificar la política de cancelación de pedidos
PROYECTO: orders-api (main)
RUTAS: PATCH /orders/:id/cancel -> OrdersController.cancel [src/orders/orders.controller.ts:84]
LLAMADORES: OrdersService.cancel [src/orders/orders.service.ts:132], PaymentsClient.refund [...]
TABLAS: orders (status, cancelled_at), order_lines (lectura), refunds (insert)
REGLAS: docs/ORDERS.md#cancellation (ventana de 30 días)
TESTS RELACIONADOS: src/orders/orders.service.spec.ts
```

El agente edita solo las rutas confirmadas. Después, `review_change` ejecuta el compilador o linter
del proyecto y comprueba el patrón de nombres, seguridad y operación; además lista otros llamadores
y los tests que no se tocaron.

**Hecho significa que pasa la sonda.** Al abrir una tarea, el agente define una sonda ejecutable (un
comando o consulta más un marcador esperado) con `verify_task(ticket, checks=[...])`; su primera
ejecución debe fallar. Tras editar, `review_change(paths, ticket)` corre la revisión estática y la
misma sonda, y `verify_task(ticket)` debe devolver PASS antes de `update_subtask(status="done")` —
los tests en verde no bastan. En frontend la sonda comprueba comportamiento — test de
componente/route/action, fetch mockeado, aserción de índice o aprobación humana para un cambio
puramente visual —, nunca un snapshot ni un build a secas; `verify_task` los rechaza.

**Antes de planificar, comprueba si ya existe.** Con `role="planner"`, si un método de dominio ya
implementa la tarea, `analyze_implementation_task` no arma el plan de 9 puntos: devuelve el símbolo,
la evidencia literal y la pregunta *«¿es esto lo que querías o algo adicional?»*. El agente te
pregunta antes de escribir nada.

## Inicio rápido

**Qué necesitas:** `uv` (instala la CLI), `git` y un cliente MCP. **OpenCode es el cliente recomendado**; Claude Code, Codex, Cursor, Antigravity y Pi también funcionan. También necesitas un proveedor de modelos: **OpenCode es el recomendado** y el valor por defecto interactivo porque una cuenta cubre el LLM y los embeddings Gemini. `novus-rag init` pide la clave. Sin terminal interactiva (o con `init --defaults`) y sin clave de OpenCode, `init` escribe el perfil local gratuito `nomic-local` (Ollama + `nomic-embed-text`).

**Si no sabes qué opción elegir en `init`:** elige **1) OpenCode** y **1) OpenCode Gemini 3072d** en embeddings. Es el valor medido por defecto. Si no tienes clave de OpenCode, elige el perfil local (`nomic-local` + Ollama) cuando el asistente ofrezca embeddings.

**PyPI, sin clonar — OpenCode primero:**

```bash
uv tool install novus-rag
novus-rag init
novus-rag doctor
novus-rag mcp-config opencode     # recomendado
novus-rag mcp-config codex        # Codex
novus-rag mcp-config claude       # Claude Code
novus-rag mcp-config antigravity  # Antigravity
novus-rag mcp-config pi           # Pi (pi.dev)
# otros clientes: cursor, gemini, claude-desktop
cd /ruta/a/tu-proyecto && novus-rag sync
novus-rag list
novus-rag ask "¿qué afecta cambiar el endpoint de pedidos?"
```

> `uv tool install` usa el `python3` por defecto que encuentre. Novus Rag soporta **Python 3.13–3.15**; si tu intérprete por defecto queda fuera de ese rango, fija uno soportado (sin `--force`): `uv tool install --python 3.15 novus-rag` (o `3.13`/`3.14`).

**Al terminar deberías ver:** `doctor` con todos los checks obligatorios ✅ (Graphify puede mostrar un ⚠️ opcional en una instalación de PyPI: lo único que falta son las comunidades del grafo, y el aviso imprime el comando para instalarlo); `list` mostrando tu proyecto y su rama; y `ask`/`task` devolviendo una respuesta con referencias `path:line`. Si `doctor` marca un ❌, imprime el comando exacto para corregirlo.

**Desde el repo (desarrollo):**

```bash
git clone https://github.com/JSNavas/novus-rag.git
cd novus-rag && ./install.sh
novus-rag mcp-config opencode     # recomendado
novus-rag mcp-config codex        # Codex
novus-rag mcp-config claude       # Claude Code
novus-rag mcp-config antigravity  # Antigravity
novus-rag mcp-config pi           # Pi (pi.dev)
cd /ruta/a/tu-proyecto && novus-rag sync
```

`sync` es progresivo: el índice estructural (AST, esquema, reglas de negocio) se puede consultar en
torno a un minuto (READY); los embeddings, resúmenes, grafo y convenciones siguen en segundo plano
(COMPLETE) y una ejecución interrumpida se reanuda donde se quedó. `novus-rag status` muestra el
hito, la cobertura semántica por proyecto y si el segundo plano sigue vivo.

## Pruébalo sin tocar tu instalación

Puedes indexar un proyecto exactamente como un usuario nuevo, en un venv, home y base de datos
aislados. No se escribe nada en `~/.novus-rag` ni en tu índice actual:

```bash
root=$(mktemp -d)
uv venv "$root/venv"
uv pip install --python "$root/venv/bin/python" novus-rag
export NOVUS_HOME="$root/home" NOVUS_RAG_DB="$root/db"
mkdir -p "$NOVUS_HOME"
cd /ruta/a/tu-proyecto
"$root/venv/bin/novus-rag" init        # idioma, proveedores y claves solo para esta demo
"$root/venv/bin/novus-rag" sync --wait
"$root/venv/bin/novus-rag" ask "¿dónde está la lógica de facturación?"
```

Engram es opcional: instálalo con `brew install gentleman-programming/tap/engram` (o Go) y el
asistente activa la memoria; sin él el RAG funciona igual. Guía completa:
[docs-es/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INSTALL.md#demo-como-usuario-nuevo).

## Actualizar

Actualiza la herramienta desde PyPI; tu cliente MCP solo necesita reiniciarse:

```bash
uv tool upgrade novus-rag
novus-rag doctor
```

Si uv dice que ya está actualizado pero existe una versión nueva, fuerza el refresco de metadatos:

```bash
uv tool install --reinstall --force --refresh novus-rag
```

Desde un checkout del repositorio, actualiza y reinstala:

```bash
git pull && ./install.sh
```

Después de actualizar, ejecuta `novus-rag restart` para que cada cliente arranque el servidor nuevo.
Si la release cambió el modelo de embeddings o el formato del índice, ejecuta un `novus-rag sync`
completo: un índice usa un solo modelo y dimensión. Una actualización normal de código solo necesita
`novus-rag update`.


Si falla un proveedor durante `novus-rag update`, se conserva el índice anterior de archivos: los
cambios y borrados se publican juntos cuando termina la preparación. La cuota agotada detiene nuevas
peticiones de embeddings en esa ejecución; un 429 transitorio respeta `Retry-After` y se reintenta una vez.
Las credenciales de embeddings OpenCode admiten claves numeradas como `OPENCODE_API_KEY_4` (primero el
número configurado más alto); `NOVUS_EMBED_API_KEY` permite elegirla explícitamente. Se conservan modelo y dimensión.
Ni las consultas ni la indexación imponen plazo al modelo configurado: el triage, el resumidor
y los resúmenes de la indexación esperan lo que el modelo tarde. La cancelación del cliente, los
errores del proveedor y las pausas compartidas por cuota o frecuencia siguen funcionando, y nada
se guarda ni se cachea como completo si una respuesta quedó cortada. Solo existe un plazo finito
si defines explícitamente `query_timeout`, `primary_timeout` o una de las claves de indexación
(`api_timeout`, `intent_timeout`, `conventions_timeout`); véase
[docs-es/TIMEOUTS.md](docs-es/TIMEOUTS.md) para los límites del proveedor y del cliente.

## Trabajo entre proyectos

Es uno de sus diferenciales más claros. El índice sigue una ruta
desde el frontend, a través del gateway, hasta el servicio y las tablas que escribe, incluyendo los
llamadores del otro lado y las tablas compartidas.

Cuando dos proyectos usan la misma tabla o se llaman por HTTP, la respuesta dice qué proyecto es
dueño de la operación y qué lado la consume. La memoria opcional de Engram añade las decisiones
detrás de esa frontera: qué proyecto es el front de qué back y por qué existe la separación.

## Qué viene de dónde

| Fuente | Qué aporta | ¿Necesita LLM? |
|---|---|---|
| Índice estructural (AST + grafo) | dependencias, rutas, tablas, llamadores, cuerpos literales, patrones de nombres | No |
| Pasada LLM | resúmenes de ficheros, convenciones, secciones de reglas de negocio | Sí |
| [Engram](https://github.com/Gentleman-Programming/engram) (opcional) | tareas y su estado, decisiones, convenciones del usuario, relaciones entre proyectos | No |

Los hechos literales siempre llevan un `path:line`. Lo que escribió un modelo va marcado como tal, y
una regla del usuario guardada en Engram gana sobre el patrón medido en el código. Esa separación es
deliberada: puedes distinguir qué se extrajo, qué se infirió y qué configuraste. El procesamiento
depende de los proveedores de LLM **y embeddings** que elijas; ambos pueden ser locales cuando el
proveedor lo permita. Solo sale de la máquina lo que reciben esos endpoints. Ver
[SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Frescura y confianza

El índice describe una rama commiteada, no tu working tree. La cabecera de la respuesta dice qué rama
y commit usó, y cuándo ya no coinciden con la realidad.

| Situación | Qué dice la respuesta | Qué hacer |
|---|---|---|
| Índice en la punta de la rama | RAG fresco | confiar |
| Ficheros sin commitear en la rama indexada | RAG fresco + lista de ficheros | releer solo esos ficheros antes de editar |
| Otra rama | otra rama, verificada contra el índice | usarla como referencia |
| La punta se movió sin reindexar | sin respuesta, con ambos commits | `novus-rag update` o `sync` |

## Cuándo usarlo

Úsalo cuando el proyecto tenga dependencias reales entre módulos o servicios, reglas documentadas o
convenciones que el agente rompe con frecuencia. Las tareas repetidas en el mismo código base son
las que más se benefician, porque el índice y la memoria ya están preparados.

Puede no compensar en un repositorio pequeño y uniforme, una edición puntual o un código sin
documentación ni convenciones que proteger. El tamaño por sí solo no lo decide: el uso repetido, las
reglas complejas y el coste de que un agente rompa convenciones pesan más que el número de ficheros.

## Stacks y límites

Validado con tareas reales: NestJS, Symfony, Laravel (+ DDD), Remix, Vue y KrakenD. También indexados,
pero aún sin validar con la misma batería: Next.js, React Router 7, React, Angular, Nuxt, Svelte,
Express, Fastify, Python y Rust.

La matriz completa y qué significa cada nivel está en [docs-es/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/STACKS.md). El
índice no es un compilador ni un trazador de ejecución: lee el repositorio, su AST, su grafo y sus
reglas documentadas; no ejecuta la aplicación.

## Benchmark

Son mediciones sobre las tareas demo del propio repositorio, no una promesa universal:

| Lo que midió la ejecución | Resultado |
|---|---|
| Modelos que se detuvieron ante una tarea aplazada por la memoria (7 de 7) | 7 / 7 |
| Feature de registro de actividad: 11 ficheros, compilada, revisada y fusionada, con un modelo pequeño | 0 $ en esa ejecución |
| Modelos pequeños que alcanzaron la calidad de un modelo grande en las mismas tareas | los 7 |
| Tarea de envío, solo plan: mediana de 3 ejecuciones, con vs sin RAG | 10 s (8–14) / 382 tokens de salida vs 22 s (21–30) / 1.257; 3/3 ejecuciones 5/5 |

La última fila es la mediana de tres ejecuciones por lado tras corregir la detección de la ruta
que falta. Las seis respuestas puntúan 5/5 en las mismas cinco comprobaciones; RAG es ~2,2x más
rápido, usa ~3,3x menos tokens de salida, hace una llamada MCP y lee cero ficheros, mientras que sin
RAG hace 11 llamadas de shell (rango 8–23). Sin RAG usa menos tokens de entrada frescos (13.509 vs
18.461), pero mucho más contexto total (57k vs 29k). El índice estaba preparado y la guía en caché;
prompts, datos por ejecución y límites: [docs-es/COMPARATIVE.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMPARATIVE.md).

Las ejecuciones antiguas de esa tabla usaron modelos gratuitos (`beam-free`, `hy4-flash-free`) servidos por OpenCode en su
ruta free (`/zen/v1`), no OpenCode Go; `beam-free` en concreto fue retirado (HTTP 410). El default es
free primero: `hy4-flash-free` y después el de pago `hy4-flash`. La capa gratuita es un único cubo
por máquina, así que la cadena lleva un solo modelo free; los embeddings locales siguen siendo
gratis. Método y condiciones: [docs-es/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md).

### Límites y transparencia

- El índice se prepara antes de la tarea. Los 8 s no incluyen la primera construcción, que cuesta
  minutos; los resúmenes y las convenciones siguen en segundo plano cuando el índice estructural ya
  está listo.
- Las guías se cachean por texto de tarea e índice. En caliente es rápida; una guía en frío de la
  misma tarea tardó 28 s. El uso repetido compensa; la primera ejecución puede no hacerlo.
- Una respuesta MCP tiene tope (38 KB en esta comparación) y dice qué recortó. Una guía recortada
  puede perder un fichero; el agente debe pedir el resto o declarar un hueco.
- Algunas tareas normales no son más baratas en tokens. En esta ejecución RAG usó más tokens de
  entrada frescos que sin RAG (18.718 vs 12.680) porque la guía es grande.
- Una ejecución por lado, sin media. Los tokens salen de los eventos `step_finish` de OpenCode.
- La comparación antigua de la tarea aplazada es una demo de comportamiento, no un benchmark de
  coste: su ejecución sin RAG se cortó y el arnés es privado. No se usa para los números de arriba.

## Avanzado

<details>
<summary><b>Planificador y subagentes</b></summary>

Un planificador puede dividir una feature en subtareas, cada una con su guía en caché, y pasarlas a
subagentes que corren en sus propios hilos y copias del proyecto. Roles, tickets, la guía cacheada y
el estilo de commit viajan en el encargo. Los subagentes hacen commit en su propia rama y nunca
mergean a la rama principal.

Ver [docs-es/ORCHESTRATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ORCHESTRATION.md).

</details>

<details>
<summary><b>Detalles de la memoria (Engram)</b></summary>

Engram guarda tareas y su estado, aplazamientos, decisiones, tus convenciones y relaciones entre
proyectos. Novus Rag lo lee y escribe con `remember`, `forget` y `project_memory`; el MCP propio de
Engram es opcional para inspeccionarlo directamente.

Ver [docs-es/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ENGRAM.md).

</details>

## Documentación

| Doc | Qué encontrarás |
|---|---|
| [docs-es/INSTALL.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INSTALL.md) | Requisitos, proveedores, registro del MCP, verificación, problemas comunes |
| [docs-es/OPERATIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/OPERATIONS.md) | Flujo diario, frescura y hooks de git, configuración por capas, exclusiones |
| [docs-es/STACKS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/STACKS.md) | Stacks y lenguajes soportados |
| [docs-es/COMMANDS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMMANDS.md) | Referencia de comandos |
| [docs-es/ARCHITECTURE.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ARCHITECTURE.md) | Componentes, tipos de chunk, los seis pilares, pipeline, detección de stack |
| [docs-es/MCP-TOOLS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/MCP-TOOLS.md) | Las doce tools, modos y catálogo de intents |
| [docs-es/ORCHESTRATION.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ORCHESTRATION.md) | Un planificador y sus subagentes: roles, tickets, la guía en caché |
| [docs-es/BENCHMARK.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/BENCHMARK.md) | Modelos pequeños como ejecutores, con y sin el RAG |
| [docs-es/AGENT-CONTRACT.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/AGENT-CONTRACT.md) | El contrato que sigue cada agente, marcas de garantía |
| [docs-es/INTERNALS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/INTERNALS.md) | Protección contra cuelgues, cachés versionadas |
| [docs-es/ENGRAM.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/ENGRAM.md) | Memoria opcional entre sesiones |
| [docs-es/DECISIONS.md](https://github.com/JSNavas/novus-rag/blob/main/docs-es/DECISIONS.md) | Los porqués no obvios, con mediciones |

## Compatibilidad

- Python 3.13-3.15 · macOS y Linux
- Cualquier cliente compatible con MCP por stdio. `novus-rag mcp-config` cubre `claude`, `codex`,
  `opencode`, `antigravity`, `pi`, `cursor`, `gemini` y `claude-desktop`.

## Contribuir

Los bug reports con una tarea reproducible son la contribución más valiosa. Mira
[CONTRIBUTING.md](https://github.com/JSNavas/novus-rag/blob/main/CONTRIBUTING.md) y, para seguridad, [SECURITY.md](https://github.com/JSNavas/novus-rag/blob/main/SECURITY.md).

## Créditos

Novus Rag se apoya en dos proyectos open source independientes. [Graphify](https://github.com/Graphify-Labs/graphify) (Apache-2.0) produce el grafo de dependencias del AST local y sus comunidades Louvain, que alimentan la vista de arquitectura cuando Graphify está instalado. [Engram](https://github.com/Gentleman-Programming/engram) es el servidor de memoria opcional para tareas, decisiones y convenciones. Ninguno es obligatorio: sin ellos el índice sigue respondiendo, con las comunidades del grafo o la memoria entre sesiones ausentes, respectivamente.

## Licencia

[MIT](https://github.com/JSNavas/novus-rag/blob/main/LICENSE)
