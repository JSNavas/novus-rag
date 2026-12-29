[← Volver al README](../README.es.md)

# 📊 Benchmark y medición reproducible

Esta página resume lo que se ha medido de Novus Rag, a favor o en contra, y explica cómo medir un corpus propio. La A/B pública es exploratoria: una muestra pequeña de 11 preguntas simples sobre tres repositorios fijados, no un benchmark general.

## Con y sin Novus Rag, haciendo cambios reales

Cuatro peticiones de cambio sobre una tienda de ejemplo con dos repositorios, una API (NestJS) y su cliente web. El agente edita el código de verdad, y un script comprueba cada sitio que había que cambiar, que no cambió nada más y que la API sigue compilando. A ningún brazo se le dijo que el cambio también afecta al cliente web, y solo a uno se le dijo dónde está. Tres ejecuciones por tarea y brazo, 60 en total, con el mismo cliente.

| | Modelo pequeño con Novus Rag, nombrado en la petición | Modelo pequeño con Novus Rag, una línea en `AGENTS.md` | Modelo pequeño sin Novus Rag; una persona le escribió dónde está el cliente web | Modelo pequeño sin Novus Rag | Modelo mayor sin Novus Rag |
|---|:---:|:---:|:---:|:---:|:---:|
| Cambios completos | **12 de 12** | **12 de 12** | 10 de 12 | 0 de 12 | 0 de 12 |
| Comprobaciones individuales superadas | **78 de 78** | **78 de 78** | 76 de 78 | 63 de 78 | 61 de 78 |
| Mediana de tiempo por tarea | 32 s | 33 s | 26,5 s | **21,5 s** | 95 s |
| Mediana de tokens nuevos por tarea | 40.409 | 39.453 | 22.283 | **19.403** | 34.529 |

El modelo pequeño es DeepSeek V4.1 Flash y el mayor, DeepSeek V4 Pro. Las tareas: renombrar un campo de clientes, incluida la columna de la base de datos; quitar un campo de reseñas, también de la base de datos; mover el endpoint que devuelve un envío; servir las líneas de pedido en otra ruta.

Qué demuestra y qué no:

- **Los modelos pequeños son los que más ganan.** Con el proyecto delante, el modelo pequeño completó todos los cambios. El mayor, sin él, nunca actualizó el cliente web.
- **Si nadie le habla al agente del otro repositorio, no lo encuentra; con Novus Rag, sí.** Sin Novus Rag y sin esa pista, ninguna ejecución de ninguno de los dos modelos actualizó el cliente web. Con los dos repositorios indexados lo hicieron todas, porque Novus Rag lee la conexión en el código.
- **Decírselo a mano funciona cuando ya lo sabes.** Con la línea "The web client that uses this API is in ../bench-web" en `AGENTS.md`, y sin Novus Rag, el modelo pequeño completó 10 de 12 y gastó cerca de la mitad de tokens; a los dos fallos les faltó la migración de la base de datos. Ese brazo se añadió después, con las mismas tareas y comprobaciones. Para dos repositorios que conoces bien, mantener esa línea al día puede bastarte. Solo cubre las conexiones que alguien conoce y se acuerda de escribir; Novus Rag da además el fichero y la función de cada llamada.
- **Basta una línea en `AGENTS.md`.** Dio el mismo resultado que nombrar a Novus Rag en cada petición. Solo conectarlo no basta: en una medición anterior con ocho tareas, el agente lo usó por su cuenta en 2 de 24 ejecuciones y el resultado fue un empate exacto, 12 de 24 completas con y sin él.
- **Lo que cuesta.** Un cambio completo usó alrededor del doble de tokens nuevos del agente y unos 10 segundos más que el mismo modelo sin Novus Rag, que nunca terminó ninguno. Frente a ese modelo cuando una persona le dijo dónde está el cliente web, 1,8 veces los tokens. Son los tokens del agente; no incluyen los que gasta tu modelo configurado al indexar y puntuar. Para preguntas sobre el código fue al revés: 3,6 veces menos tokens en el [A/B público](#ab-público-sobre-repositorios-fijados) de abajo, frente a buscar por palabras y abrir ficheros enteros.
- **No ayuda en todo.** En una medición anterior, tres tareas que se quedaban dentro de la API salieron bien en 9 de 9 ejecuciones con y sin Novus Rag, que costó alrededor del doble de tokens. En otra, un modelo de IA distinto, sin saber de qué brazo venía cada cambio, puntuó «reembolsar un pedido completo» con 26 de 30 sin Novus Rag y 23 de 30 con Novus Rag.
- **Límites:** un cliente, dos modelos de una misma familia, un proyecto de ejemplo pequeño y tres ejecuciones por tarea. El equipo hacía otro trabajo a la vez, así que toma los tiempos como orientación. No predice tu proyecto. El proyecto es el que crea `novus-rag demo`, así que puedes repetir las tareas sobre él. El script que comprueba esta tabla no se publica; el de los repositorios públicos de abajo, sí.

### Lo mismo en repositorios públicos

La tienda de ejemplo es nuestra, así que repetimos la comparación en proyectos públicos: tres API y tres clientes web que siguen la especificación [RealWorld](https://github.com/gothinkster/realworld), de autores distintos. Seis tareas por pareja (renombrar o quitar un campo, mover un endpoint), tres ejecuciones por tarea, los mismos dos modelos y las mismas reglas: la petición nunca menciona el cliente web. La versión 252 se mejoró y se midió con estos proyectos.

| Cambios completos, de 18 | Modelo pequeño con Novus Rag | Modelo pequeño sin él; una persona escribió dónde está el cliente web | Modelo pequeño sin él | Modelo mayor sin él |
|---|:---:|:---:|:---:|:---:|
| **NestJS + Vue** | **18** | 5 | 0 | 0 |
| **FastAPI + React** | **16** | 3 | 0 | 0 |
| **Laravel + Next.js** | **18** | 3 | 0 | 0 |
| **Total, de 54** | **52** | 11 | 0 | 0 |

| Las tres parejas juntas | Modelo pequeño con Novus Rag | Modelo pequeño; una persona escribió dónde está el cliente web | Modelo pequeño | Modelo mayor |
|---|:---:|:---:|:---:|:---:|
| Comprobaciones superadas, de 342 | **337** | 258 | 231 | 233 |
| Mediana de tiempo por tarea | 131 s | 34 s | **32 s** | 120 s |
| Mediana de tokens nuevos por tarea | 51.489 | 26.776 | **24.077** | 38.484 |

Qué demuestra y qué no:

- **Sin Novus Rag, el cliente web no se tocó nunca.** En las 54 ejecuciones de cada modelo con estas parejas, nadie se lo dijo y ninguno lo encontró. Con una línea escrita que dice dónde está, el modelo pequeño lo editó en 12 de 54.
- **Lo que cuesta.** Alrededor del doble de tokens y un minuto y medio más por cambio que el mismo modelo sin Novus Rag, que nunca terminó ninguno.
- **Encontrarlo no es terminarlo.** A veces Novus Rag nombra el otro repositorio y el agente lo deja «para después». Lee el resumen que te da el agente y ejecuta `novus-rag review`.
- **Límites:** un cliente, dos modelos de una misma familia, proyectos pequeños que comparten una especificación y tres ejecuciones por tarea.

El script, las tareas exactas, los commits fijados y las comprobaciones están en [evaluation/cross-repo](../evaluation/cross-repo/README.md).

## A/B público sobre repositorios fijados

El A/B público compara la misma pregunta en lenguaje natural con el mismo modelo, prompt y needles literales, cambiando solo cómo se obtiene el contexto. Las preguntas no contienen rutas de archivo. El brazo con RAG hace una llamada a `search_novus_knowledge` sobre un índice aislado ya construido; el brazo sin RAG usa `rg` para buscar palabras clave como haría un desarrollador y abre completos hasta cinco ficheros de mejores coincidencias. La muestra tiene 5 preguntas NestJS, 3 Flask y 3 Fastify con 4 needles literales cada una. Los commits y licencias fijados son:

| Proyecto | Repositorio | Licencia | Commit |
|---|---|---|---|
| nestjs | `nestjs/nest` | MIT | `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3` |
| flask | `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` |
| fastify | `fastify/fastify` | MIT | `45a7975dd39237ec7c129564d6dc5248d3422f08` |

En la muestra el brazo con RAG acertó 44/44 needles frente a 39/44 del agente con `rg`. El contexto entregado fue de 3–40 kB con RAG frente a 15–181 kB sin él. La ventaja medida es menos lectura (10–20× menos bytes de contexto en Fastify) y mayor recall de needles en el monorepo más grande.

Los tokens reportados por el proveedor en la ejecución de replicación fueron 48.035 de entrada y 34.148 de salida con RAG, frente a 256.775 de entrada y 36.937 de salida sin RAG. El total fue 82.183 frente a 293.712 (3,6×), con entrada 5,3× menor y salida similar en ambos brazos. No se afirman cifras de coste porque el proveedor no informa precios. El protocolo completo, las tablas y los límites están en [evaluation/novus-ab/RESULTS.md](../evaluation/novus-ab/RESULTS.md) y [evaluation/novus-ab/README.md](../evaluation/novus-ab/README.md).

## Cómo reproducir el A/B

Los requisitos son Novus RAG instalado, claves de OpenCode Go en `~/.novus-rag/.env` y los repositorios públicos clonados. El arnés crea `db/` y `home/.novus-rag/` dentro de `$WORKDIR`; nunca lo apuntes a tu base de datos de producción. `NOVUS_AB_MODEL` vale `hy4-flash` por defecto. La selección de cuenta es completa: `--account N` fija una cuenta y `--account auto` cambia cuando una se agota.

```bash
git clone https://github.com/nestjs/nest.git "$SRC"
git -C "$SRC" checkout b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3

python evaluation/novus-ab/index_repo.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto

python evaluation/novus-ab/run_ab.py \
  --name nestjs --source "$SRC" --workdir "$WORKDIR" --account auto \
  --cases evaluation/novus-ab/cases/nestjs-simple.json --phase one --baseline grep
```

El informe se escribe en `results/one/report-one.json`.

## Evaluación offline de citas en los proyectos demo

[docs/internals/EVALUATION.md](internals/EVALUATION.md) define una evaluación pública y offline de respuestas guardadas con `evaluation/evaluate_answers.py` y solo la biblioteca estándar: sin modelo, sin red y sin índice. Comprueba tres preguntas sobre dos proyectos sintéticos generados por `novus_demo.py`, con los 133 ficheros fijados por SHA256. Sus tres familias de métricas van separadas: cobertura de rutas esperadas, referencias existentes y cobertura de anclas. Los envíos vacíos, las citas duplicadas y las no listadas son contadores aditivos, no cambios en esas cifras de cobertura.

La ejecución de humo registrada encontró las 7 menciones esperadas a ficheros, 11 de 12 referencias resolvieron a una línea indicada y 5 de 7 anclas coincidieron. Es una sola ejecución de desarrollo, sin comparación de agentes ni afirmación de tarea completada.

```bash
python3 novus_demo.py /tmp/novus-demo
python3 evaluation/evaluate_answers.py \
  --root /tmp/novus-demo --answers answers.json --output report.json
```

Envía solo `cases[].question` cuando pidas respuestas a un modelo; los campos `expected_paths` y `expected_references` son gold y se quedan en el evaluador. Los informes excluyen la prosa de las respuestas, rutas absolutas locales y nombres de entrada desconocidos. Los ficheros de respuestas crudas necesitan revisión de privacidad antes de publicarse, y los datasets personalizados también.

## Cómo comparar condiciones

- Usa el mismo agente, modelo, prompt y proyectos generados; solo cambia la funcionalidad bajo prueba entre condiciones.
- Ejecuta al menos tres veces por condición y publica cada ejecución con su dispersión, nunca solo la mejor.
- Produce las respuestas sin el gold y luego evalúa ambas condiciones con el mismo evaluador y dataset.
- Mantén el coste de indexado y el tiempo real fuera de las puntuaciones y mídelos aparte.
- Guarda cada `answers.json` y `report.json` crudos y revisa las respuestas en busca de información privada antes de publicar.
- No combines protocolos ni ejecuciones históricas con datasets, modelos o denominadores distintos.

## Lectura honesta de los resultados

Menos bytes de contexto no significan automáticamente menos tokens de entrada ni menor coste; usa los `prompt_tokens` y `completion_tokens` reportados por el proveedor cuando existan. Un agente que llama a Novus Rag y luego repite la búsqueda con `rg`/`fd` ha pagado dos veces y no ha ahorrado nada.

## Cómo medir el coste de indexado propio

El coste de indexado se mide aparte y nunca se mezcla con las puntuaciones de respuestas. Usa un corpus propio y un workdir aislado, y registra el tamaño del corpus, ficheros y lenguajes, el modelo de embeddings, el proveedor del LLM, el hardware, la concurrencia, las ejecuciones, el tiempo real, el pico de RSS y el tamaño de almacenamiento.

```bash
# En un corpus propio, con un workdir aislado nuevo:
novus-rag sync
# Cambia alrededor del 1% de los ficheros y después:
novus-rag update
```

Una sola ejecución es orientativa; repítela para estimar varianza. No compares mediciones con corpus, modelos de embeddings, proveedores, hardware o concurrencia distintos.

## Limitaciones

- Las consultas válidas son preguntas en lenguaje natural sin rutas; la redacción afecta a la recuperación y la ejecución estable es la publicada.
- Los needles son subcadenas con casefold: comprueban que la respuesta nombra los ficheros y símbolos correctos, no que cada frase sea cierta ni que una tarea se completara.
- La contabilidad de tokens sale de ejecuciones de replicación más ruidosas; un caso de ruta NestJS no devolvió contexto.
- El tiempo real incluye la latencia del proveedor y varió mucho; trata las diferencias inferiores al 30% como ruido y no afirmes una aceleración universal.
- La ejecución anterior con rutas explícitas, conservada en `cases/` solo como registro histórico, la línea base alfabética injusta y el recorte de 12.000 caracteres se descartaron; no los mezcles con estas cifras.
- La verdad de referencia se corrigió antes de la ejecución de referencia y dos needles de NestJS se revisaron tras inspeccionar las respuestas; las mismas respuestas se volvieron a puntuar sin nuevas llamadas al modelo.
- La evaluación offline de citas no juzga la prosa, no consulta al RAG y no afirma que una tarea se completó ni clasifica agentes. Es una prueba de humo: su conjunto esperado no es exhaustivo, las citas no listadas no son incorrectas y una línea o ancla existente prueba ubicación, no corrección.
- Las mediciones de indexado dependen del corpus, hardware, modelo de embeddings, proveedor y concurrencia; una sola ejecución no estima varianza.

## Enlaces útiles

- [Cambios en repositorios públicos: script y tareas](../evaluation/cross-repo/README.md)
- [Arnés A/B público y reproducible](../evaluation/novus-ab/README.md)
- [Resultados del A/B público](../evaluation/novus-ab/RESULTS.md)
- [Guía de evaluación offline](internals/EVALUATION.md)
- [Evaluador offline](../evaluation/evaluate_answers.py)
- [Dataset de evaluación demo](../evaluation/demo-impact.json)
