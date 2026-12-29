# Las respuestas del modelo no tienen plazo por defecto

Novus Rag **no** impone un límite de tiempo a la respuesta del modelo
configurado, ni en la **ruta de consulta MCP** (búsqueda, triage, analyze, el
resumidor, la construcción de guías y las llamadas de la CLI `ask`) ni durante
la **indexación** (resúmenes de intención de archivos, de comunidades del grafo
y convenciones). El modelo puede tardar lo que necesite. Novus Rag no adapta un
plazo al tamaño de la consulta, al prompt, al número de archivos, al proveedor
ni a los reintentos: no hay `wait_for` alrededor de una llamada al modelo ni
plazo de socket en los clientes de chat, por defecto.

Esto corrige una decisión anterior que escalaba plazos finitos con el trabajo.
Un modelo lento se cortaba en el socket del cliente antes de alcanzar su propio
plazo, y el corte se informaba como un error genérico de cuota. Ese corte ya no
existe en ninguna de las dos rutas.

## Qué sigue terminando una llamada

| Causa | Resultado |
| --- | --- |
| **Cancelación del cliente** (`task.cancel()`, desconexión MCP, Ctrl-C) | `asyncio.CancelledError` llega al llamador. Nunca se reescribe como timeout, como «sin datos» ni como éxito falso. Los semáforos se liberan en `finally`; una guía compartida sobrevive con `shield()`, pero el llamador cancelado no inicia una segunda. Si quien **construye** la guía se cancela o lanza una excepción, resuelve su future compartido como fallo y quita su entrada de `_GUIA_EN_CURSO` en `finally`: los esperadores despiertan, miran la caché y reintentan (o fallan explícitamente) en vez de colgarse de un future huérfano. |
| **Error del proveedor o del cliente** (HTTP 401/402/403/429/5xx, conexión rechazada, timeout de socket del proveedor o del usuario, cuerpo malformado) | Se clasifica por su causa concreta (`timeout`, `rate`, `quota`, `auth`...). El triage declara baja confianza en vez de afirmar relevancia; el resumidor dice que la sección no se generó; nada se guarda en caché. |
| **Plazo explícito del usuario** | Se respeta como límite finito. Es opcional: ver abajo. |
| **Tope de tokens de salida** (`max_tokens`) | Puede dar `finish=length`. Una respuesta cortada o vacía se declara como tal y nunca se cachea como completa. |

No se inventa una respuesta a partir de un resultado parcial. Un modelo que
agotó el tiempo o falló nunca se convierte en «NO_DATA» (falta de datos en el
índice) ni en error de cuota, salvo que esa sea la causa real clasificada.

## Plazos explícitos (opcionales)

Los únicos plazos finitos son valores **que el usuario escribió**. Los defaults
están vacíos: no configurar nada significa «sin plazo», no un límite oculto.

```toml
# .novus-rag.toml en la raíz del proyecto, o ~/.novus-rag/config.toml
[mcp]
query_timeout = 600          # consulta entera, cada subconsulta y cada llamada al modelo

[llm]
primary_timeout = 900        # un intento de la cadena de endpoints/fallbacks

[indexing]                  # opcional: sin estas claves la indexación no tiene plazo
api_timeout = 600           # resúmenes de comunidades
intent_timeout = 600        # resúmenes de archivos (env heredado: NOVUS_INTENT_TIMEOUT)
conventions_timeout = 600   # convenciones (env heredado: NOVUS_CONVENTIONS_TIMEOUT)
```

```bash
export NOVUS_RAG_QUERY_TIMEOUT=600     # igual que [mcp] query_timeout
export NOVUS_LLM_PRIMARY_TIMEOUT=900   # igual que [llm] primary_timeout
export NOVUS_INDEXING_API_TIMEOUT=600  # igual que [indexing] api_timeout
export NOVUS_INTENT_TIMEOUT=600        # igual que [indexing] intent_timeout
export NOVUS_CONVENTIONS_TIMEOUT=600   # igual que [indexing] conventions_timeout
```

Precedencia: entorno > `.novus-rag.toml` del proyecto > TOML del workspace >
`~/.novus-rag/config.toml` del usuario. Un valor malformado o no positivo
significa «sin plazo», no un error. Un valor con comillas y comentario usa el
primer número, como en el resto de la configuración. **Ambos valores usan un
solo parser**: un `primary_timeout` negativo no puede convertirse en un plazo
positivo.

El TOML del proyecto se lee desde el **cwd del proceso**, que es la raíz del
proyecto indexado principal en el servidor MCP: una sección `[mcp]`/`[llm]` en
el `.novus-rag.toml` de ese proyecto sí se respeta de verdad. Límite: desde un
punto de entrada fuera del cwd (servidor lanzado desde otro directorio, o el
paquete usado como biblioteca) la ruta de consulta no conoce la raíz en disco
que corresponde a un nombre del índice, así que no puede leer el TOML de otro
proyecto ahí. Pasa `project_dir` a `novus_deadlines.query_timeout()` /
`attempt_timeout()` de forma explícita, o usa una variable de entorno o la
configuración de workspace/usuario. Para el proyecto del cwd es una lectura
real, no una aproximación documentada.

`query_timeout`, si está definido, acota el envoltorio de búsqueda
single/multi, las subconsultas de analyze, el triage, el helper rápido de
negocio, el resumidor y las llamadas de respuesta/reformulación de la CLI
`ask`, y se pasa al cliente de chat como plazo de socket. `primary_timeout`,
si está definido, acota **todos** los intentos del endpoint, incluido el
último o el único modelo de la cadena, y reserva la mitad del plazo del
llamador para los fallbacks restantes. Ninguno tiene valor por defecto.

La sección `[timeouts]` eliminada (`provider_factor`, `triage_max`,
`summarizer_socket`, `guide_wait`, ...) y sus variables `NOVUS_RAG_*` ya no
existen: definirlas no tiene efecto y no debe aprovecharse. La espera de una
guía en curso, el número de proyectos, el número de archivos indexados y el
tamaño del prompt no crean plazo. Los límites locales de seguridad (semáforos,
embeddings, probes, llamadas a git/subprocess) no son respuestas del modelo y
siguen acotados.

## Límites del proveedor y del cliente (precisos)

Quitar los plazos de Novus Rag no quita los límites de otras capas. Lo que todavía
puede terminar una petición:

* **Clientes de chat compatibles con OpenAI** (`openai.AsyncOpenAI`, para
  OpenRouter y endpoints compatibles): el SDK usa por defecto **600 s totales
  con 5 s de conexión** cuando no se da un plazo. Tanto la ruta de consulta como
  la indexación pasan `timeout=None`, que desactiva el temporizador del SDK; el
  timeout propio del servidor del proveedor sigue aplicando y no es conocible
  desde el cliente.
* **Clientes compatibles con Anthropic** (`anthropic.AsyncAnthropic`, cuando
  `NOVUS_LLM_BASE_URL` habla Messages API): el SDK también usa **600 s por
  petición** por defecto. La ruta de consulta pasa `timeout=None` para
  desactivarlo; un proxy o el servicio puede cerrar la conexión igualmente.
* **Cadena de endpoints de `llm.complete`**: sin `primary_timeout` explícito no
  hay plazo por intento ni para toda la cadena, ni en consultas ni durante la
  indexación. Siguen los cortocircuitos por cuota, autenticación, ritmo y
  timeouts observados del proveedor, y el llamador puede cancelar en cualquier
  momento.
* **Ruta directa de OpenCode** (`urllib` en un hilo de trabajo): `timeout=None`
  significa sin plazo de lectura de socket; solo el SO o el proveedor pueden
  terminar una conexión detenida. Un llamador cancelado marca la fila tardía
  del ledger como no consumida, en lugar de ocultar los tokens gastados.
* **Límites del servidor del proveedor**: tokens máximos de salida, tamaño de
  petición, límites de frecuencia y ventanas de mantenimiento los decide el
  proveedor, no Novus Rag.

## La indexación (misma política, claves opcionales propias)

`novus_deadlines` cubre también la indexación. El indexador
(`index_project.py`) imponía 90 s a las comunidades, 45/120 s a los resúmenes de
archivos y 90/180 s a las convenciones; esos valores por defecto **ya no
existen**. Las tres fases de chat esperan al modelo configurado sin temporizador
de Novus Rag ni plazo de socket:

| Fase | Plazo impuesto antes | Ahora |
| --- | --- | --- |
| Resúmenes de comunidades | `API_TIMEOUT = 90 s` (socket + `llm.complete`) | ninguno por defecto; opcional con `[indexing] api_timeout` / `NOVUS_INDEXING_API_TIMEOUT` |
| Resúmenes de archivos/intenciones | 45/120 s (`NOVUS_INTENT_TIMEOUT`) + `wait_for(+2 s)` | ninguno por defecto; opcional con `[indexing] intent_timeout` / `NOVUS_INTENT_TIMEOUT` |
| Convenciones | 90/180 s (`NOVUS_CONVENTIONS_TIMEOUT`) + pausas por 429 | ninguno por defecto; opcional con `[indexing] conventions_timeout` / `NOVUS_CONVENTIONS_TIMEOUT` |

Un valor explícito se pasa a `llm.complete` y, mediante
`client.with_options(timeout=...)`, al cliente de chat de esa llamada. La
llamada de intención conserva el `wait_for` exterior de `+2 s` **solo** cuando
existe ese plazo, para que los reintentos del SDK no lo dejen sin efecto. Sin
plazo explícito no hay temporizador exterior: la cancelación, los errores del
proveedor y las pausas por 429 siguen funcionando como antes. El cliente
compartido mantiene `timeout=None`; el plazo explícito de un llamador no se
filtra a otras llamadas.

Un resumen cortado (`finish=length`) no se guarda como completo: el archivo
conserva un hash vacío y la siguiente sincronización vuelve a pedirlo. Una fase
fallida o cancelada nunca escribe un registro que afirme una salida del modelo
que no se produjo. `[mcp] query_timeout` y `[llm] primary_timeout` no fijan
plazos de indexación; un `primary_timeout` explícito sí puede acotar más un
intento de endpoint.

## Límites locales de seguridad (sin cambios)

Estos no son esperas de una respuesta del modelo y siguen acotados para que un
fallo local no cuelgue el servidor:

* espera del semáforo del resumidor: 240 s (bloqueo local, no latencia del proveedor);
* semáforos de archivos/intenciones y comunidades en la indexación (bloqueos
  locales, nunca esperas del modelo);
* llamadas de embeddings: 60 s (recuperación, no respuesta de chat);
* probes: 120 s por defecto por check `command` y 300 s por espera del runner `index`/`answer` salvo que el check fije `timeout`; un fallo nunca bloquea un intento posterior;
* verificación: 60 s por cada `verify_file`;
* llamadas a git/subprocess en indexación, hooks y CLI: 3–30 s cada una.

## Cancelación, errores y cachés

`asyncio.CancelledError` se vuelve a lanzar en cada frontera de consulta y de
indexación. Los fallos y los resultados cortados nunca se cachean. La política de plazos
explícitos forma parte de la identidad de caché de las cachés de respuesta
multiproyecto y de un proyecto, de la caché del resumidor, de la caché de scores del triage, de la
caché del informe `analyze` y de la caché de guías: quitar o cambiar un plazo
definido por el usuario invalida una respuesta generada bajo él, en vez de
servir como completa una respuesta quizá cortada. Sin plazos explícitos la
etiqueta es una constante estable.

Las llamadas correctas siguen informando de tokens de salida en
`TRIAGE_USAGE`/`TRIAGE_RESULT` y en la traza de analyze. Un timeout, una cola
ocupada y un proveedor caído informan `tokens=0` con el motivo; una petición
abandonada conserva los tokens gastados en el ledger, pero se marca como no
consumida por el llamador.

`llm.Completion` también expone los **tokens de entrada** informados por el proveedor en su
cuarto campo, `prompt_tokens` (por defecto `None`, para no afectar a los llamadores existentes).
Los arneses pueden registrar `prompt_tokens` y `completion_tokens` por llamada; el fixture público
de A/B en `evaluation/novus-ab/` lo hace. Los bytes de contexto nunca se deben usar como
estimación de tokens, y de ellos no se deriva ningún precio.

## Evidencia y limitaciones

`novus_deadlines.py` se distribuye como módulo de nivel superior en el wheel y
el sdist. La suite sin conexión `test/test_no_model_deadline.py` ejercita las
fronteras reales de triage, resumidor y búsqueda con un reloj controlado: un
modelo falso que «tarda» 4000 s (muy por encima de los antiguos techos de
600/900 s) devuelve una respuesta completa sin ni un solo `wait_for` con plazo,
mientras la cancelación explícita, los fallos del proveedor, los reintentos,
las cachés y las tareas concurrentes conservan su comportamiento.
`test/test_indexing_no_model_deadline.py` hace lo mismo para `process_file`,
`index_graph_semantically` y `index_conventions`, incluido un índice grande,
entradas EN/ES, plazos explícitos opcionales, cancelación, reintentos y el plazo
finito de los embeddings. La evidencia histórica de consultas se escribió como JSON con un arnés que no forma parte del checkout público. Los tests públicos de arriba son la comprobación reproducible. Puedes inspeccionarlos o adaptarlos para registrar tu propia evidencia para tu configuración.

Estos tests no usan credenciales, proveedor ni índice real. Prueban que
**Novus Rag** no añade plazo en ninguna de las dos rutas; no pueden probar que un
proveedor concreto responderá una petición arbitrariamente lenta. No se afirma
ninguna medición en vivo. Una comprobación real exigiría una cuenta aislada y
sus claves; eso queda deliberadamente fuera de alcance porque aquí no se usa
ningún secreto ni estado real.
