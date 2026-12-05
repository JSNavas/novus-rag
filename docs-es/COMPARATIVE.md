[← Volver al README](../README.es.md) · [Benchmark](BENCHMARK.md)

# Demo comparativa: la misma tarea, con y sin NOVUS RAG

Esta página muestra la comparación más útil para un lector escéptico: **la misma
tarea, el mismo modelo, el mismo proyecto, ejecutada dos veces** — una con
NOVUS RAG y otra sin él. La única variable es si el agente puede leer la memoria del
proyecto.

El harness que produjo esta ejecución vive en la carpeta privada `bench/` de los mantenedores; los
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
