[← Volver al README](../README.es.md)

# Revisión: qué detecta y cómo usarla

`novus-rag review`, el hook de pre-commit y `review_change` ejecutan la misma revisión estática y difieren en qué cuenta como línea cambiada: qué detecta, cómo usarla y leerla, y cómo ajustarla.

## Uso rápido

```bash
novus-rag review
novus-rag review --staged
novus-rag review src/payments/process.py
```

Sin argumentos revisa líneas cambiadas de código contra `HEAD`; `--staged` revisa el índice de Git (lo que ejecuta pre-commit); con rutas explícitas revisa esos ficheros, pero sigue juzgando solo las líneas cambiadas respecto a `HEAD`.

Solo se juzgan las líneas cambiadas; el código viejo que nadie tocó no bloquea. No se llama a ningún LLM; todo corre en local. Convenciones medidas, reglas mayoritarias, llamadores y tests salen del índice; un proyecto que no está indexado igualmente recibe las comprobaciones locales, y la revisión avisa de que no hay reglas contra las que revisar.

En `--staged`, un fichero del árbol de trabajo que difiere del blob del índice recibe `VERIFY_SKIP` con `reason=staged_content_differs`.

## Qué detecta

Las comprobaciones se agrupan en estas familias:

| Familia | Qué comprueba |
|---|---|
| Convenciones medidas | Patrón de nombres medido sobre el índice (idioma, orden y elección del verbo, mayúsculas; tablas, columnas, booleanas, claves, fechas, ficheros, rutas) y reglas mayoritarias (`any`, `console.*`, capas, DTOs, campos duplicados). |
| Arquitectura | Acceso a datos en un controller, queries en un service, DTO sin validación `@Is*`. |
| Impacto olvidado en el mismo proyecto | Llamadas que quedan a un método o función que el cambio eliminó o renombró, llamadores de métodos cambiados fuera de la edición, y tests existentes sin actualizar. |
| Impacto de rutas entre repositorios | Un cambio que elimina o renombra una ruta HTTP que llama otro repositorio indexado; avisa con el repositorio, el fichero y la función. Solo es un aviso, no bloquea. |
| Impacto de campos entre repositorios | Un campo que el cambio elimina o renombra y que sigue usando un repositorio que llama a esta API; avisa con el repositorio, el fichero y la línea, leídos de la carpeta contigua. El mismo nombre puede ser otro dato, así que comprueba cada sitio. Solo es un aviso, no bloquea. |
| Seguridad | SQL con valores pegados, TLS desactivado, `eval`/`new Function`, HTML sin escapar, shell con variables, inyección al chatbot y riesgos por ruta (id ajeno en la URL, rol desde el cuerpo, `/admin` sin rol, precio del cliente, webhook sin firma, carreras, login sin límite, subida sin comprobar). |
| Higiene | Claves, `.env` real, `.env` fuera de `.gitignore`, variables ausentes del `.env.example`, prefijo de rama, docs desincronizados, restos de operación (depuración, esquema fuera de migraciones, localhost fijo, borrado masivo, errores tragados). |
| Compilador / linter | Por fichero `tsc`, `eslint`, `phpstan`, `ruff` (o `mypy`): `[VERIFY_OK]`, `[VERIFY_FAILED]` con errores o `[VERIFY_SKIP] reason=…`. En TypeScript se compilan también los ficheros que usan algo que el cambio eliminó, y bloquean con el error que el cambio provoca. |

Mensajes literales del código (ejemplos):

```text
- ❌ `src/user.service.ts:4` `userDelete` no sigue el patrón: el verbo va al principio (`createUser`, `createOrder`) → `deleteUser`
- ❌ `src/user.controller.ts:1` acceso a datos en el controller; va en service/repository.
- 🔎 `calculateDiscount` (en `src/user.service.ts:11`) lo llaman también: `src/other.ts:10` — revisa que sigan funcionando con el cambio.
- 🧪 `src/user.service.ts` tiene tests (`src/user.service.test.ts`) y no se tocaron: actualízalos para cubrir el cambio.
- ❌ `src/a.ts:13` SQL con valores pegados al texto: usa parámetros (`?`, `$1`, `:name`). → `db.prepare(`SELECT * FROM notes WHERE id = ${id}`).get();`
- ❌ `src/a.ts:1` parece un secreto escrito en el código. Las claves van en variables de entorno, nunca en el código. → `const apiKey = "demo_only_fake_00000000";`
- ⚠️ [VERIFY_SKIP | file=src/app.py | reason=verifier_not_installed]
```

## Lista completa de ids

`novus-rag review-checks` enumera las 26 comprobaciones con su estado activo o desactivado en este proyecto, y tus reglas propias bajo "Reglas propias:".

| Id | Qué detecta |
|---|---|
| `secrets` | Formas de clave de proveedor o nombres tipo clave con literal largo. |
| `env-file` | Un `.env` real en el cambio. |
| `env-gitignore` | `.env` fuera de `.gitignore`. |
| `env-example` | Variables leídas ausentes del `.env.example`. |
| `branch-prefix` | Prefijo de rama que el proyecto no usa. |
| `docs-missing` | Rutas, variables o comandos ausentes en docs hermanos. |
| `commit-style` | Estilo del mensaje de commit (`commit-msg`, `review-msg`). |
| `sql-injection` | SQL con valores pegados. |
| `tls-off` | Verificación TLS desactivada. |
| `eval` | `eval` / `new Function`. |
| `raw-html` | HTML sin escapar en la página. |
| `shell-injection` | Comandos shell con variables. |
| `prompt-injection` | Texto del usuario en instrucciones de sistema. |
| `idor` | Id ajeno de la URL sin comprobar propiedad. |
| `mass-assignment` | Rol/permisos desde el cuerpo de la petición. |
| `admin-route` | Ruta `/admin` sin rol a la vista. |
| `client-price` | Precio o importe del cliente. |
| `webhook-signature` | Webhook de pago sin comprobar firma. |
| `race-condition` | Lectura y escritura de cupón, saldo o stock sin transacción. |
| `brute-force` | Login o contraseña sin límite de intentos. |
| `unsafe-upload` | Subida sin comprobar tipo ni renombrar (web shell en una foto). |
| `destructive-sql` | Borrado masivo en código de app (drop database, truncate). |
| `swallowed-errors` | Errores tragados por `catch` vacío o `pass`. |
| `debug-leftovers` | `debugger`, tests enfocados, `dd()` y similares. |
| `schema-outside-migrations` | Esquema fuera de migraciones. |
| `hardcoded-localhost` | Localhost fijo en código de app. |

No están en esa lista: el patrón de nombres medido, reglas mayoritarias (`any`, `console.*`, capas controller/service, validación de DTOs, campos duplicados), llamadores/tests, resultados `VERIFY_*`, avisos de sincronización de docs (`docs/COMMANDS.md`, `docs-es/COMMANDS.md`, `novus_help.py`, contrapartes EN/ES) y `[[review.rules]]` (se muestran aparte).

## Ajustarla

Todas las comprobaciones están activas por defecto. Capas que desactivan comprobaciones o añaden reglas: `~/.novus-rag/config.toml`, el workspace `~/.novus-rag/workspaces/<name>.toml` y el `.novus-rag.toml` del proyecto. Listas y reglas se suman entre capas: una comprobación desactivada en cualquiera queda apagada y las reglas de todas se aplican.

```toml
[review]
disable = ["idor", "hardcoded-localhost"]   # nombres de `novus-rag review-checks`
mode = "warn"                                # solo en el proyecto: avisa en vez de bloquear

[[review.rules]]
id = "no-moment"
pattern = "from ['\"]moment['\"]"
message = "usamos date-fns, no moment"
level = "block"                              # o "warn" (por defecto)
files = "src/*"                              # glob opcional
```

Pon `mode = "warn"` solo en el `.novus-rag.toml` del proyecto: los hooks avisan en vez de bloquear. `[[review.rules]]` acepta `id`, `pattern` (regex), `message`, `level` (`"block"` o `"warn"`, por defecto `"warn"`) y `files` opcional (glob). `"block"`/`"error"` marca con ❌; otros niveles avisan con ⚠️. Un patrón inválido avisa en vez de romper la revisión.

## Tus propias convenciones

Cuando dictas una convención que difiere del patrón medido en el código, escríbela en el `.novus-rag.toml` del proyecto:

```toml
[conventions]
rules = "lang=en; case=camelCase; verb.delete=remove"
```

`rules` es una lista de `clave=valor` separada por `;`. Claves: `lang`, `order`, `case` (nombres del código); `verb.<action>` (el verbo que usar para una acción concreta, como `verb.delete=remove`); `table_lang`, `table_case`, `table_plural`, `col_lang`, `col_case`, `fk` (tablas, columnas y claves foráneas); `route_case` y `file_case` (rutas y ficheros). Tus convenciones ganan al patrón medido en `review_change`, en el review de la CLI y en la guía "Cómo nombrar lo que crees".

## Hook de pre-commit

`novus-rag hooks install|status|uninstall|repo` gestiona los hooks globales de Git (en `core.hooksPath`, o `~/.novus-rag/git-hooks` si no hay); `repo` además los escribe aquí. Cada hook pregunta a `novus-rag indexed` si este proyecto y rama están indexados y no hace nada en caso contrario.

El hook `pre-commit` ejecuta `novus-rag review --staged` en cualquier rama de un proyecto indexado. Un ❌ o `VERIFY_FAILED` en una línea cambiada bloquea el commit (salida 1); los avisos no bloquean, y `VERIFY_SKIP` no es un pase. Con `[review] mode = "warn"` en el `.novus-rag.toml` del proyecto, solo avisa. Emergencia: `git commit --no-verify`. El hook `commit-msg` ejecuta `novus-rag review-msg` sobre el mensaje con el mismo comportamiento.

## CI

En un checkout limpio `novus-rag review --staged` no revisa nada y sale con `0`: compara solo con el índice de Git o `HEAD`, nunca con la rama base. Para revisar una rama, también en un HEAD separado como en CI, ejecuta `novus-rag review --base <ref>`: compara la rama actual con la base mediante su merge-base, incluyendo cambios confirmados y sin confirmar.

La acción oficial `JSNavas/novus-rag@v11.9.253` no necesita clave. Indexa el merge-base con `novus-rag sync --structure-only` (solo estructura, sin modelos) en un worktree temporal, ejecuta `review --base` y publica un único comentario en la pull request que actualiza en ejecuciones posteriores. En pull requests desde forks el token es de solo lectura, así que publicar el comentario falla con un aviso; la revisión sigue corriendo y su resultado está en el resumen del job y en las salidas. Entradas: `version`, `base`, `comment`, `fail-on-findings`, `github-token`; salidas: `exit-code`, `report-path`. Un workflow mínimo:

```yaml
name: Novus Rag Review
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: JSNavas/novus-rag@v11.9.253
```

Un clon superficial no puede calcular el merge-base: usa `fetch-depth: 0` en `actions/checkout`. `--base` sale con `2` cuando la referencia no existe o el clon es demasiado superficial. En ejecuciones manuales, instala `novus-rag` y deja disponible el índice del proyecto para las convenciones medidas; sin él, las comprobaciones locales siguen corriendo y la revisión avisa de que el proyecto no está indexado. `VERIFY_SKIP` no hace fallar el comando, así que en CI instala el compilador/linter y lee la salida.

Códigos de salida: `0` cuando nada bloquea (avisos, y hallazgos bloqueantes con `[review] mode = "warn"`), `1` cuando bloquea un ❌ o un `VERIFY_FAILED` en una línea cambiada, `2` cuando no es un repositorio de Git o la referencia de `--base` no se puede resolver (referencia ausente o clon superficial). Sin ficheros cambiados sale con `0`.

## Con un agente

`review_change(paths, project=None, root=None, probe=None)` ejecuta la misma revisión estática completa desde un cliente MCP tras editar, sin plan ni registro externo. Las rutas relativas se resuelven contra la `root` validada y no pueden escaparse (symlinks incluidos). `project` toma por defecto el nombre de la carpeta raíz.

Qué cuenta como cambiado difiere de la CLI: `review_change` juzga las líneas sin commitear respecto a `HEAD`; con el árbol limpio juzga las del fichero desde el merge-base con el upstream de la rama o, si no hay upstream, las del último commit que tocó el fichero. Con cambios locales en otras partes del árbol, un fichero que no tocaste no tiene nada que revisar. Un fichero sin seguimiento en Git se juzga entero.

Devuelve resultados del compilador/linter por fichero, hallazgos de patrón y reglas, y avisos de impacto; `[[review.rules]]` y los patrones medidos aparecen aun cuando el compilador pasa. Con `probe="id"` ejecuta esa sonda guardada de `verify_task`; sin `probe`, corre una sonda guardada `__voluntary__` si existe. El resultado añade `## Sonda de la tarea` con `✅ SONDA OK` o `❌ SONDA FALLIDA`; una sonda fallida cuenta como fallo. Los encabezados de la sonda dependen del idioma de salida configurado (`[output] language` o `NOVUS_OUTPUT_LANGUAGE`): en inglés se muestran como `## Task probe` con `✅ PROBE OK` o `❌ PROBE FAILED`. No guarda planes ni registros externos; los hallazgos vuelven a quien llama.

## Leer el resultado

`REVIEW_INCOMPLETE` significa que algo se saltó, se omitió o falló (índice no disponible, fichero ilegible, verificador que falla, `VERIFY_SKIP`); los motivos se enumeran y el resultado es parcial, no una aprobación.

`VERIFY_OK` es por fichero y nunca aprobación global. `VERIFY_SKIP` no es luz verde: el fichero no se comprobó, y la CLI dice `NOT VERIFIED` y remite a `reason=`. Motivos habituales: `unsupported_extension`, `verifier_not_installed`, `copy_without_dependencies`, `missing_eslint_config`, `staged_content_differs`.

El contador tras una revisión fallida es local e informativo (fallos consecutivos, TTL 24 horas), indexado por proyecto y sonda o por ficheros revisados. Un pase limpio lo reinicia. No tiene tope y nunca bloquea reintentos; decide el cliente.

## Límites

- Los llamadores se buscan solo dentro del proyecto revisado. Una ruta HTTP eliminada o renombrada se comprueba contra consumidores en otros repositorios indexados y se avisa indicando el repositorio, el fichero y la función; no bloquea. Solo se comprueban repositorios indexados, y solo rutas y llamadas que Novus Rag puede leer. Para rastrear consumidores antes de editar, usa `analyze_implementation_task` con `projects`.
- No sustituye al compilador, al linter ni a tus tests; los complementa.
- Un proyecto nuevo no tiene patrón que medir hasta estar indexado; los nombres ya indexados no se rejuzgan, y solo se comprueban los definidos en líneas cambiadas. No se juzgan los nombres de los ficheros de prueba ni el código escrito dentro de cadenas.
- Informa de patrones medidos y heurísticas, no de garantías de detección; no promete ninguna tasa de detección.
