[← Volver al README](../README.es.md)

# 🧪 Evaluación: respuestas guardadas en los proyectos de la demo

Una evaluación pequeña, pública y reproducible de **respuestas guardadas**: comprueba que las
citas de archivo y línea que escribió un agente (o una persona) existen de verdad en los dos
proyectos sintéticos que genera `novus_demo.py`. Sólo la biblioteca estándar: sin modelo, sin
red, sin índice.

Existe para que este tipo de verificación ya no dependa del benchmark privado. El dataset, el
evaluador y los tests viven en este repositorio, y toda la ejecución ocurre sin conexión.

## Qué no hace

- No juzga prosa. No hay ningún LLM en el proceso, así que nunca decide si una respuesta se
  lee bien, si el razonamiento es correcto o si una tarea quedó resuelta.
- No afirma ninguna tarea completada y no compara ningún agente ni modelo. Una comparación sólo
  existe cuando tú la ejecutas con el protocolo de abajo, y aquí no queda registrada hasta
  entonces.
- No consulta el RAG: el ground truth es el sistema de ficheros generado, leído directamente y
  con hash SHA256.
- El coste de indexación se mide aparte, con el benchmark de escala de
  [BENCHMARK.md](BENCHMARK.md); nunca se mezcla con estas métricas.

## Arnés público A/B

Los arneses con modelo en `evaluation/novus-ab/` (`run_ab.py`,
`run_ab_multiproject.py`, `run_agent_rag_vs_rg.py`) leen el modelo de
`NOVUS_AB_MODEL` (por defecto `hy4-flash`), el archivo de claves de
`NOVUS_AB_KEYS_FILE` y la CLI de `NOVUS_AB_CLI`. Fijan una sola cuenta de
OpenCode con `--account N` y escriben sólo dentro de un workdir aislado.

## Dataset

`evaluation/demo-impact.json` contiene tres preguntas sobre impacto y contratos, cada
una con los paths que una buena respuesta debe mencionar y los anclas de fuente (archivo, línea,
texto exacto) que fijan la afirmación: `q1-order-paid-impact` (qué dispara pagar un pedido),
`q2-order-cancel-contract` (la ruta de cancelación y su condición de rechazo) y
`q3-web-orders-contract` (cómo el panel llega a la API).

Los 133 archivos generados están fijados por SHA256 en `source_files`; el evaluador solo lee
archivos fijados. Los seis archivos con anclas esperadas se revisaron contra las preguntas.
El campo `review` registra dos ejecuciones nuevas con manifiestos idénticos byte a byte.
Los cambios del generador requieren revisar la fuente antes de actualizar hashes y anclas.

Cuando pidas respuestas a un modelo, envía sólo `cases[].question`. Los campos `expected_paths`
y `expected_references` son oro y no salen nunca del evaluador.

Las referencias pueden ir calificadas (`bench-api/src/modules/orders/orders.service.ts:49`) o
sin calificar (`src/modules/orders/orders.service.ts:49`) cuando sólo un proyecto tiene ese
path. Un path que tienen ambos proyectos se rechaza como ambiguo en lugar de adivinarse, y los
paths absolutos, el traversal con `..` y los symlinks que salen de la raíz se rechazan sin
leerse.

## Comandos

El evaluador usa Python 3.13+ y la biblioteca estándar; el generador también necesita Git.
El dataset por defecto es
`evaluation/demo-impact.json`; `--dataset` lo cambia.

```bash
# 1. generar los dos proyectos de la demo en un directorio nuevo
python3 novus_demo.py /tmp/novus-demo
```

```bash
# 2. evaluar un archivo de respuestas guardadas (formato más abajo)
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo \
  --answers respuestas.json \
  --output informe.json
```

```bash
# 3. los tests de este módulo únicamente (offline)
python3 -m pytest -q test/test_demo_evaluation.py
```

```bash
# 4. higiene estricta opcional: falla con envíos vacíos y citas repetidas
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo \
  --answers respuestas.json \
  --output informe.json \
  --strict
```

El código de salida `0` significa que no hay errores: un caso sin respuesta se penaliza en las
métricas, no se reporta como error. El código `1` significa que la lista `errors` del informe
explica qué falla: id desconocido o duplicado, cita insegura o ambigua, hash del dataset
distinto; con `--strict` también significa un envío vacío o una cita repetida. El código `2`
significa que no se pudo escribir el archivo de salida. Un informe puntuado con errores de citas
lleva `scored_with_errors`; una ejecución estricta que sólo falla sus propias comprobaciones lleva
`strict_failed`. Salir con `0` valida el proceso de evaluación, no la calidad de una respuesta.

## Archivo de respuestas

Un solo objeto JSON: `schema` y una entrada por caso respondido, con las citas como cadenas de
`path` o `path:line`. Los ids deben existir en el dataset: un id desconocido o duplicado es un
error, y un caso que falte en el archivo es una penalización.

```json
{
  "schema": "novus-demo-answers/v1",
  "answers": [
    {
      "id": "q1-order-paid-impact",
      "references": [
        "bench-api/src/modules/orders/orders.service.ts:49",
        "src/modules/invoices/invoices.service.ts:43"
      ]
    }
  ]
}
```

## Métricas

Las tres familias se mantienen aparte a propósito, y cada ratio es `matched / total` redondeado
a cuatro decimales (un total vacío puntúa `0`, nunca es un pase libre).

- **Cobertura de paths esperados** — cuántos de los archivos que una buena respuesta debe
  mencionar fueron citados.
- **Referencias existentes** — citas con una línea proporcionada dentro de un archivo fijado.
  Los paths sin línea solo aportan cobertura de archivos. Una
  ubicación existente **no** prueba que la afirmación escrita a su alrededor sea correcta; sólo
  prueba que la cita se resuelve.
- **Cobertura de anclas** — citas cuya línea lleva el texto de fuente exacto fijado en el
  dataset. Eso sigue sin ser un juicio sobre la prosa: prueba dónde queda la frase fijada, no
  que la respuesta sea correcta.

Los casos ausentes reducen la cobertura de archivos y anclas esperados. La proporción de
referencias existentes solo considera las citas enviadas, por lo que no demuestra calidad global.
Las citas inseguras o ambiguas producen errores neutros; no se repiten nombres sin verificar.

Estos contadores son aditivos y nunca cambian las tres coberturas de arriba:

- **Envíos vacíos** — `cases_empty` cuenta casos presentes en el archivo de respuestas con cero
  citas. Por compatibilidad siguen contando en `cases_answered`;
  `cases_answered_with_references` es respondidos menos vacíos. La cobertura de paths y anclas ya
  los penaliza porque nada puede coincidir.
- **Citas duplicadas** — `references_duplicate` cuenta citas que repiten un `path:line` ya
  resuelto dentro del mismo caso (la resolución va primero, así que `src/x.ts:1` y
  `bench-api/src/x.ts:1` son la misma cita). `references_unique` es el número de citas resueltas
  distintas, `references_existing_unique` las que tienen una línea existente y
  `references_existing_unique_ratio` es la versión a prueba de repeticiones de la proporción de
  referencias existentes. Las métricas heredadas `references_existing` y
  `references_existing_ratio` siguen contando cada envío, así que la repetición puede inflarlas;
  usa las únicas cuando importe la higiene.
- **Citas no listadas** — `references_unlisted` cuenta citas resueltas distintas cuyo path no está
  en los `expected_paths` de ese caso, y `cases_with_unlisted` cuenta los casos con al menos una.
  **No son errores ni prueba de irrelevancia**: el conjunto esperado está curado, no es ground
  truth completo. El evaluador no puede declarar erróneo un archivo válido de más ni calcular
  precisión exacta; sólo muestra cuánto del conjunto enviado queda fuera de la lista revisada.

`--strict` es opcional y sólo falla con envíos vacíos y citas duplicadas. Nunca falla por citas no
listadas: sin ground truth completo ese veredicto sería deshonesto.

## Salida

El informe contiene identidad/hash del dataset, métricas, referencias relativas validadas y
errores neutros. Excluye prosa de respuestas, paths locales absolutos y nombres desconocidos.
Las respuestas crudas y los datasets personalizados requieren su propia revisión de privacidad.

```json
{
  "schema": "novus-demo-evaluation/v1",
  "status": "ok",
  "metrics": {
    "cases_answered": 3,
    "cases_missing": 0,
    "cases_empty": 0,
    "cases_answered_with_references": 3,
    "expected_path_coverage": 1.0,
    "references_existing": 7,
    "references_unique": 7,
    "references_duplicate": 0,
    "references_existing_unique": 7,
    "references_existing_unique_ratio": 1.0,
    "references_unlisted": 0,
    "anchor_coverage": 1.0
  },
  "errors": []
}
```

## Ejecución de comprobación registrada

Una ejecución de desarrollo conserva [respuestas crudas e informes](../evaluation/results/2026-12-05/).
Encontró las 7 menciones de archivos esperadas; 11 de 12 referencias tenían una línea existente
y coincidieron 5 de 7 anclas. El listener de facturación no tenía línea; la petición web citó
la cabecera de la función en lugar de su sentencia return. Los paths sin línea solo aportan
cobertura de archivos. Es una ejecución, sin comparación entre agentes ni tareas completadas.

## Comparar condiciones

Para comparar con y sin una función, sigue este protocolo. La ejecución aislada anterior es una
sola corrida de desarrollo; usa el protocolo para medir la diferencia en tu propio proyecto.

- Mismo agente, mismo modelo, mismo prompt, mismos proyectos generados: sólo cambia la función
  bajo prueba entre las dos condiciones.
- Al menos tres ejecuciones por condición. Publica cada ejecución y su dispersión, nunca sólo la
  mejor.
- Produce las respuestas sin el oro — sólo las preguntas llegan al modelo — y luego evalúa las
  dos condiciones con este mismo evaluador y este mismo dataset.
- Mantén el coste de indexación y el tiempo fuera de estas métricas: mídelos aparte, como
  [BENCHMARK.md](BENCHMARK.md) mide la indexación.
- Guarda todos los `answers.json` y `report.json`; revisa la información privada de las
  respuestas crudas antes de publicarlas.

## Regenerar los pins del dataset

Cuando cambia `novus_demo.py`, el evaluador se detiene en lugar de puntuar contra ficheros
obsoletos: reporta `hash_mismatch` por cada archivo de fuente cambiado, con el digest esperado
y el real, y `anchor_mismatch` si una línea se movió.

```bash
python3 - <<'PY'
import hashlib, pathlib
root = pathlib.Path("/tmp/novus-demo")
for name in ("bench-api/src/modules/orders/orders.service.ts",):
    print(hashlib.sha256((root / name).read_bytes()).hexdigest(), name)
PY
```

Lee primero el diff del generador a mano: un ancla movida significa que la pregunta hay que
volver a comprobarla contra el código nuevo. Sólo entonces pega los nuevos digests en
`source_files`, corrige cualquier línea o ancla movida, y ejecuta
`python3 -m pytest -q test/test_demo_evaluation.py`, que fija los mismos hashes a partir de una
generación nueva.

## Limitaciones

- Sólo citas: el evaluador nunca lee la prosa de la respuesta, así que tampoco puede premiar
  una buena explicación ni detectar una mala que por casualidad cite una línea real.
- Un archivo y una línea existentes no prueban nada sobre la afirmación; ni siquiera un ancla
  exacto prueba más que dónde queda el texto fijado.
- El conjunto esperado no es exhaustivo: una cita válida fuera de él se reporta como no listada,
  no como errónea, y esta evaluación no afirma precisión ni recall sobre todos los archivos
  relevantes.
- Tres preguntas sobre dos proyectos sintéticos son una prueba de humo para la higiene de las
  citas, no una puntuación de benchmark ni un ranking de agentes.
- El dataset está atado a la salida de `novus_demo.py`: cualquier cambio del generador exige la
  revisión descrita arriba.
- Aquí no se afirma ninguna tarea resuelta y no se incluye ninguna comparación de agentes ni
  modelos: ambas existen sólo cuando alguien ejecuta el protocolo de arriba y registra las
  ejecuciones.

## Evidencia pública actual (10 dic 2026)

El A/B independiente sobre tres repositorios públicos fijados informa 44/44 agujas literales con
Novus Rag frente a 39/44 de un agente que usa `rg`, y 82.183 tokens totales frente a 293.712.
Las agujas miden presencia de símbolos, no razonamiento; la cifra 10 s frente a 22 s corresponde a
comparación con caché caliente.

Un caso válido de fichero conocido donde gana `rg` en latencia está registrado en el arnés privado
y no se publica como evidencia pública. La pregunta cross-repo pública, la corrida de agente con
tokens de ese caso y un conjunto externo de 50–100 preguntas con verdad fundamental auditada
siguen pendientes. No se afirma aceleración universal.
