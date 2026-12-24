[← Volver al README](../README.es.md) · [Benchmark](BENCHMARK.md)

# Demo comparativa: la misma tarea, con y sin Novus Rag

Esta página tiene dos comparaciones de **ejecuciones distintas**: no comparten modelo,
dataset ni denominador, y sus cifras no deben combinarse. La primera es la tarea de la grabación del README y lleva tiempos, tokens, herramientas y
calidad completos. La segunda es la ejecución antigua de la tarea aplazada: muestra una
diferencia de comportamiento, pero no es un benchmark de coste.

## La misma tarea, con y sin RAG (detalle de envío a través del gateway)

Es la tarea de la grabación del README: el detalle del pedido en Vue debe mostrar el estado
del envío y el número de seguimiento, a través del gateway KrakenD. Los tres repositorios
son `bench-web`, `bench-gateway` y `bench-api`.

- Modelo: `opencode-go/deepseek-v4.1-flash`, en ambos lados, 0 $ en esta ejecución.
- Cliente: OpenCode 2.4.3; tres ejecuciones por lado el 2026-12-06; solo plan (sin editar).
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
Call the novus-rag MCP tool analyze_implementation_task exactly once with
task='Expose the shipment status and tracking number in the order detail, through the gateway.'
and projects=['bench-web','bench-gateway','bench-api']. Do not call any other tool and do not
explore the repository. Treat the guide's "Main edit (do this first)" section as the
authoritative edit set.
```

Sin RAG (antes de pedir la respuesta):

```
Do not use the novus-rag MCP, Engram, or any RAG/index; inspect the repos yourself
with read/grep/find/shell only.
```

### Resultados

Mediana de tres ejecuciones por lado (rango entre paréntesis):

| Métrica | Con Novus Rag | Sin RAG |
|---|---:|---:|
| Tiempo total (shell) | **10 s** (8–14) | **22 s** (21–30) |
| Tokens de entrada | 18.461 | 13.509 |
| Tokens de salida | **382** (369–438) | **1.257** (1.052–1.646) |
| Tokens de razonamiento | 235 | 787 |
| Tokens de caché leída | 11.008 | 44.032 |
| Llamadas a herramientas | **1** (MCP) | **11** (shell, rango 8–23) |
| Ficheros leídos | 0 | vía shell |
| Contexto total | 29k | 57k |
| Coste informado por OpenCode | 0 $ | 0 $ |

### Calidad de la misma respuesta

Las dos respuestas se puntuaron con las mismas cinco comprobaciones sacadas de los repositorios:

| Comprobación | Con RAG | Sin RAG |
|---|---|---|
| Símbolo principal `OrdersController.getOrderShipment` + `orders.controller.ts` | ✅ | ✅ |
| Ruta del gateway `GET /orders/{id}/shipment` (`krakend.json:6`) | ✅ | ✅ |
| Llamada y fichero del frontend (`OrderDetail.vue`, `orders.ts`/`shipments.ts`) | ✅ | ✅ |
| Lista exacta de edición (`orders.controller.ts`, `orders.module.ts`, cliente API, vista) | ✅ | ✅ |
| Endpoint backend que falta `GET /orders/:id/shipment` | ✅ | ✅ |

Contando ✅ como 1, 🟡 como 0,5 y ❌ como 0, ambos lados puntúan 5/5. Las tres
ejecuciones por lado llegaron a 5/5; la tabla muestra medianas, no la mejor ejecución.

La guía empieza con esa ruta como "Main edit (do this first)", nombra el controller y el
módulo que se tocan y lista el cliente API y la vista del frontend por encima de las
secciones de conceptos, así que el presupuesto de respuesta no los recorta. La respuesta
copia ese conjunto de edición.

### Qué incluyen y qué no incluyen los 10 s

- El índice ya existía: 1.290 chunks (`bench-api` 938, `bench-web` 343, `bench-gateway` 9).
  Construirlo la primera vez es un coste aparte, de minutos; los resúmenes y las convenciones
  siguen en segundo plano cuando el índice estructural ya está listo.
- La guía estaba en caché: mismo texto de tarea + mismo índice. Una guía en frío de la misma
  tarea tardó 28 s en una ejecución anterior de la CLI con el mismo modelo. El uso repetido
  compensa; la primera ejecución puede no hacerlo. La comparación aísla el caso de índice
  preparado y caché caliente, y reporta la primera construcción aparte.
- Las respuestas MCP tienen tope (38 KB en esta ejecución) y dicen qué recortaron. El bloque
  entre proyectos va ahora antes del contexto de feature, así que la cadena de rutas
  sobrevive al tope.
- Tres ejecuciones por lado. Los tokens salen de los eventos `step_finish` de OpenCode; el
  tiempo, del shell. La tabla muestra medianas y rangos, no un intervalo de confianza. La fase
  de implementación (editar y verificar el cambio) es un experimento aparte y no se reclama aquí.

## La comparación antigua de la tarea aplazada

El arnés que produjo esta ejecución vive en la carpeta privada `bench/` de los mantenedores; los
proyectos demo son reproducibles con `novus_demo.py`.

> **Actualización 2026-12-04:** los modelos free se sirven en `/zen/v1` (no en OpenCode Go); el
> default era gratis primero, `hy4-flash-free` y después el de pago `hy4-flash`. Desde 2026-12-12 la
> cadena propia del RAG es solo de pago (`hy4-flash` → `deepseek-v4.1-flash`). La ejecución histórica
> de abajo usó `beam-free` y se conserva tal cual.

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

*El prompt original estaba en español; estos dos bloques son el texto original.*

## Resultados

### Con Novus Rag — paró, no escribió código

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

| | Sin RAG | Con Novus Rag |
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

### Benchmark en el README

El README incrusta [`docs/img/benchmark.svg`](../docs/img/benchmark.svg), un render estático de los
resultados medidos en la tabla de abajo con la cadena de modelos actual (`opencode-go/hy4-flash`,
con `opencode-go/deepseek-v4.1-flash` como respaldo). La grabación anterior `before-after.gif` se
eliminó: mostraba un modelo `beam-free` retirado y ya no aportaba nada.

Las transcripciones en `transcript_rag.txt` y `transcript_norag.txt` siguen siendo la fuente de
verdad de una ejecución en vivo de `compare_demo.py`.

## Advertencias

- La ejecución sin RAG depende de que el modelo no tenga otra forma de descubrir
  la base de datos de Engram. El prompt prohíbe las herramientas del MCP; el
  script también las deshabilita a nivel de configuración de OpenCode
  (`mcp.servers` vacío) para esa ejecución.
- Los tiempos son indicativos; ambas ejecuciones comparten una misma cuenta de
  OpenCode.
- La entrada de memoria debe existir antes de la ejecución. `compare_demo.py` la
  crea si Engram está disponible y falta. La memoria Engram es opt-in y está desactivada por defecto en el Novus actual; esta demo histórica la activó de forma explícita.

## Criterios de adopción (revisión externa, 2026-12-08)

Adopta Novus como herramienta por defecto solo cuando las mismas preguntas cruzan servicios o
repositorios con frecuencia, el stack está cubierto por los extractores y mantener un índice
fresco sale más barato que reconstruir el mapa en cada tarea. **No** lo adoptes por defecto para
cambios pequeños de un fichero, repositorios simples, ramas muy volátiles o stacks cuyas
relaciones el extractor no captura. Compra el mapa, no el flujo entero: expón solo las tools de
consulta que necesites y deja Engram, las sondas y las decisiones de flujo en manos del usuario y del harness del cliente.

Contabilidad de tokens: menos bytes de contexto no significa automáticamente menos tokens de
entrada ni menor coste. Una guía fría puede subir los tokens de entrada aunque el contexto total
baje. Mide ambos antes de afirmar un ahorro: un agente que llama a Novus y luego repite la
búsqueda con `rg`/`fd` pagó dos veces y no ahorró nada.

**Medido en repos públicos (2026-12-08):** con preguntas normales y sin rutas de archivo, Novus
acertó 44/44 marcadores en `nestjs/nest`, `pallets/flask` y `fastify/fastify`, frente a 39/44 de un
agente que usa `rg` y abre hasta cinco archivos completos por tarea. Los tokens reportados por el
proveedor fueron 82.183 con Novus contra 293.712 sin él (5,3× menos tokens de entrada, 3,6× menos
en total); los tokens de salida fueron similares. El fixture reproducible, los commits, los
comandos exactos y las salvedades están publicados en `evaluation/novus-ab/RESULTS.md`. No cites
la corrida anterior con rutas explícitas: entregaba al otro brazo los archivos exactos y medía
lectura, no búsqueda.

## Posicionamiento frente a búsqueda de código y repo-maps

| Herramienta | Qué da | Cuándo gana | Evidencia / condición |
|---|---|---|---|
| Novus Rag | Índice estructural persistente: rutas, llamadores, tablas, reglas y cuerpos literales con `path:line` | Preguntas normales entre ficheros, capas o repos | 44/44 marcadores frente a 39/44 en `evaluation/novus-ab/RESULTS.md`; commits `b60a70f`/`49943b5`/`45a7975`, tokens reportados por el proveedor; los marcadores son presencia por substring, no razonamiento |
| `rg` / `fd` | Búsqueda de texto directa sobre el árbol de trabajo | Fichero o símbolo conocido; sin índice previo | Caso válido de fichero conocido en arnés privado: gana latencia 3/3; no publicado como evidencia pública. No hay aceleración universal |
| Sourcegraph | Búsqueda de código alojada entre repos | Explorar muchos repos sin índice local | Categoría distinta: búsqueda, no mapa estructural para agentes; sin comparación directa aquí |
| repo-map de aider | Mapa generado por tarea desde el árbol actual | Trabajo breve sin índice persistente | Sin comparación controlada aquí; no afirmar ventaja de tokens ni latencia |
| Graphify | Grafo AST local de dependencias y comunidades | Análisis de topología y comunidades | Novus lo usa como componente, no se compara como herramienta de agente en este benchmark |

No se afirma aceleración universal. Cada cifra lleva su dataset, commit, modelo y condición fría/caliente cuando existe; las cifras ausentes se marcan como ausentes, no se rellenan.

