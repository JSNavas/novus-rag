[← Volver al README](../README.es.md)

# 🧭 Planificador y subagentes

Un planificador (tu agente, con el modelo que elijas) divide una tarea en piezas cortas y se las
pasa a subagentes con modelos más baratos. Novus Rag les da a todos el mismo cerebro (la guía), la
misma memoria (Engram) y las mismas reglas. **No lanza agentes**: los lanza tu cliente (T3, Claude
Code, OpenCode…).

## El flujo

1. **Le das a tu agente una tarea o una pregunta** ("planifica esto", "¿cómo añadimos…?").
2. **Consulta al RAG.** `analyze_implementation_task(task, role="planner")` devuelve la guía
   completa, más las reglas del planificador y tu configuración `[executors]`.
   Si un método de dominio ya implementa la tarea, la respuesta es el símbolo, su evidencia literal
   y la pregunta *«¿es esto lo que querías o algo adicional?»* en vez de la guía: enséñasela al
   usuario y espera.
3. **Te enseña el plan.** Hasta que lo apruebes no escribe nada: ni código, ni commits, ni memoria.
4. **Aísla cada subtarea (su propia copia y rama, como lo haga su cliente), deja cada copia lista
   para compilar (una copia nueva trae el código, no `node_modules` ni `vendor`) y registra el plan.**
   `register_plan(title, task, subtasks)` recibe, por subtarea, `title`, `detail`, `files`,
   `workdir`, `branch`, `depends_on` y `queries` (el **texto exacto** de las llamadas al RAG
   que el planificador ya hizo y le sirven a esa subtarea: sin reescribirlas, traducirlas ni
   cambiar acentos, o el subagente no acierta la caché).
   número de plan ignora títulos de tareas que solo parecen planes (`P10 — …`). Guarda el plan en la
   memoria del proyecto y devuelve, por
   subtarea, su ticket (`P7-A`, `P7-B`…) y su **encargo**, escrito por el RAG:
   - dónde trabajar, y la parte y los ficheros de la subtarea;
   - la llamada a la guía de **esa subtarea**, que se está preparando en caché en ese momento,
     así que el subagente la recibe al instante y cubre sus propios ficheros (si la pide antes de
     que esté lista, espera a esa preparación en vez de lanzar otra);
   - las `queries` del planificador para esa subtarea: repítelas **carácter por carácter**,
     no parafraseadas, o fallan la caché y cuestan una llamada nueva; úsalas solo si a la
     guía le falta algo;
   - `review_change` con su ticket, que ya corre el compilador del proyecto;
   - el estilo de commit del proyecto, medido en su historial (más tus convenciones de la memoria);
   - no mergear, no lanzar agentes, `update_subtask` al terminar y qué devolver.

   El planificador pasa cada encargo **tal cual**. Un planificador con cualquier modelo da el
   mismo encargo.
5. **Lanza hasta `max_parallel` subagentes** — cada uno con el **primer** modelo de la cadena puesto
   en la llamada de lanzamiento (si lo omites, el subagente hereda el modelo del planificador); el
   resto de la cadena es solo respaldo. Marca cada subtarea como `in_progress` con su hilo
   y su modelo (`update_subtask`).
6. **Cada subagente es un ejecutor.**
   - Hace su parte y pasa `review_change`. Tiene 3 intentos; al tercero sin pasar, para y la
     subtarea vuelve al planificador como **bloqueada**.
   - Hace commit en su rama y marca la subtarea como `done` con su commit, o con un `reason`
     si no había nada que cambiar (ya existía). Las rutas relativas de su review se resuelven en su
     propia copia.
   - **Nunca lanza agentes ni mergea a la rama principal**.
7. **El planificador mantiene el ritmo.** Cuando uno termina, lanza el siguiente. Si un modelo se
   queda sin cuota, lo relanza con el siguiente de la cadena. Una subtarea bloqueada la arregla él,
   la relanza con un modelo más capaz o te pregunta.
8. **Integra.** Mergea en el orden de dependencias y revisa el conjunto. Cada merge dispara el
   `post-merge`: se actualiza el índice y la subtarea se cierra en la memoria.
9. **Recibes el resumen.** `plan_status(plan)` lista qué hizo cada subagente (hilo y modelo), los
   commits y lo pendiente.
10. **Al día siguiente, en otro chat**, `project_memory()` y `plan_status()` dicen cómo va el plan.

## Con o sin subagentes

| Modo | Quién ejecuta | Cuándo |
|---|---|---|
| `multi` | subagentes con modelos más baratos; el planificador integra | hay cadena en `[executors]`, o la tarea dice "con subagentes" |
| `solo` | el propio planificador, subtarea a subtarea | `mode = "solo"`, sin cadena, o la tarea dice "sin subagentes" |

La petición gana a la configuración, y el planificador no pregunta el modo: usa el que toca. En los
dos modos son iguales el plan, los tickets, la guía por
subtarea, el límite del review y `plan_status`; `solo` solo se salta las copias y los
lanzamientos, y termina con `novus-rag update`: sin merge, el post-merge no reindexa. Medido en el
mismo tipo de tarea: `multi` 291 s y 0,05 $, `solo` 411 s y 0,13 $ (un solo modelo lo hace todo, en
serie).
`novus-rag init` lo pregunta; `novus-rag config set executors.mode solo|multi` lo cambia.

## Qué recibe el planificador

Novus Rag es el cerebro y la memoria; las manos son tus agentes. El manual dice **qué** hace falta
para que un plan salga bien, nunca **cómo**: las herramientas, el aislamiento (worktree, clon, el
del propio cliente) y la integración (merge, PR, squash) son del agente y del equipo. No hace falta
un skill ni un prompt propio. Pídelo con tus palabras ("usa el RAG para planificar
esto"): la guía vuelve con el **manual completo** del planificador para el modo activo, numerado,
después de la guía. Cubre la memoria, comprobar lo que ya existe, la aprobación, las copias,
`register_plan` y sus encargos, los lanzamientos, leer cada diff, relanzar, mergear y cerrar.
Cualquier agente en cualquier cliente recibe los mismos pasos.

## Roles

| | Planificador | Ejecutor |
|---|---|---|
| Quién | pregunta o pide un plan | recibe una tarea concreta para implementar, o un ticket |
| Guía | la guía completa de la tarea | la guía completa de su subtarea (de la caché) |
| Reglas | plan, aprobación y `register_plan`; con subagentes, lanzar, relanzar e integrar; sin subagentes, ejecutar él cada subtarea | hacer su parte, commit en su rama, nunca lanzar agentes |

El rol se pasa con `role=`; si no, el RAG lo deduce del texto. Una pregunta o un plan es un
planificador; una tarea concreta, o una que trae un ticket, es un ejecutor. En la duda elige
ejecutor, la opción segura. Una llamada con ticket nunca recibe las reglas del planificador.

Son dos roles, no dos agentes: sin subagentes, el mismo agente tiene el rol planificador y, en cada
subtarea, el rol ejecutor.

## Configuración

```toml
[executors]
mode = "multi"          # o "solo"
chain = "custom"        # "custom" | "planner"
max_parallel = 3
primary  = ["opencode/deepseek-v4.1-flash-free"]
fallback = ["opencode/big-pickle", "opencode/mimo-v2.6-flash-free", "opencode/hy4-flash-free",
            "opencode-go/deepseek-v4.1-flash", "opencode-go/hy4-flash"]
```

`chain` decide qué recibe el planificador. Con **`custom`**, la guía lleva la cadena de arriba y la
regla de cuota de abajo. Con **`planner`** (por defecto si no hay cadena), no lleva ninguna: los
subagentes usan el mismo modelo que el planificador. Los nombres son genéricos
(`proveedor/modelo`), nunca una cuenta ni una instancia de un cliente. El planificador los traduce
a lo que tenga tu cliente y, con varias cuentas de un mismo proveedor, reparte los subagentes entre
ellas. Sin `[executors]`, el planificador trabaja solo.

La cadena del ejemplo es la medida en el Resultado 7 de [BENCHMARK.md](BENCHMARK.md): el ejecutor
free más rápido primero, luego los demás free, y los de pago solo al final. La regla de cuota es
fija, no configuración: si un modelo free informa que la cuota free de esa cuenta se agotó, se
asume agotado todo el cubo free de esa cuenta — no pruebes los demás free ahí; salta a la
siguiente cuenta y empieza otra vez por el primero. Cualquier otro fallo pasa al siguiente modelo
de la misma cuenta. Cuando ninguna cuenta tenga free, usa los modelos de pago del final. Esos
subagentes van por el cliente, así que consumen su cubo free OAuth, no las claves API del RAG. Para el propio planificador también basta un
modelo pequeño: glm-5.3-flash planificó como glm-5.3 por unas 40 veces menos (Resultado 5). El
asistente pregunta cuántos van a la vez; súbelo o bájalo con
`novus-rag config set executors.max_parallel N` — en cuentas free, más de 3-4 a la vez compra 429 y
esperas: escala cuentas, no solo el número. El servidor atiende `max_parallel` + 1 consultas a la
vez (mínimo 4), así que lo sigue solo.

**Mezclar proveedores.** Un planificador en un proveedor (por ejemplo tu suscripción de Claude) con
subagentes en otro (modelos de OpenCode, con cuota del plan) necesita un cliente que pueda lanzar los dos, como
T3. Un proxy local como FCC también puede asignar los niveles de Claude Code a otros modelos; ver
[INSTALL.md](INSTALL.md).

## Sin Engram

Los subagentes siguen funcionando: el rol se deduce y la guía viene de la caché, pero sin
`register_plan` el planificador escribe los encargos él mismo. Lo que se pierde
es la memoria: no hay tickets, ni estado entre chats, ni resumen desde la memoria. `novus-rag init`
ofrece instalar Engram.
