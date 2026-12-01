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
| **Laravel** (+ DDD) | PHP | Rutas (`Route::`, grupos, prefijos, resources, controllers invocables), lecturas/escrituras Eloquent, eventos y `EventServiceProvider`, observers, policies y `AuthServiceProvider`, middleware, scheduler (`Console/Kernel.php`), global scopes de tenant, migraciones |
| **Symfony** | PHP | Controllers y rutas, escrituras Doctrine, validadores y constraints, servicios |
| **Remix** | TypeScript | Rutas por fichero, loaders y actions |
| **Vue** | TypeScript / JavaScript | Componentes de un fichero (`<script>`), llamadas a backends |
| **KrakenD** | JSON | API gateway: endpoint → servicio que lo atiende, para seguir una llamada del front hasta el microservicio |

## 🟢 Indexados, aún sin validar con tareas reales

Se detectan y se indexan con los extractores genéricos de su lenguaje. Funcionan; solo falta medirlos
con una batería de tickets reales.

| Stack | Se detecta por |
|---|---|
| Next.js | `next` en `package.json` |
| React Router 7 | `@react-router/{dev,node,serve}` |
| React (Vite/CRA) | `react` / `react-dom` |
| Angular | `@angular/core` |
| Nuxt | `nuxt` |
| SvelteKit / Svelte | `@sveltejs/kit` / `svelte` |
| Express / Fastify | `express` / `fastify` |
| Node.js genérico | cualquier `package.json` |
| Monorepos (pnpm, Turborepo, Nx, Lerna) | `pnpm-workspace.yaml`, `turbo.json`, `nx.json`, `lerna.json`, o `apps/` + `packages/` |
| Python (Django, FastAPI, scripts) | ficheros `.py` |
| Rust | ficheros `.rs` |

## 🔤 Lenguajes con parser AST

TypeScript (`.ts`, `.tsx`, `.mts`, `.cts`), JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`), Python, PHP,
Rust y el `<script>` de los ficheros Vue. Los docs Markdown se indexan por secciones. Lo demás que
entra al pack se trocea por líneas, conservando su número de línea real.

## Añadir un stack

Un stack nuevo necesita tres cosas: su detección en `novus_pack.py` (qué ficheros entran al pack),
los extractores de su lenguaje en `extractors/<stack>.py` y una batería de tareas reales para validarlo.
Mira [CONTRIBUTING.md](../CONTRIBUTING.md).
