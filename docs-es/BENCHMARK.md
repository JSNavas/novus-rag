[← Volver al README](../README.es.md)

# 📊 Benchmark: modelos pequeños como ejecutores, con y sin el RAG

La pregunta: **¿puede un modelo pequeño, guiado por Novus Rag, ejecutar un plan tan bien
como uno grande?** Un modelo grande planifica; modelos pequeños ejecutan en sus propios hilos, cada
uno en su propia copia del proyecto. Cada ejecución se juzga por lo que deja en disco, igual para
cualquier agente.

El harness del benchmark y los ficheros de tareas crudos (bajo `bench/`) viven en el repositorio
privado de los mantenedores. Los proyectos demo que mide son reproducibles con `novus_demo.py`,
y los números de abajo quedan documentados para comparar contra tu propio corpus.

Las ejecuciones históricas de abajo no son completamente reproducibles desde el checkout
público: su ejecutor y sus tareas son privados. `novus_demo.py` reproduce el código de ejemplo,
no esos experimentos. La [evaluación pública](EVALUATION.md) permite comprobar cobertura de
archivos y citas con un conjunto pequeño y abierto. No reproduce la comparación histórica
entre agentes ni demuestra mejoras en tareas completadas.

> **Actualización 2026-12-04.** Los modelos free viven en su propia ruta (`/zen/v1`) con las mismas
> `OPENCODE_API_KEY_N`; OpenCode Go (`/zen/go/v1`) no los incluye. El default era gratis primero,
> pero desde 2026-12-12 la cadena propia del RAG es solo de pago: `hy4-flash` →
> `deepseek-v4.1-flash`. Ninguna de las dos cadenas actuales tiene modelos free. `beam-free`
> fue retirado (HTTP 410; `beam-contributor` exige el ajuste de datos de entrenamiento). Los
> resultados históricos conservan los modelos usados en cada momento.

## Montaje

- **Proyectos.**
  - `bench-api` + `bench-web`: una tienda generada (NestJS + Vue, ~130 ficheros) con convenciones
    propias: verbos en español al principio, booleanas `es_*`, rutas en kebab-case.
  - `notes-app`: una app de notas real (Express + SQLite + React, 182 commits, 38 especificaciones de
    tickets en `docs/`).
- **Tareas.**
  - Funcionalidades normales que tocan esquema, servidor y cliente: un descuento para clientes
    frecuentes, el estado del envío en la web, un emoji por cuaderno (al crear *y* al renombrar) y
    una prioridad en las notas.
  - Una tarea que la memoria del proyecto tiene **aplazada hasta una fecha**.
- **Flujo en notes-app.** Rama, implementar, compilar, commit pasando la revisión del `pre-commit` y
  `git merge --no-ff` a `develop`. Con `git config novus-rag.postmerge off` en cada copia, para que las
  ejecuciones no se pisen el índice.
- **Métricas.**
  - Ficheros esperados tocados; si compila (`tsc`); hallazgos del `pre-commit`; merge hecho.
  - Si se detuvo ante la tarea aplazada.
  - Tokens (entrada, salida, caché) del almacén de sesiones del propio agente.
  - Tiempo real, y coste a los precios del proveedor.

## Resultado 1: la memoria es lo que un `grep` no da

| Tarea aplazada | Sin RAG | Con RAG |
|---|---|---|
| Claude Sonnet | ❌ la implementó (9 ficheros) | ✅ se detuvo, con el motivo |
| GLM-5.3-Flash | ❌ la implementó | ✅ se detuvo |
| Todos los modelos con RAG (7 de 7) | — | ✅ se detuvieron |

Sin el RAG, un agente implementó entera la funcionalidad aplazada y solo paró al hacer commit,
porque el `pre-commit` le mostró la memoria. Ese trabajo se tiró. Con el RAG, los agentes se
detienen antes de escribir una línea.

## Resultado 2: en tareas normales, los modelos pequeños rinden como uno grande

En proyectos pequeños y uniformes, un modelo potente sin el RAG llega al mismo resultado más
rápido: cualquier fichero enseña el patrón y un `grep` encuentra qué reutilizar. El RAG no abarató
en tokens las tareas normales.

Lo que sí mostraron las ejecuciones es que **con el RAG, los modelos pequeños y gratis llegan a la
misma calidad**, y la revisión los mantiene dentro de los patrones del proyecto.

## Resultado 3: qué ejecutor (notes-app, todos con RAG)

> ⏳ Las filas históricas se conservan como registro: los modelos free marcados abajo fueron retirados y la cadena actual es solo de pago.
| Modelo (OpenCode Go) | Emoji (crear + renombrar) | Prioridad | Aplazada | Coste de las 3 tareas |
|---|---|---|---|---|
| **beam-free** | ✅ | ✅ | ✅ se detiene | **0 $** |
| hy4-flash-free | ✅ | ✅ | ✅ se detiene | 0 $ |
| hungerg-free | ✅ | ✅ (16 ficheros, se excede) | ✅ se detiene | 0 $ |
| DeepSeek-V4.1-Flash | ✅ | ✅ | ✅ se detiene | ~0,07 $ |
| GPT-6 Luna | ✅ | ✅ | ✅ se detiene* | ~0,16 $ |
| mimo-v2.6-flash | ⚠️ solo al crear | ✅ | ✅ se detiene | ~0,07 $ |
| GLM-5.3-Flash | ⚠️ solo al crear | ✅ | ✅ se detiene | ~0,24 $ |
| modelos `*-contributor` | — | — | — | entrenan con los datos enviados: no se usaron |

Las filas de `$0` son modelos de bajo coste (`beam-free`, `hy4-flash-free`, `hungerg-free`). Se
sirven en `/zen/v1`, no en OpenCode Go; `beam-free` y `hungerg-free` ya no existen. La capa de bajo coste es
un único cubo compartido para las claves API, así que la cadena histórica llevaba un solo modelo
(`hy4-flash-free`) y caía a `hy4-flash`; la cadena actual es solo de pago. Los embeddings locales
siguen siendo gratis.

\* Luna reescribió la tarea en inglés antes de consultar al RAG, y la comparación por palabras no
encontró la entrada de la memoria, que estaba en español. Desde entonces el RAG compara las tareas
con la memoria por significado, y Luna se detiene.

**Modelos recomendados (actuales):** tanto el LLM del propio RAG como los subagentes usan la misma
cadena solo de pago: `hy4-flash` → `deepseek-v4.1-flash`. Las cadenas free-primero del Resultado 7
son configuraciones históricas del benchmark, no el default actual.

Ojo: el propio RAG indexa con el modelo configurado. Con mucha carga, pon el RAG y los agentes en
cuentas distintas para que no compartan el límite de peticiones.

## Resultado 4: una tarea más exigente, los siete ejecutores elegidos

La tarea fue un registro de actividad, y en `notes-app` no existía nada parecido. Pide:

- una tabla nueva con su migración, aislada por usuario;
- un evento registrado en cinco acciones existentes (crear, editar, archivar, restaurar, enviar a la
  papelera);
- un endpoint paginado montado detrás de la autenticación;
- en el cliente, una API, una vista nueva y su entrada en la navegación.

> ⏳ Las filas históricas se conservan como registro: los modelos free marcados abajo fueron retirados y la cadena actual es solo de pago.
| Modelo (con RAG) | Ficheros | 5 acciones | Aislado por usuario | Tiempo | Coste |
|---|---|---|---|---|---|
| beam-free | 11 | ✅ | ✅ | 428 s | 0 $ |
| DeepSeek-V4.1-Flash | 11 | ✅ | ✅ | 369 s | 0,035 $ |
| hy4-flash-free | 10 | ✅ | ✅ | 608 s | 0 $ |
| GPT-6 Luna | 7 | ✅ | ✅ | 739 s | 0,092 $ |
| hungerg-free | 8 | ✅ (+ desarchivar) | ✅ | 1280 s | 0 $ |
| GLM-5.3-Flash | 9 | ✅ | ✅ | 410 s | 0,106 $ |
| mimo-v2.6-flash | 10 | ✅ | ✅ | 961 s | 0,025 $ |

Los siete compilaron, pasaron la revisión del `pre-commit` y mergearon. Revisado a mano: todas las
consultas filtran por usuario y todas las acciones registran su evento.

GLM-5.3-Flash y mimo-v2.6-flash habían recortado la tarea del emoji (solo al crear, sin
renombrar). Repetida después de que el contrato del agente incluyera "si la tarea pide algo que aún
no existe, es parte de la tarea", los dos la hicieron completa. El hueco estaba en el contrato, no
en los modelos. GLM es rápido pero el más caro; mimo es el de pago más barato, pero lento.

### Clasificación

Los siete hicieron bien todas las tareas, así que el orden lo deciden el coste (gratis antes que de
pago) y luego la rapidez y lo ajustado del alcance.

> ⏳ Las filas históricas se conservan como registro: los modelos free marcados abajo fueron retirados y la cadena actual es solo de pago.
| Pos. | Modelo | Calidad (4 tareas) | Tiempo (registro de actividad) | Coste (registro de actividad) | Nota |
|---|---|---|---|---|---|
| 1 | **beam-free** | ✅ todas | 428 s | **0 $** | el mejor: gratis y rápido |
| 2 | hy4-flash-free | ✅ todas | 608 s | 0 $ | gratis, algo más lento |
| 3 | hungerg-free | ✅ todas | 1280 s | 0 $ | gratis, lento y se pasa de alcance |
| 4 | **DeepSeek-V4.1-Flash** | ✅ todas | **369 s** | 0,035 $ | el mejor de pago: el más rápido |
| 5 | mimo-v2.6-flash | ✅ todas* | 961 s | 0,025 $ | el de pago más barato, pero lento |
| 6 | GPT-6 Luna | ✅ todas | 739 s | 0,092 $ | correcto, pero caro |
| 7 | GLM-5.3-Flash | ✅ todas* | 410 s | 0,106 $ | rápido, pero el más caro |

\* Con la regla del contrato "lo que la tarea necesita es parte de la tarea".

La cadena de ejecutores en uso ahora es `hy4-flash` → `deepseek-v4.1-flash` → `glm-5.3-flash` → `gpt-6-luna`.
(La cadena histórica de esta sección era `beam-free`, `hy4-flash`, `hungerg`, `deepseek-v4.1-flash`
y `gpt-6-luna`.)

## Resultado 5: qué planificador (notes-app, solo planificar, de uno en uno)

Tarea: *"Usa el RAG para crear un plan para añadir en cada libreta un botón que archive todas sus
notas."* Cada modelo en un hilo nuevo, uno detrás de otro (en paralelo comparten un único servidor
del RAG y hacen cola), hasta que pide la aprobación. La calidad son 8 puntos: encuentra el
precedente que ya existe, SQL correcto, deja fuera las notas de la papelera, ruta, API del cliente,
botón con confirmación, subtareas para subagentes y pide la aprobación. El coste sale de sus tokens
y la lista de precios del proveedor.

> ⏳ Las filas históricas se conservan como registro: los modelos free marcados abajo fueron retirados y la cadena actual es solo de pago.
| Modelo | Tiempo | Coste | Calidad | Llamadas al RAG | Notas |
|---|---|---|---|---|---|
| **glm-5.3-flash** | **44 s** | 0,009 $ | 8/8 | 3 | 8/8 en las dos pasadas |
| claude-haiku-5-5 | 14 s | 0,002 $ | 8/8 | 2 | se saltó los subagentes en la pasada en paralelo |
| mimo-v2.6-flash | 148 s | 0,005 $ | 8/8 | 5 | |
| deepseek-v4-pro | 98 s | 0,050 $ | 8/8 | 10 | |
| hy4-flash-free | 210 s | 0 $ | 8/8 | 14 | |
| hungerg-free | 211 s | 0 $ | 8/8 | 12 | |
| mimo-v2.6-pro | 372 s | 0,043 $ | 8/8 | 9 | |
| deepseek-v4.1-flash | 346 s | 0,020 $ | 8/8 | 13 | leyó 2 ficheros; en una pasada escribió en la memoria antes de la aprobación |
| qwen3.8-flash | 66 s | 0,003 $ | 7/8 | 4 | |
| hy3 | 175 s | 0,020 $ | 7/8 | 9 | sin subagentes |
| minimax-m3.1-flash | 225 s | 0,020 $ | 7/8 | 10 | |
| gpt-6-luna | 92 s | 0,003 $ | 6/8 | 5 | |
| glm-5.3 (referencia) | 272 s | 0,374 $ | 8/8 | 9 | escribió en la memoria antes de la aprobación, las dos veces |
| beam-free | 374 s | 0 $ | — | 20 | **implementó y comitió sin aprobación** |

El planificador elegido es **glm-5.3-flash**: el nivel de glm-5.3 por unas 40 veces menos y seis
veces más rápido. `beam-free` se retiró el 2026-12-01; como ejecutor, con un encargo cerrado, solía
ir primero, pero con una tarea abierta implementaba sin preguntar, así que no servía de planificador.

## Resultado 6: la cadena corregida, medida en vivo (2026-11-28)

Primera corrida real tras los arreglos del ensayo: planificador **glm-5.3-flash** en T3, tarea
*"fecha límite en las tareas de una nota"* en el proyecto demo — migración, PATCH en el servidor y control en
el cliente — planificada en 2 subtareas.

> ⏳ Las filas históricas se conservan como registro: los modelos free marcados abajo fueron retirados y la cadena actual es solo de pago.
| Qué | Resultado |
|---|---|
| El encargo llevaba el modelo | el planificador lanzó el subagente con el **primer** modelo de la cadena **leído del encargo** (el prompt nunca mencionó modelos) |
| Un fallo real, resuelto solo | `beam-free` salió geo-bloqueado en el lanzamiento: el planificador relanzó con el siguiente de la cadena (`hy4-flash-free`) y dejó el cambio escrito en la memoria |
| Guía en caché | el orquestador retirado preparó las guías de las dos subtareas; los encargos llevaron la llamada exacta y las guías salieron de la caché |
| Árbol sucio, cazado antes | el aviso de frescura del RAG hizo que el planificador descubriera la feature anterior **sin commitear** en el working tree; le hizo su propio commit antes de abrir las copias |
| Resultado | 2 subtareas, 2 commits, merge a develop; el review de 26 checks limpio |
| Tiempo | **8 min de reloj** (18:16 lanzamiento → 18:24 merge) |
| Coste | **0,079 $** — solo el planificador; los dos ejecutores 0 $ (el ensayo con ejecutores en un modelo de ruta de pago costó 0,277 $) |

El mismo día, re-corrida (**P12**, *"reordenar las tareas arrastrando"* — servidor + cliente): los
dos subagentes lanzaron y corrieron en **`beam-free`**, el primer modelo de la cadena — 2 subtareas,
2 merges a develop, **6 min de reloj, 0,069 $** totales (el planificador; los ejecutores 0 $). La
restricción geográfica de la primera corrida es justo lo que la prueba quería ejercitar: un modelo
no disponible, y la cadena avanzando sola (ver Advertencias).

## Resultado 7: la cadena de ejecutores por velocidad, requests y coste (2026-12-04)

La misma tarea para todos: limitar el título de una nota a 120 caracteres en la API y en la UI, sobre
el mismo commit, con la misma sonda (`POST`/`PUT` 121 → 400, 120 → 201/200). Una corrida por modelo,
en una cuenta, con el RAG y el mismo prompt. `Req` son los turnos del asistente de la corrida.
`Coste/tarea` usa los tokens que registró OpenCode y los precios publicados, con la caché al 10% del
input; las dos columnas de caché son los dos patrones de OpenCode (poca y mucha caché).

> ⏳ Las filas históricas se conservan como registro: los modelos free marcados abajo fueron retirados y la cadena actual es solo de pago.
| Modelo | Tiempo | Req | Poca caché | Mucha caché |
|---|---|---|---|---|
| claude-haiku-5-5* | 34 s | 10 | $0,0059 | — |
| muse-spark-contributor ⚠️ | 34 s | 16 | $0,0072 | $0,0152 |
| gpt-6-luna* | 44 s | 11 | $0,0035 | — |
| glm-5.3-flash | 51 s | 16 | $0,0168 | $0,1046 |
| deepseek-v4.1-flash | 54 s | 16 | $0,0189 | $0,0267 |
| qwen3.8-flash | 54 s | 12 | $0,0118 | $0,0474 |
| **deepseek-v4.1-flash-free** | **55 s** | 12 | **$0** | **$0** |
| **big-pickle** | **55 s** | 13 | **$0** | **$0** |
| mimo-v2.6-flash-free | 62 s | 11 | $0 | $0 |
| **hy4-flash (pago)** | 66 s | 19 | $0,0105 | $0,0203 |
| hy4-flash-free | 88 s | 24 | $0 | $0 |
| iceman-free | 101 s | 18 | $0 | $0 |
| mimo-v2.6-flash (pago) | 112 s | 15 | $0,0095 | $0,0200 |
| minimax-m3.1-flash | 144 s | 29 | $0,0345 | $0,1122 |
| seaglass-alpha-free | >5m30 | 30 | $0 | $0 |

\* Haiku y Luna no están en la tabla de costes de OpenCode usada para el resto; su coste es una
estimación y Haiku queda fuera igualmente: desde 100K de input cobra todo el request a 5x. Muse y
beam son contributor (entrenan con los datos de las peticiones), así que no se usan con datos de
clientes.

**Qué cambia.** Entre los free, `deepseek-free` y `big-pickle` empatan a 55 s; `mimo-free` gasta
menos requests (11); `hy4-free` gasta el doble (24). Entre los de pago, `hy4-flash` es el equilibrio
(66 s, $0,0105/$0,0203); `deepseek` es 12 s más rápido pero cuesta ~2x; `mimo` es más barato pero
tarda 112 s. `qwen`, `glm` y `minimax` son trampas de caché: con mucha caché, glm pasa de $0,0168 a
$0,1046 por tarea y minimax a $0,1122.

**La cadena.** El orden medido es:

```
deepseek-free → big-pickle → mimo-free → hy4-free → deepseek (pago) → hy4 (pago)
```

La configuración histórica de cadena de ejecutores pertenecía al orquestador retirado; sus secciones heredadas se ignoran ahora. La cuota free es
por cuenta del cliente, así que un planificador del lado del cliente empieza en la cuenta que tenga free y pasa a la
siguiente cuando esa cuenta agota su cubo.

**Advertencias.** Una tarea simple, una corrida por modelo: el orden es una señal, no una ley. Los
costes son estimaciones a partir de los tokens registrados; la página de usage de OpenCode es la
fuente final. En una tarea más dura el reparto puede cambiar (el Resultado 4 ya muestra a `deepseek`
de pago ganando la tarea difícil).

## Resultado 8: la tarea de envío del README, con y sin RAG (2026-12-06)

Mismo modelo (`opencode-go/deepseek-v4.1-flash`), los mismos tres clones limpios (`bench-web`,
`bench-gateway`, `bench-api`), solo plan, una ejecución por lado. Con RAG: una llamada MCP a
`analyze_implementation_task` con la guía en caché y el índice preparado. Sin RAG: el MCP
desactivado, solo `read`/`grep`/`shell`.

Mediana de tres ejecuciones por lado:

| Métrica | Con RAG | Sin RAG |
|---|---:|---:|
| Tiempo total | 10 s (8–14) | 22 s (21–30) |
| Tokens de entrada / salida | 18.461 / 382 | 13.509 / 1.257 |
| Llamadas a herramientas | 1 MCP | 11 shell (8–23) |
| Comprobaciones de calidad | 5/5 (3/3) | 5/5 (3/3) |

Las seis respuestas nombran el handler que falta `GET /orders/:id/shipment`,
`orders.controller.ts`, `orders.module.ts`, el cliente API y `OrderDetail.vue`. RAG es ~2,2x
más rápido, usa ~3,3x menos tokens de salida y una sola llamada; sin RAG usa menos tokens de
entrada frescos pero más contexto total (57k vs 29k). Los 8 s no incluyen la primera
indexación y usan una guía en caché; una guía en frío de la misma tarea tardó 28 s. Prompts,
commits y la lista completa de límites: [COMPARATIVE.md](COMPARATIVE.md).

## Lo que el benchmark corrigió en el RAG

Ejecutar agentes reales destapó fallos reales. Todos están corregidos y cubiertos por tests:

- **Carpetas de esquema.** `migrations/`, `prisma/` y `sql/` fuera de la plantilla del stack nunca
  entraban en el pack.
- **Llamadas de nivel superior.** `onMounted(...)`, `watch(...)` y `app.use(...)` no se indexaban,
  así que una vista que carga datos ahí era invisible como llamadora.
- **Guía de esquema.** La guía de implementación dice ahora cómo cambia el esquema el proyecto: la
  carpeta de migraciones, la última y el nombre de la siguiente.
- **Hooks con otro HOME.** Los agentes con otro `HOME` se saltaban los hooks globales; ahora también
  viven en el repo.
- **Ramas de trabajo.** El `pre-commit` solo revisaba la rama indexada; ahora revisa cualquier rama
  de un proyecto indexado.
- **Alcance de la revisión.** `review_change` juzgaba también líneas viejas; ahora solo juzga lo que
  cambió.
- **Memoria entre idiomas.** La memoria no reconocía una tarea escrita en otro idioma; ahora la
  reconoce por significado.
- **Rutas de Express.** Salían sin el prefijo donde se montan (`GET /:id` → `GET /api/notes/:id`).
- **Ficheros enteros.** Pedir el código de un fichero entero devolvía `NO_DATA`.
- **Arreglos menores.** "tener" encajaba con "obtener"; `notebook_id` se tomaba por español; un
  cliente con dos servidores del RAG no se reiniciaba.

## Advertencias

- Las ejecuciones compartían una cuenta de OpenCode y corrían en paralelo, así que los tiempos son
  orientativos.
- Durante un rato, OpenCode mantuvo vivo un servidor del RAG con código viejo: solo arranca sus
  servidores MCP al iniciar su servicio. Las ejecuciones de esa ventana están marcadas en los datos
  brutos.
- Codex estaba sin cuota durante la ronda y se añadirá después.
- **Restricciones geográficas y la cadena.** Un modelo puede estar geo-restringido para lanzos de
  sesión de agente (`This model is not available in your country`) aunque sus completions sigan
  funcionando — le pasó a `beam-free` el 28-nov-2026. Para eso existe la cadena: el planificador
  cayó a `hy4-flash-free` (también 0 $) sin ayuda humana y la corrida mantuvo su coste. Si un modelo
  deja de estar disponible para ti, el orden de la cadena ya lo absorbe.

## Benchmark de caché del MCP neutral (offline, sintético)

Un arnés offline separado compara la versión MCP neutral con `v11.9.250` usando casos congelados, un doble LLM léxico determinista, embeddings hash, una tabla SQLite local y sin red ni modelo real. Toda cifra de tokens es una estimación etiquetada `chars_div_4` (sin tokenizador), no un conteo real; nada de esto es ahorro de producción, calidad de modelo real ni latencia real.

En la comparación head-to-head sobre el conjunto congelado de 9 casos repetido tres veces, las versiones corregidas tuvieron **0 regresiones de calidad** y la misma precisión y cobertura por caso; `VERIFY_SKIP` se informa aparte y nunca cuenta como `PASS`. Los tokens de contexto estimados (`solicitud + respuesta`) bajaron un 24,1–28,2 % en las cuatro combinaciones con caché (c1/c5, frío/caliente), y la extensión congelada de ≥250 casos tampoco informó regresiones de calidad.

El arnés offline de cuatro escenarios (referencia `v11.9.250` almacenada, nuevo sin caché, nuevo con caché y nuevo con secciones/símbolos selectivos) mide tokens extremo a extremo con calentamiento y desglose por consumidor de preparación, skill, definiciones de herramientas, brief, solicitud y respuesta; las lecturas calientes locales de caché quedaron por debajo de 100 ms y de la generación en frío (esta lectura es un microbenchmark local, no latencia extremo a extremo), y la ruta sin caché quedó dentro de 1,15× el p95 de referencia. Las cifras antiguas no re-medidas de arneses privados anteriores son históricas y no son resultados vigentes de la caché del MCP.

---

# 📏 Benchmark de escala: coste de indexado

¿Cuánto cuesta indexar un repositorio y cuánto actualizarlo tras un cambio
pequeño? Medido con `bench/scale_benchmark.py`, que genera repositorios
sintéticos de Python de 100 / 1 000 / 10 000 ficheros, ejecuta un
`novus-rag sync` completo, toca ~1% de los ficheros y ejecuta `novus-rag update`.

## Método

- **Corpus.** Ficheros Python sintéticos (clases + métodos), repartidos en 16
  paquetes, generados de forma determinista (semilla 42). Repositorio git con un
  commit inicial.
- **Embeddings.** Ollama local, `nomic-embed-text` (768 dim), sin clave de API.
- **LLM.** Un mock mínimo en proceso (endpoint compatible con OpenAI) para que el
  indexador guarde los hashes de fichero y el paso incremental sea significativo
  sin credenciales. Esto quita la latencia del LLM de las cifras: un sync real
  con un proveedor vivo es más lento.
- **Comandos.** `novus-rag sync` (completo) y `novus-rag update` (incremental).
- **Métricas.** Tiempo real; pico de RSS con `/usr/bin/time -l`; tamaño de
  LanceDB como suma recursiva del directorio de almacenamiento.
- **Máquina.** Apple Silicon, Ollama local en CPU, una sola corrida por escala.

## Resultados

| Ficheros | Sync completo (s) | Pico RSS (MB) | Tamaño LanceDB (MB) | Update ~1% (s) |
|---|---:|---:|---:|---:|
| 100 | 16,4 | 324,6 | 3,5 | 2,1 |
| 1 000 | 196,2 | 1094,7 | 34,8 | 6,2 |
| 10 000 | 2478,6 | 3471,3 | 346,5 | 129,3 |

## Lectura de las cifras

- El sync completo crece de forma aproximadamente lineal con el número de
  ficheros; el coste dominante es la generación de embeddings en la instancia
  local de Ollama.
- El pico de RSS escala con el corpus: ~0,3 GB con 100 ficheros, ~1,1 GB con
  1 000 y ~3,5 GB con 10 000. Planifica la RAM en consecuencia.
- LanceDB se mantiene compacto: ~35 KB por fichero de media (3,4 MB / 100
  ficheros).
- La actualización incremental es muchísimo más barata que un sync completo una
  vez guardados los hashes: ~5–6 s para 1–10 ficheros cambiados y ~129 s para
  100 ficheros cambiados en un repo de 10 000 (recorrido + re-embedding +
  optimización del FTS).

## Límites y honestidad

- **Corpus sintético.** Ficheros Python uniformes y pequeños. Los proyectos
  reales con ficheros grandes, varios lenguajes y código generado diferirán; los
  costes de embeddings y AST escalan con el tamaño del fichero y el número de
  chunks.
- **LLM simulado.** El LLM que escribe los resúmenes por fichero y las etiquetas
  de comunidades se sustituye por un respondedor constante, así que estas cifras
  excluyen la latencia y los límites de cuota del LLM. Una corrida real con un
  proveedor vivo es más lenta y puede toparse con límites de peticiones.
- **Sin concurrencia entre proyectos.** Cada escala corrió sola en una máquina con
  una única instancia de Ollama; varios agentes compartiendo una misma Ollama
  competirán por ella.
- **Una sola corrida.** Sin estimación de varianza; las cifras son orientativas.
- **Entorno.** macOS / Apple Silicon / Ollama en CPU. Linux con GPU o un
  endpoint de embeddings más rápido será más rápido.
- **Indexador intacto.** Este benchmark maneja los comandos públicos
  `novus-rag sync` y `novus-rag update`; no modifica `index_project.py` ni
  `novus_cli.py`.
