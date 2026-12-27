[← Volver al README](../README.es.md) · [Benchmark](BENCHMARK.md)

# Evaluación comparativa: qué se puede comparar y cómo

Esta página explica los dos protocolos públicos de comparación y cómo leer sus cifras. Usan datasets, preguntas y denominadores distintos, así que sus puntuaciones no deben combinarse.

## A/B público sobre repositorios fijados

El A/B público compara la misma pregunta en lenguaje natural con el mismo modelo, prompt y needles literales, cambiando solo el contexto. El brazo con RAG hace una llamada a `search_novus_knowledge` sobre un índice aislado ya construido; el brazo sin RAG busca con `rg` y abre completos hasta cinco ficheros de mejores coincidencias. Los datasets fijados son `nestjs/nest` (MIT, commit `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3`), `pallets/flask` (BSD-3-Clause, commit `49943b5a94413a530761350f04e896f76e8d620e`) y `fastify/fastify` (MIT, commit `45a7975dd39237ec7c129564d6dc5248d3422f08`).

| Proyecto | Tareas | Con RAG | Sin RAG | Contexto con / sin |
|---|---:|---:|---:|---:|
| nestjs | 5 | **20/20** | 19/20 | 3–40 kB / 15–181 kB |
| flask | 3 | **12/12** | 11/12 | 25–39 kB / 27–165 kB |
| fastify | 3 | **12/12** | 9/12 | 6–8 kB / 67–165 kB |

En las 11 preguntas simples el brazo con RAG acertó 44/44 needles frente a 39/44 del agente con `rg`. La ventaja medida es menos lectura (10–20× menos bytes de contexto en Fastify) y mayor recall de needles en el monorepo más grande. El tiempo real incluye la latencia del proveedor y varió mucho, así que no es una afirmación de aceleración universal.

En la replicación con tokens reportados por el proveedor, el total fue 82.183 con RAG frente a 293.712 sin él (3,6×): la entrada fue 48.035 frente a 256.775 (5,3×) y la salida 34.148 frente a 36.937 (similar). No se afirman cifras de coste porque el proveedor no informa precios. El protocolo, los commits, el modelo y los límites están en [evaluation/novus-ab/README.md](../evaluation/novus-ab/README.md) y [evaluation/novus-ab/RESULTS.md](../evaluation/novus-ab/RESULTS.md).

## Evaluación offline de citas en los proyectos demo

[docs/EVALUATION.md](EVALUATION.md) define una evaluación pública y offline de respuestas guardadas con `evaluation/evaluate_answers.py` y solo la biblioteca estándar: sin modelo, sin red y sin índice. Comprueba tres preguntas sobre dos proyectos sintéticos generados por `novus_demo.py`, con los 133 ficheros generados fijados por SHA256. Sus tres familias de métricas van separadas: cobertura de rutas esperadas, referencias existentes y cobertura de anclas. Los envíos vacíos, las citas duplicadas y las citas no listadas son contadores aditivos, no cambios en esas cifras de cobertura.

La ejecución de humo registrada encontró las 7 menciones a ficheros esperados, 11 de 12 referencias enviadas resolvieron a una línea indicada y 5 de 7 anclas esperadas coincidieron. Es una sola ejecución de desarrollo, sin comparación de agentes ni afirmación de tarea completada.

```bash
python3 novus_demo.py /tmp/novus-demo
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo --answers answers.json --output report.json
```

Envía solo `cases[].question` cuando pidas respuestas a un modelo; los campos `expected_paths` y `expected_references` son gold y se quedan en el evaluador. Los informes excluyen la prosa de las respuestas, rutas absolutas locales y nombres de entrada desconocidos. Los ficheros de respuestas crudas necesitan su propia revisión de privacidad antes de publicarse, y los datasets personalizados también deben revisarse.

## Cómo comparar condiciones

- Usa el mismo agente, modelo, prompt y proyectos generados; solo cambia la funcionalidad bajo prueba entre las dos condiciones.
- Ejecuta al menos tres veces por condición y publica cada ejecución con su dispersión, nunca solo la mejor.
- Produce las respuestas sin el gold y después evalúa ambas condiciones con el mismo evaluador y dataset.
- Mantén el coste de indexado y el tiempo real fuera de las puntuaciones y mídelos aparte.
- Guarda cada `answers.json` y `report.json` crudos, y revisa las respuestas crudas en busca de información privada antes de publicar.
- No combines protocolos ni ejecuciones históricas con datasets, modelos o denominadores distintos.

## Lectura honesta de los resultados

Menos bytes de contexto no significan automáticamente menos tokens de entrada ni menor coste; usa los `prompt_tokens` y `completion_tokens` reportados por el proveedor cuando existan. Un agente que llama a Novus y después repite la búsqueda con `rg`/`fd` ha pagado dos veces y no ha ahorrado nada.

| Pregunta | Qué sostiene la evidencia pública |
|---|---|
| ¿Encuentra Novus los símbolos correctos en estos repositorios fijados? | 44/44 needles literales con RAG frente a 39/44 del agente con `rg` en 11 preguntas simples. |
| ¿Usa menos tokens de entrada? | Los totales reportados por el proveedor fueron 82.183 con RAG frente a 293.712 sin él (3,6× en total, 5,3× en entrada); la salida fue similar. |
| ¿Es más rápido en todos los casos? | No se afirma una aceleración universal; el tiempo real incluye la latencia del proveedor y varió mucho. |
| ¿Demuestra que una tarea se completó? | No. Los needles comprueban que la respuesta nombra los ficheros y símbolos correctos, no que cada frase o tarea sea correcta. |
| ¿Reduce el coste? | No se afirman cifras de coste porque el proveedor no informa precios. |

## Limitaciones

- Las consultas del protocolo válido son preguntas en lenguaje natural sin rutas de archivo; la redacción afecta a la recuperación y la ejecución estable es la publicada.
- Los needles son subcadenas con casefold: comprueban presencia de símbolos, no corrección semántica ni razonamiento.
- La contabilidad de tokens sale de ejecuciones de replicación más ruidosas; un caso de ruta de NestJS no devolvió contexto en la replicación.
- El tiempo real incluye la latencia del proveedor y varió mucho; trata las diferencias inferiores al 30% como ruido.
- La ejecución anterior con rutas explícitas, la línea base alfabética injusta y el recorte de 12.000 caracteres se descartaron; no los mezcles con estas cifras.
- La verdad de referencia se corrigió antes de la ejecución de referencia, y dos needles de NestJS se revisaron tras inspeccionar las respuestas; las mismas respuestas guardadas se volvieron a puntuar sin nuevas llamadas al modelo.
- La demo offline es una prueba de humo de tres preguntas; su conjunto esperado no es exhaustivo, las citas no listadas no son incorrectas y una línea o ancla existente prueba ubicación, no la corrección de una afirmación.
- No se afirman precios ni cifras de coste porque el proveedor no los informa.

## Enlaces útiles

- [Arnés A/B público y reproducible](../evaluation/novus-ab/README.md)
- [Resultados del A/B público](../evaluation/novus-ab/RESULTS.md)
- [Guía de evaluación offline](EVALUATION.md)
- [Evaluador offline](../evaluation/evaluate_answers.py)
- [Dataset de evaluación demo](../evaluation/demo-impact.json)
- [Guía de benchmark y medición](BENCHMARK.md)
