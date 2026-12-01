# Good first issues

Tareas curadas y autocontenidas para nuevos contribuidores. Cada una nombra los ficheros exactos que hay que tocar y los criterios de aceptación, para que puedas abrir una PR sin tener que reconstruir la arquitectura del código.

Antes de empezar, lee ../CONTRIBUTING.md y STACKS.md. Ejecuta la suite con `python -m pytest test` (no hace falta red ni claves).

**Nota de arquitectura (2026):** los prompts/fichas de stack son modulares en `extractors/<stack>.py` y se registran en `extractors/__init__.py`. Los diccionarios `STACK_*` de `index_project.py` son alias legacy derivados de ese registro: no los edites. **Donde una issue diga "añade entradas a `STACK_GRAPH_PROMPTS` / `STACK_CONVENTIONS_PROMPTS` / `STACK_CONVENTIONS_FILES`", impleméntalo creando o ampliando `extractors/<stack>.py` y registrándolo.** La detección (`detect_stack`/`detectar_stack`) y la plantilla del pack siguen en `index_project.py`/`novus_pack.py`.

Reglas generales (aplican a todas las issues de esta página):

- Reglas generales, nunca reglas de un proyecto. Nada del código de un usuario concreto puede vivir en el repo; el vocabulario del proyecto se aprende de cada índice en tiempo de consulta.
- Sin regresiones. `python -m pytest test` debe seguir en verde; añade un test que falle sin tu cambio cuando toque detección o extracción.
- Inglés para código, comentarios y mensajes de commit. Mensajes de commit: una línea, sin co-autores.
- Sube `_version.py` solo si tu cambio afecta a lo que sale en una respuesta.

---

> **Nota:** la Issue 5 (soporte de Python 3.13) ya está implementada; se conserva como referencia histórica.

## Issue 1 - Añadir FastAPI como stack de primera clase

Etiquetas: good first issue, stack-support, python

Contexto. `detect_stack()` en `index_project.py` y `detectar_stack()` en `novus_pack.py` meten cualquier proyecto Python con `fastapi` en el stack genérico `"python"`, así que los proyectos FastAPI reciben el prompt genérico de convenciones Python en vez de uno que entiende path operations, modelos Pydantic e inyección de dependencias. FastAPI solo aparece como "Indexed, not yet validated" en `docs/STACKS.md` y `docs-es/STACKS.md`.

Ficheros a tocar (3):

1. `novus_pack.py` - añade una rama `fastapi` a `detectar_stack()` (detecta `fastapi` en `requirements.txt` / `pyproject.toml`) y una rama de plantilla en `_plantilla()` (incluye `app/**/*`, `routers/**/*`, `schemas/**/*`, `models/**/*`).
2. `index_project.py` - añade una rama `fastapi` a `detect_stack()`; añade entradas a `STACK_GRAPH_PROMPTS`, `STACK_CONVENTIONS_PROMPTS` y `STACK_CONVENTIONS_FILES` (`.py`).
3. `docs/STACKS.md` y `docs-es/STACKS.md` - mueve FastAPI de "Indexed" a su propia fila describiendo lo que sabe el nuevo extractor (path operations, Pydantic, `Depends`).

Criterios de aceptación:

- Un repo con `fastapi` en `requirements.txt` se detecta como `fastapi` por `detect_stack()` y por `detectar_stack()`.
- Un test nuevo en `test/test_novus_pack.py` comprueba la detección (igual que `test_nestjs`).
- `python -m pytest test` pasa.

---

## Issue 2 - Exponer las escrituras del ORM de Django en el pilar db_impact

Etiquetas: good first issue, extraction, python

Contexto. El extractor de `db_impact` (tabla + columnas escritas) reconoce escrituras de TypeORM, Sequelize, Knex, Eloquent y Mongoose, pero no las del ORM de Django (`Model.objects.create(...)`, `.update(...)`, `.save()`, `bulk_create`). Por eso los proyectos Django dicen "no writes" para métodos que sí escriben. Mira `test/test_orm_writes.py` para los patrones de test existentes.

Ficheros a tocar (3):

1. `index_project.py` - amplía la lógica de detección de escrituras (el helper `_columnas_escritas` y el resolver de tablas) para reconocer llamadas del ORM de Django y resolver la tabla desde el nombre de la clase del modelo.
2. `test/test_orm_writes.py` - añade casos para `objects.create(...)`, `.update(...)`, `.save()` y `bulk_create(...)`, siguiendo los casos TypeORM/Eloquent existentes.
3. `docs/STACKS.md` y `docs-es/STACKS.md` - anota en la fila de Django que las escrituras del ORM (tabla + columnas) ahora se exponen.

Criterios de aceptación:

- `_columnas_escritas("User.objects.create(username=u, email=e)")` devuelve `["username", "email"]`.
- `python -m pytest test/test_orm_writes.py` pasa.
- Sin regresiones en `test/test_orm_writes.py`.

---

## Issue 3 - Distinguir Next.js App Router de Pages Router

Etiquetas: good first issue, stack-support, typescript

Contexto. `detect_stack()` devuelve `"nextjs"` para cualquier proyecto Next.js, y el prompt de convenciones solo menciona "Page, API Route, Component, Hook". Un proyecto con App Router (directorio `app/`, handlers `route.ts`, server components) se indexa con el mismo prompt genérico, así que sus convenciones se pierden route handlers, `loading.tsx`/`error.tsx` y la frontera server/client.

Ficheros a tocar (3):

1. `novus_pack.py` - afina `detectar_stack()` para devolver `"nextjs-app"` cuando exista `app/` con `layout.tsx`/`page.tsx`; si no, mantiene `"nextjs"` (Pages Router). Añade una rama de plantilla `app/` en `_plantilla()`.
2. `index_project.py` - añade una rama `"nextjs-app"` a `detect_stack()`; añade una entrada dedicada en `STACK_CONVENTIONS_PROMPTS` que cubra route handlers, server components, ficheros `loading`/`error`/`not-found` y la frontera `use client`; añádela a `STACK_CONVENTIONS_FILES` (`.tsx`, `.ts`).
3. `docs/STACKS.md` y `docs-es/STACKS.md` - divide la fila de Next.js en "Pages Router" y "App Router".

Criterios de aceptación:

- Un proyecto con `app/layout.tsx` se detecta como `nextjs-app`; uno que solo tiene `pages/` sigue como `nextjs`.
- Un test nuevo en `test/test_novus_pack.py` comprueba ambos casos.
- `python -m pytest test` pasa.

---

## Issue 4 - Añadir soporte de Go (Gin)

Etiquetas: good first issue, stack-support, go

Contexto. Go no está en `LANG_MAP` (`.go` nunca se parsea con AST) y no hay detección de módulos Go ni de Gin. Por eso los proyectos Go se indexan como texto plano. Esta es una tarea más grande; el objetivo de la issue es el soporte mínimo viable: detección + plantilla de pack + un prompt de convenciones. La extracción a nivel AST (structs, interfaces, rutas Gin) queda como seguimiento.

Ficheros a tocar (3):

1. `index_project.py` - añade `'.go': 'go'` a `LANG_MAP`; añade una entrada `"go"` a `STACK_GRAPH_PROMPTS` y `STACK_CONVENTIONS_PROMPTS` (layout de paquetes, `gin.Default()`, `r.GET/POST`, firma de handler `func(c *gin.Context)`); añade `"go": ['.go']` a `STACK_CONVENTIONS_FILES`.
2. `novus_pack.py` - detecta Go por `go.mod` en `detectar_stack()` (devuelve `"go"`) y añade una rama de plantilla en `_plantilla()` (incluye `*.go`, `go.mod`, `go.sum`).
3. `docs/STACKS.md` y `docs-es/STACKS.md` - añade Go/Gin a "Indexed, not yet validated".

Criterios de aceptación:

- Un directorio con `go.mod` que contenga `github.com/gin-gonic/gin` se detecta como `go` por `detectar_stack()`.
- `LANG_MAP` contiene `.go`.
- Un test nuevo en `test/test_novus_pack.py` comprueba la detección.
- `python -m pytest test` pasa.

---

## Issue 5 - Soportar Python 3.13

Etiquetas: good first issue, compatibility, python

Contexto. El proyecto fija `requires-python = ">=3.11,<3.13"` en `pyproject.toml` e `install.sh` solo busca `python3.11`/`python3.12`, porque los parsers AST fijados (`tree-sitter 0.21.3`) publican wheels hasta 3.12. Soportar 3.13 implica verificar (y quizá subir) los wheels de los parsers y ampliar el rango aceptado.

Ficheros a tocar (3):

1. `pyproject.toml` - amplía `requires-python` a `>=3.11,<3.14` (o `>=3.11` si se confirman los wheels de 3.13) y actualiza los pins de `tree-sitter` / `tree-sitter-languages` si hace falta.
2. `install.sh` - añade `python3.13` a la lista de candidatos y actualiza el mensaje de error.
3. `.github/workflows/tests.yml` - añade `"3.13"` a la matriz de Python.

Criterios de aceptación:

- `pip install -e .` funciona en Python 3.13 (o la issue documenta por qué hace falta subir el parser).
- La CI corre la suite en 3.13.
- `python -m pytest test` pasa en 3.13.

---

## Issue 6 - Añadir prompts de convenciones para Vue, Svelte y Nuxt

Etiquetas: good first issue, conventions, frontend

Contexto. `STACK_CONVENTIONS_PROMPTS` y `STACK_GRAPH_PROMPTS` tienen entradas para React, Remix y React Router, pero Vue, Svelte y Nuxt caen al prompt genérico, así que sus chunks de convenciones tienen poca señal. `STACK_CONVENTIONS_FILES` tampoco tiene entradas para ellos.

Ficheros a tocar (3):

1. `index_project.py` - añade entradas `"vue"`, `"svelte"`, `"sveltekit"` y `"nuxt"` a `STACK_GRAPH_PROMPTS`, `STACK_CONVENTIONS_PROMPTS` (convenciones de componente/composable/store, SFC `script setup`, runes, `+page.svelte`, composables en `server/`) y `STACK_CONVENTIONS_FILES`.
2. `docs/STACKS.md` y `docs-es/STACKS.md` - describe lo que capturan ahora las convenciones de cada stack frontend.
3. `README.md` - mantén sincronizada la lista de stacks "Validated / Indexed".

Criterios de aceptación:

- Ningún stack frontend cae al prompt genérico.
- `python -m pytest test` pasa.

---

## Issue 7 - Añadir Rust a los stacks soportados

Etiquetas: good first issue, stack-support, rust

Contexto. Rust (`.rs`) ya está en `LANG_MAP` y se parsea con AST, y `detect_stack()` devuelve `"generic"` para un proyecto Rust (no hay rama de `Cargo.toml`). No hay prompt de convenciones Rust ni detección en `novus_pack.py` (`detectar_stack()` solo mira `package.json` / `composer.json` / `requirements.txt`).

Ficheros a tocar (3):

1. `index_project.py` - añade una rama de `Cargo.toml` a `detect_stack()` que devuelva `"rust"`; añade entradas `"rust"` a `STACK_GRAPH_PROMPTS` y `STACK_CONVENTIONS_PROMPTS` (layout crate/módulo, traits, bloques `impl`, manejo de errores con `Result`/`?`).
2. `novus_pack.py` - detecta Rust por `Cargo.toml` en `detectar_stack()` y añade una rama de plantilla en `_plantilla()` (incluye `src/**/*`, `Cargo.toml`; `Cargo.lock` se ignora por defecto).
3. `docs/STACKS.md` y `docs-es/STACKS.md` - añade Rust a "Indexed, not yet validated".

Criterios de aceptación:

- Un directorio con `Cargo.toml` se detecta como `rust` por ambos detectores.
- Un test nuevo en `test/test_novus_pack.py` comprueba la detección.
- `python -m pytest test` pasa.

---

## Issue 8 - Añadir prompts de convenciones para Express y Fastify

Etiquetas: good first issue, conventions, node

Contexto. Express y Fastify se detectan como stacks (`"express"`, `"fastify"`) por ambos detectores, pero ninguno tiene entrada en `STACK_CONVENTIONS_PROMPTS` ni `STACK_GRAPH_PROMPTS`, así que caen a los prompts genéricos/Node y se pierden convenciones de middleware, registro de rutas y validación (`zod`/`joi`).

Ficheros a tocar (3):

1. `index_project.py` - añade entradas `"express"` y `"fastify"` a `STACK_GRAPH_PROMPTS` y `STACK_CONVENTIONS_PROMPTS` (cadena de middleware, montaje de router, librería de validación, error handler).
2. `docs/STACKS.md` y `docs-es/STACKS.md` - describe las nuevas convenciones capturadas para cada uno.
3. `README.md` - mantén sincronizada la redacción de los stacks soportados.

Criterios de aceptación:

- Ni Express ni Fastify caen al prompt genérico.
- `python -m pytest test` pasa.

---

## Cómo enviar

1. Haz fork y crea una rama: `git checkout -b feat/<nombre-corto>`.
2. Haz el cambio más pequeño que cumpla los criterios de aceptación.
3. Ejecuta `python -m pytest test` en local.
4. Abre una PR con la plantilla de pull request en `.github/pull_request_template.md`.

Si una issue resulta más grande de lo esperado, deja un comentario describiendo lo que encontraste y la dividiremos.
