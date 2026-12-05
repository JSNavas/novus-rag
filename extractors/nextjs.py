"""Stack extractor for the nextjs stack.

This module holds the framework-specific knowledge the indexer needs for
nextjs: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'nextjs'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo Next.js en 2-3 frases técnicas. Menciona el rol funcional del grupo (Page, API Route, Component, Hook, etc.).'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto Next.js y extrae SOLO los patrones observados. Responde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo]\nIDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo]\nESTRUCTURA_RUTAS: [App Router / Pages Router — con ejemplo de ruta]\nFETCHING: [fetch server-side / React Query / SWR / server actions — con ejemplo]\nESTADO: [Zustand / Redux / Context / useState — con ejemplo]\nMANEJO_ERRORES: [error.tsx / try-catch / Result pattern — con ejemplo]\nNAMING_COMPONENTES: [PascalCase — ejemplo: OrderCard]\nNAMING_ARCHIVOS: [kebab-case / page.tsx / layout.tsx — con ejemplo]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = ['.tsx', '.ts']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
