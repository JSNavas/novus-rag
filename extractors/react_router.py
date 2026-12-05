"""Stack extractor for the react-router stack.

This module holds the framework-specific knowledge the indexer needs for
react-router: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'react-router'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo React Router 7 en 2-3 frases técnicas. Menciona el rol funcional del grupo (Route en app/routes/, loader, action, route.server.ts, Layout, Component, Hook custom, etc.).'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto React Router 7 (framework mode) y extrae SOLO los patrones observados. IMPORTANTE: React Router 7 reemplaza a Remix con el mismo modelo: file-based routing en `app/routes/`, `loader`/`action` server-side, `route.server.ts` para boundary server-only. Diferencia clave vs Remix: usa `@react-router/*` packages y `react-router.config.ts` en root.\nResponde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo del NOMBRE]\nIDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo de loader/action/componente]\nESTRUCTURA_RUTAS: [config en react-router.config.ts + archivos en app/routes/ — ejemplo]\nLOADERS: [SÍ/NO — patrón: `export async function loader({ request, params })`]\nACTIONS: [SÍ/NO — patrón: `export async function action({ request })`]\nROUTE_SERVER: [usa route.server.ts? — separa lógica server-only del componente client]\nFETCHING_CLIENT: [useFetcher / useSubmit / fetch directo — con ejemplo]\nDATA_VALIDATION: [zod / class-validator / yup — con ejemplo en action]\nAUTH: [requireUser en loader / cookie session / OAuth — con ejemplo]\nESTADO_CLIENTE: [Zustand / Redux / Context / useState — con ejemplo]\nESTILOS: [Tailwind / Flowbite / CSS Modules — con ejemplo]\nMANEJO_ERRORES: [ErrorBoundary export / errorElement en config / throw Response — con ejemplo]\nNAMING_COMPONENTES: [PascalCase para export default — ejemplo: OrderCard]\nNAMING_ARCHIVOS: [estructura observada en app/routes/ — con ejemplo]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = []


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
