"""Stack extractor for the remix stack.

This module holds the framework-specific knowledge the indexer needs for
remix: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'remix'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo Remix en 2-3 frases técnicas. Menciona el rol funcional del grupo (Route, loader, action, layout, Component, Hook, *.server.ts boundary, etc.).'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto Remix y extrae SOLO los patrones observados. IMPORTANTE: Remix usa file-based routing en `app/routes/` con segmentos por `.` (ej: `app/routes/dashboard.users.$id.tsx` = /dashboard/users/:id). Cada route exporta componente default + `loader` (server, GET) + `action` (server, mutaciones). Responde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo del NOMBRE]\nIDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo de loader/action/componente]\nESTRUCTURA_RUTAS: [archivos en app/routes/ con notación '.' — ejemplo: app/routes/dashboard.users.tsx]\nLOADERS: [SÍ/NO — patrón observado: `export async function loader({ request, params })`]\nACTIONS: [SÍ/NO — patrón: `export async function action({ request })`]\nBOUNDARY_SERVER: [usa .server.ts para código server-only? — ejemplo: app/lib/db.server.ts]\nFETCHING_CLIENT: [useFetcher / useSubmit / fetch directo — con ejemplo]\nDATA_VALIDATION: [zod / class-validator / yup — con ejemplo en action]\nAUTH: [requireUser en loader / cookie session / Auth0 — con ejemplo]\nESTILOS: [Tailwind / CSS Modules / vanilla CSS — con ejemplo]\nMANEJO_ERRORES: [ErrorBoundary export / CatchBoundary / throw Response — con ejemplo]\nNAMING_COMPONENTES: [PascalCase para export default — ejemplo: OrderCard]\nNAMING_ARCHIVOS: [kebab-case con notación '.' — ejemplo: dashboard.users.$id.tsx]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = []


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
