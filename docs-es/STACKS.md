[← Volver al README](../README.es.md)

# 🧩 Stacks soportados

Tres niveles de soporte, de más a menos fuerte. Todos se indexan igual (AST, grafo, convenciones,
reglas de negocio); lo que cambia es cuánto conocimiento propio del framework tiene el RAG y si se ha
probado con tareas reales.

## ✅ Validados con tareas reales

Medidos con tickets reales de proyectos reales: el RAG encontró dónde cambiar el código y qué más se
rompía, sin regresiones en la batería de evaluación.

| Stack | Lenguaje | Conocimiento del framework |
|---|---|---|
| **NestJS** | TypeScript | Módulos, controllers con prefijo de ruta, inyección por constructor, DTOs + class-validator, guards, escrituras TypeORM/Mongoose, eventos, mensajería entre microservicios |
| **Laravel** (+ DDD) | PHP | Rutas (`Route::`, grupos, prefijos, `resource`/`apiResource` desplegados en cada endpoint, controllers invocables), lecturas/escrituras Eloquent, eventos y `EventServiceProvider`, observers, policies y `AuthServiceProvider`, middleware, scheduler (`Console/Kernel.php`), global scopes de tenant, migraciones |
| **Symfony** | PHP | Controllers y rutas, escrituras Doctrine, validadores y constraints, servicios |
| **Remix** | TypeScript | Rutas por fichero, loaders y actions |
| **Vue** | TypeScript / JavaScript | Componentes de un fichero (`<script>`), llamadas a backends |
| **KrakenD** | JSON | API gateway: endpoint → servicio que lo atiende, para seguir una llamada del front hasta el microservicio |

## 🟢 Indexados, aún sin validar con tareas reales

Se detectan y se indexan con el extractor de su lenguaje, o con uno dedicado cuando el stack lo tiene
(Go/Gin y Django lo tienen). Funcionan; solo falta medirlos con una batería de tickets reales.

| Stack | Se detecta por |
|---|---|
| Next.js Pages Router (`nextjs`) | `next` en `package.json` o `next.config.js`, `.mjs` o `.ts`, sin punto de entrada de App Router |
| Next.js App Router (`nextjs-app`) | Los mismos indicadores de Next.js más un archivo `layout` o `page` en `app/` o `src/app/` (`.tsx`, `.ts`, `.jsx`, `.js`). Se conservan ambos árboles de rutas en proyectos mixtos. El índice estructural lee las exportaciones con nombre GET, POST, PUT, PATCH y DELETE de `route.ts` y `route.js`, omite los grupos de rutas y conserva segmentos dinámicos como `[id]`. |
| Go (Gin) | `go.mod` que contiene `github.com/gin-gonic/gin`. Extractor dedicado ([PR #9](https://github.com/JSNavas/novus-rag/pull/9)) y plantilla de pack para `*.go`, `go.mod`, `go.sum`, `cmd/`, `internal/`, `pkg/`, `api/` |
| React Router 7 | `@react-router/{dev,node,serve}` |
| React (Vite/CRA) | `react` / `react-dom` |
| Angular | `@angular/core` |
| Nuxt | `nuxt`. Las convenciones dedicadas se siguen en la [issue #5](https://github.com/JSNavas/novus-rag/issues/5) |
| SvelteKit / Svelte | `@sveltejs/kit` / `svelte`. Las convenciones dedicadas se siguen en la [issue #5](https://github.com/JSNavas/novus-rag/issues/5) |
| Express / Fastify | `express` / `fastify` en `package.json` (`index_project.py` actualmente colapsa ambos en `node`). Las rutas incluyen el prefijo de `use`, `Router` y `register(…, { prefix })`; los plugins cargados por carpeta (`@fastify/autoload`) no se siguen. Un handler escrito dentro de la ruta muestra la función del proyecto a la que llama. Las convenciones dedicadas se siguen en la [issue #7](https://github.com/JSNavas/novus-rag/issues/7) |
| Node.js genérico | cualquier `package.json` |
| Monorepos (pnpm, Turborepo, Nx, Lerna) | `pnpm-workspace.yaml`, `turbo.json`, `nx.json`, `lerna.json`, o `apps/` + `packages/` |
| Django | ficheros `.py` con `from django.db import models` / `models.Model`. Extractor dedicado; las escrituras ORM (`create`, `get_or_create`, `update_or_create`, `bulk_create`, `update`, `save`) se exponen en chunks `DB_IMPACT` ([PR #8](https://github.com/JSNavas/novus-rag/pull/8)): la operación y las columnas escritas, leídas de los kwargs de la llamada, `defaults={...}` y `save(update_fields=[...])`. Alcance real: la tabla solo aparece cuando se conoce la tabla de la entidad del fichero; un `bulk_create(objs)` posicional o `Model(x)` y una asignación seguida de `save()` no tienen nombres de columna que leer, así que no se inventan columnas |
| Python (FastAPI, scripts) | ficheros `.py`. Las rutas de FastAPI y Flask incluyen el prefijo de `include_router`, `APIRouter` y los blueprints; los prefijos de `urls.py` de Django no se unen. El soporte de primera clase de FastAPI se sigue en la [issue #1](https://github.com/JSNavas/novus-rag/issues/1) |
| Rust | ficheros `.rs` (parseados con AST); la detección y convenciones dedicadas se siguen en la [issue #6](https://github.com/JSNavas/novus-rag/issues/6) |

## 🔤 Lenguajes con parser AST

TypeScript (`.ts`, `.tsx`, `.mts`, `.cts`), JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`), Python, PHP,
Go, Rust y el `<script>` de los ficheros Vue. Los docs Markdown se indexan por secciones. Lo demás que
entra al pack se trocea por líneas, conservando su número de línea real.

Para Express, Fastify y Node.js genérico, el pack incluye también los ficheros fuente
JavaScript/TypeScript de la raíz del repositorio (las extensiones citadas arriba), de modo que un
punto de entrada en la raíz como `server.js` o `index.ts` llega al índice. Las reglas de exclusión,
`.gitignore` y los symlinks siguen aplicando.

## Añadir un stack

Un stack nuevo necesita tres cosas: su detección en `detect_stack()` (`index_project.py` y
`novus_pack.py`) y su plantilla de pack en `_template()` (`novus_pack.py`), un módulo extractor
registrado en `extractors/<stack>.py` (`extractors/__init__.py`) y una batería de tareas reales para
validarlo. Mira [CONTRIBUTING.md](../CONTRIBUTING.md).
