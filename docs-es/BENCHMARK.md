[← Volver al README](../README.es.md)

# 📊 Benchmark y medición reproducible

Esta página resume la evidencia pública y reproducible de Novus Rag y explica cómo medir un corpus propio.

## A/B público sobre repositorios fijados

El A/B público compara la misma pregunta en lenguaje natural con el mismo modelo, prompt y needles literales, cambiando solo cómo se obtiene el contexto. El brazo con RAG hace una llamada a `search_novus_knowledge` sobre un índice aislado ya construido. El brazo sin RAG usa `rg` para buscar y abre completos hasta cinco ficheros de mejores coincidencias. Los commits y licencias fijados son:

| Proyecto | Repositorio | Licencia | Commit |
|---|---|---|---|
| nestjs | `nestjs/nest` | MIT | `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3` |
| flask | `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` |
| fastify | `fastify/fastify` | MIT | `45a7975dd39237ec7c129564d6dc5248d3422f08` |

Las 11 preguntas simples (5 NestJS, 3 Flask, 3 Fastify) llevan 4 needles literales cada una. El brazo con RAG acertó todos los needles: 20/20 en NestJS, 12/12 en Flask y 12/12 en Fastify, frente a 19/20, 11/12 y 9/12 del agente con `rg`. El contexto entregado fue de 3–40 kB con RAG frente a 15–181 kB sin él. Los needles son subcadenas literales con casefold, así que miden presencia de símbolos, no razonamiento.

Los tokens reportados por el proveedor en la ejecución de replicación fueron 48.035 de entrada y 34.148 de salida con RAG, frente a 256.775 de entrada y 36.937 de salida sin RAG. El total fue 82.183 frente a 293.712 (3,6×), con una reducción de entrada de 5,3× y salida similar en ambos brazos. No se afirman cifras de coste porque el proveedor no informa precios. El protocolo completo, las tablas y los límites están en [evaluation/novus-ab/RESULTS.md](../evaluation/novus-ab/RESULTS.md) y [evaluation/novus-ab/README.md](../evaluation/novus-ab/README.md).

## Cómo reproducir el A/B

Los requisitos son Novus RAG instalado, claves de OpenCode Go en `~/.novus-rag/.env` y los repositorios públicos clonados en local. El arnés crea `db/` y `home/.novus-rag/` dentro de `$WORKDIR`; nunca lo apuntes a tu base de datos de producción. `NOVUS_AB_MODEL` vale `hy4-flash` por defecto. La selección de cuenta es por cuenta completa: `--account N` fija una cuenta y `--account auto` cambia cuando una se agota.

```bash
git clone https://github.com/nestjs/nest.git "$SRC"
git -C "$SRC" checkout b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3

python evaluation/novus-ab/index_repo.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto

python evaluation/novus-ab/run_ab.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto \
  --cases evaluation/novus-ab/cases/nestjs-simple.json --phase one --baseline grep
```

El informe se escribe en `results/one/report-one.json`. Los casos antiguos con rutas explícitas se conservan solo para documentar el método descartado; no los uses como evidencia vigente.

## Cómo medir el coste de indexado propio

El coste de indexado se mide aparte y nunca se mezcla con las puntuaciones de respuestas. Usa un corpus propio y un workdir aislado, y registra el tamaño del corpus, el número de ficheros y lenguajes, el modelo de embeddings, el proveedor del LLM, el hardware, la concurrencia, el número de ejecuciones, el tiempo real, el pico de RSS y el tamaño de almacenamiento.

```bash
# En un corpus propio, con un workdir aislado nuevo:
novus-rag sync
# Cambia alrededor del 1% de los ficheros y después:
novus-rag update
```

Una sola ejecución es solo orientativa; repítela cuando necesites varianza. No compares mediciones tomadas con corpus, modelos de embeddings, proveedores, hardware o concurrencia distintos.

## Evaluación offline de citas

[docs/EVALUATION.md](EVALUATION.md) describe una evaluación pública y offline de respuestas guardadas con `evaluation/evaluate_answers.py` y solo la biblioteca estándar: sin modelo, sin red y sin índice. Comprueba tres preguntas sobre dos proyectos sintéticos generados por `novus_demo.py`, con los 133 ficheros generados fijados por SHA256. La ejecución de humo registrada encontró 7 menciones a ficheros esperados, 11 de 12 referencias enviadas resolvieron a una línea indicada y 5 de 7 anclas esperadas coincidieron. Es una sola ejecución de desarrollo, sin comparación de agentes ni afirmación de tarea completada.

## Limitaciones

- Los needles son subcadenas con casefold: verifican que una respuesta nombra los ficheros y símbolos correctos, no que cada frase sea cierta.
- La redacción afecta a la recuperación; la ejecución estable es la publicada. La contabilidad de tokens sale de ejecuciones de replicación más ruidosas; un caso de ruta de NestJS no devolvió contexto en la replicación.
- El tiempo real incluye la latencia del proveedor y varió mucho; trata las diferencias inferiores al 30% como ruido y no afirmes una aceleración universal.
- La ejecución anterior con rutas explícitas, la línea base alfabética injusta y el recorte de 12.000 caracteres se descartaron; no los mezcles con estas cifras.
- La verdad de referencia se corrigió antes de la ejecución de referencia, y dos needles de NestJS se revisaron tras inspeccionar las respuestas; las mismas respuestas guardadas se volvieron a puntuar sin nuevas llamadas al modelo.
- La evaluación offline de citas no juzga la prosa, no consulta al RAG y no afirma que una tarea se completó ni clasifica agentes.
- Las mediciones de indexado dependen del corpus, el hardware, el modelo de embeddings, el proveedor y la concurrencia; una sola ejecución no es una estimación de varianza.

## Enlaces útiles

- [Arnés A/B público y reproducible](../evaluation/novus-ab/README.md)
- [Resultados del A/B público](../evaluation/novus-ab/RESULTS.md)
- [Guía de evaluación offline](EVALUATION.md)
- [Evaluador offline](../evaluation/evaluate_answers.py)
- [Dataset de evaluación demo](../evaluation/demo-impact.json)
- [Guía de evaluación comparativa](COMPARATIVE.md)
