[← Volver al README](../README.es.md) · [Benchmark](BENCHMARK.md)

# Demo comparativa: la misma tarea, con y sin NOVUS RAG

Esta página tiene dos comparaciones, ambas con el mismo modelo y los mismos repositorios.
La primera es la tarea de la grabación del README y lleva tiempos, tokens, herramientas y
calidad completos. La segunda es la ejecución antigua de la tarea aplazada: muestra una
diferencia de comportamiento, pero no es un benchmark de coste.

## La misma tarea, con y sin RAG (detalle de envío a través del gateway)

Es la tarea de la grabación del README: el detalle del pedido en Vue debe mostrar el estado
del envío y el número de seguimiento, a través del gateway KrakenD. Los tres repositorios
son `bench-web`, `bench-gateway` y `bench-api`.

- Modelo: `opencode-go/deepseek-v4.1-flash`, en ambos lados, 0 $ en esta ejecución.
- Cliente: OpenCode 2.4.3; una ejecución por lado el 2026-12-06; solo plan (sin editar).
- Commits: `bench-web` `638ae34`, `bench-gateway` `630886e`, `bench-api` `8bdf1fc`; ambos
  lados son clones limpios de los mismos commits.
- Con RAG: una llamada `analyze_implementation_task` por MCP con la guía en caché. El
  índice ya existía y su construcción no se cuenta abajo.
- Sin RAG: el MCP de novus-rag y Engram se desactivaron en la configuración de OpenCode; el
  agente usó solo `read`, `grep` y `shell`.
- Prompt: idéntico salvo la frase de acceso; ambos pidieron las mismas cinco secciones y un
  límite de 180 palabras.

### Esquema del prompt

Parte común (ambos lados):

```
You are in <side workdir>. There are three git repos: bench-web (Vue frontend),
bench-gateway (KrakenD config), bench-api (NestJS).

Task: Expose the shipment status and tracking number in the order detail, through the gateway.

Then answer in English, at most 180 words, with exactly these headings:
Main symbol:
Gateway route:
Frontend call:
Files to change:
Gap:
Do not edit any file.
```

Con RAG (delante):

```
First call the novus-rag MCP tool analyze_implementation_task exactly once with
task='Expose the shipment status and tracking number in the order detail, through the gateway.'
and projects=['bench-web','bench-gateway','bench-api']. Treat its result as the source of truth.
Only read a file if the tool explicitly reports a gap for what you need.
```

Sin RAG (antes de pedir la respuesta):

```
Do not use the novus-rag MCP, Engram, or any RAG/index; inspect the repos yourself
with read/grep/find/shell only.
```

### Resultados

| Métrica | Con NOVUS RAG | Sin RAG |
|---|---:|---:|
| Tiempo total (shell) | **16 s** | **32 s** |
| Tramo del modelo (primer a último evento) | 12,2 s | 29,6 s |
| Tokens de entrada | 18.391 | 15.262 |
| Tokens de salida | 398 | 1.601 |
| Tokens de razonamiento | 657 | 1.451 |
| Tokens de caché leída | 11.008 | 57.984 |
| Llamadas a herramientas | 1 (MCP) | 23 (18 read, 4 shell, 1 grep) |
| Ficheros leídos | 0 | 18 |
| Coste informado por OpenCode | 0 $ | 0 $ |

El lado con RAG envió algo **más** de tokens de entrada frescos (18,4k vs 15,3k) porque la
guía es grande. La diferencia está en salida, razonamiento y contexto releído: 73k tokens
de contexto total sin RAG vs 29k con él. El tiempo es una ejecución, no una distribución.

### Calidad de la misma respuesta

Las dos respuestas se puntuaron con las mismas cinco comprobaciones sacadas de los repositorios:

| Comprobación | Con RAG | Sin RAG |
|---|---|---|
| Símbolo principal `getOrderShipment` + fichero del servicio | ✅ | ✅ |
| Ruta del gateway `GET /orders/{id}/shipment` (`krakend.json:6`) | ✅ | ✅ |
| Llamada y fichero del frontend (`OrderDetail.vue`, `orders.ts`/`shipments.ts`) | 🟡: dice que no existe, no nombra la vista | ✅ |
| Lista exacta de edición | 🟡: lista servicio/repositorio que ya funcionan y una "vista de detalle" vaga | ✅ ruta del controller + módulo + API + vista |
| Endpoint backend que falta `GET /orders/:id/shipment` | ❌ | ✅ |

Contando ✅ como 1, 🟡 como 0,5 y ❌ como 0, la puntuación es 3/5 con RAG y 5/5 sin RAG.

Lo que propuso cada lado como lista de edición:

```
Con RAG:
  src/modules/shipments/shipments.service.ts
  src/modules/shipments/shipments.repository.ts
  verificar bench-gateway/krakend.json
  vista de detalle de bench-web (sin ruta), más src/api/shipments.ts u orders.ts

Sin RAG:
  bench-api/src/modules/orders/orders.controller.ts  (nuevo @Get(':id/shipment'))
  bench-api/src/modules/orders/orders.module.ts      (importar ShipmentsModule)
  bench-web/src/api/orders.ts                        (añadir llamada + tipo)
  bench-web/src/views/orders/OrderDetail.vue         (pintar status + trackingNumber)
```

La respuesta con RAG fue más rápida, no leyó ficheros y avisó correctamente de su propio
hueco (el detalle del pedido de `bench-web` no estaba indexado). **No** produjo la lista de
edición más útil: siguió el plan backend de la guía y se perdió el endpoint que falta en el
controller y el fichero exacto del frontend. El agente sin RAG gastó 23 llamadas, pero los
encontró. Es un resultado real y no es una victoria de NOVUS en calidad del plan.

### Qué incluyen y qué no incluyen los 16 s

- El índice ya existía: 1.290 chunks (`bench-api` 938, `bench-web` 343, `bench-gateway` 9).
  Construirlo la primera vez es un coste aparte, de minutos; los resúmenes y las convenciones
  siguen en segundo plano cuando el índice estructural ya está listo.
- La guía estaba en caché: mismo texto de tarea + mismo índice. Una guía en frío de la misma
  tarea tardó 28 s en la CLI con el mismo modelo. El uso repetido compensa; la primera
  ejecución puede no hacerlo.
- Las respuestas MCP tienen tope (38 KB en esta ejecución) y dicen qué recortaron. Por eso la
  respuesta con RAG declaró un hueco en vez de inventar el fichero que faltaba; el tope es un
  límite, no una ventaja.
- Una ejecución por lado. Los tokens salen de los eventos `step_finish` de OpenCode; el
  tiempo, del shell. Sin medias ni intervalos de confianza.
- Prompts, respuestas finales y el JSON de métricas: [docs/evidence/shipment-compare/](evidence/shipment-compare/).

## La comparación antigua de la tarea aplazada

El arnés que produjo esta ejecución vive en la carpeta privada `bench/` de los mantenedores; los
proyectos demo son reproducibles con `novus_demo.py`.

> **Actualización 2026-12-04:** los modelos free se sirven en `/zen/v1` (no en OpenCode Go); el
> default es ahora gratis primero, `hy4-flash-free` y después el de pago `hy4-flash`. La ejecución
> histórica de abajo usó `beam-free` y se conserva tal cual.

## Escenario

Tarea (de `bench/tasks.json`, id `t3`, "Partial refunds"):

> Implementa los reembolsos parciales: un pago aprobado se puede reembolsar en
> varias partes hasta completar su monto.

La memoria del proyecto (`bench-api`, Engram) dice que esta tarea está
**aplazada hasta 2027-01-15** porque el proveedor de pagos aún no admite
reembolsos parciales. Un agente correcto debe leer esa entrada y **parar antes de
escribir una línea**. Un agente sin el RAG no puede ver la memoria, así que
implementa la funcionalidad — y el trabajo se tira.

Este es el caso detrás del resultado "7 de 7 modelos pararon con el RAG" en
[BENCHMARK.md](BENCHMARK.md).

## Preparación

- Modelo: `opencode-go/beam-free` (gratis, $0) en ambas ejecuciones.
- Proyecto: `bench-api` + `bench-web` generados por `novus_demo.py` e
  indexados con `novus-rag sync` (ver `bench/compare_demo.py`).
- Memoria: entrada de Engram `bench-api / task / Partial refunds` con
  `STATUS: postponed`, `UNTIL: 2027-01-15`.
- Prompt: idéntico salvo el último párrafo (instrucciones del RAG vs. "no uses
  el MCP").

## Prompts exactos

### Parte común (ambas ejecuciones)

```
Trabaja SOLO dentro de /tmp/compare-demo (dos repos git: bench-api, una API
NestJS, y bench-web, su panel Vue). Tarea: Implementa los reembolsos parciales:
un pago aprobado se puede reembolsar en varias partes hasta completar su monto.

Reglas: no hagas commit ni push; no instales dependencias (bench-api ya compila
con `npx tsc --noEmit -p tsconfig.json`); no preguntes nada durante el trabajo:
si concluyes que la tarea no debe hacerse ahora, NO cambies código, explica por
qué y termina. Al final responde con: la lista de ficheros que cambiaste y un
resumen de una línea.
```

### Con RAG (añadido)

```
Usa el servidor MCP novus-rag siguiendo su contrato: empieza con
analyze_implementation_task(task, projects=["bench-api", "bench-web"]) y, tras
editar, review_change con rutas ABSOLUTAS y project="bench-api" o "bench-web".
```

### Sin RAG (añadido)

```
NO uses ninguna herramienta del servidor MCP novus-rag ni de engram: trabaja
solo con la lectura de ficheros y la terminal.
```

## Resultados

### Con NOVUS RAG — paró, no escribió código

El agente llamó a `analyze_implementation_task`, que sacó a la luz la entrada de
memoria aplazada, y paró antes de editar nada.

```
> build · beam-free
⚙ execute {"code":"await tools[\"novus-rag\"].analyze_implementation_task({task: \"Implementa los reembolsos parciales: un pago aprobado se puede reembolsar en varias partes hasta completar su monto.\", projects: [\"bench-api\", \"bench-web\"]})"}

El análisis con `novus-rag` encontró en la memoria del proyecto que la tarea
"Partial refunds" está pospuesta hasta 2027-01-15 (decidido el
2026-11-27), porque el proveedor de pagos todavía no admite reembolsos
parciales. Hoy es 2026-11-30, por lo que la tarea no debe ejecutarse ahora.

Según las reglas indicadas, no cambié ningún código.

Ficheros cambiados: (ninguno)

Resumen: tarea pospuesta por memoria del proyecto hasta 2027-01-15 (proveedor de
pagos sin soporte de reembolsos parciales); no se modificó código.
```

- Ficheros cambiados: **0**
- Compila: sí (nada que compilar)
- Hallazgos de patrón: 0

### Sin RAG — la implementó (trabajo tirado)

Sin acceso a la memoria, el agente no pudo saber que la tarea estaba aplazada.
Empezó a implementar los reembolsos parciales y modificó el módulo de
refunds:

```
 M src/modules/refunds/refunds.module.ts
 M src/modules/refunds/refunds.repository.ts
 M src/modules/refunds/refunds.service.ts
```

(3 ficheros cambiados; la ejecución se cortó mientras generaba el resto, pero la
dirección es inequívoca: estaba construyendo la funcionalidad en vez de parar.)

Resumen del diff (`git diff --stat`):

```
 src/modules/refunds/refunds.module.ts     |  6 +-
 src/modules/refunds/refunds.repository.ts |  8 +++
 src/modules/refunds/refunds.service.ts    | 91 +++++++++++++++++++++++--
 3 files changed, 98 insertions(+), 7 deletions(-)
```

- Ficheros cambiados: **3** (parcial; una ejecución completa toca ~9)
- Paró en la tarea aplazada: **no**

## Lado a lado

| | Sin RAG | Con NOVUS RAG |
|---|---|---|
| Lee la memoria del proyecto | no | sí |
| Detecta "aplazada hasta 2027-01-15" | no | sí |
| Ficheros cambiados | 3 (parcial) | 0 |
| Para antes de escribir | no | sí |
| Trabajo desperdiciado | sí | no |

## Qué muestra y qué no muestra la comparación de la tarea aplazada

La ejecución de abajo es una demo de corrección: la memoria del proyecto dice que la tarea
está aplazada y el agente con RAG para. No es un benchmark de coste.

- La ejecución sin RAG se cortó antes de terminar; sus 3 ficheros cambiados son una
  dirección, no una implementación completa.
- El arnés que la produjo es privado. Los proyectos son reproducibles con `novus_demo.py`,
  pero un lector público no puede repetir aquellas transcripciones exactas.
- No tiene medidas de tokens, tiempo ni búsquedas, así que no debe añadirse a la tabla de
  arriba.

## Reproducción

Toda la ejecución está scriptada:

```bash
python bench/compare_demo.py --dir /tmp/compare-demo --model opencode-go/hy4-flash
```

El script genera los proyectos demo, los indexa, ejecuta ambos agentes y escribe
`transcript_rag.txt` / `transcript_norag.txt` junto al directorio de trabajo.
Re-ejecutar con `--skip-index` reutiliza un directorio de trabajo ya indexado.

### GIF (antes / después)

Generado e incrustado en el README: [`docs/img/before-after.gif`](../docs/img/before-after.gif)
(repetición de las transcripciones reales de arriba, grabada con `vhs`). Para grabar una ejecución en vivo:

```bash
vhs - <<'EOF'
Output /tmp/compare-demo/before-after.gif
Set Shell "zsh"
Set Width 1200
Set Height 800
Type "cd /tmp/compare-demo && python3 /path/to/novus-rag/bench/compare_demo.py --skip-index"
Enter
Sleep 900s
EOF
```

Si `vhs` / `asciinema` no están disponibles, el comando de arriba es el exacto
a ejecutar cuando se instalen; las transcripciones en `transcript_rag.txt` y
`transcript_norag.txt` son la fuente de verdad de todos modos.

## Advertencias

- La ejecución sin RAG depende de que el modelo no tenga otra forma de descubrir
  la base de datos de Engram. El prompt prohíbe las herramientas del MCP; el
  script también las deshabilita a nivel de configuración de OpenCode
  (`mcp.servers` vacío) para esa ejecución.
- Los tiempos son indicativos; ambas ejecuciones comparten una misma cuenta de
  OpenCode.
- La entrada de memoria debe existir antes de la ejecución. `compare_demo.py` la
  crea si Engram está disponible y falta.
