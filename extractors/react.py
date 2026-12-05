"""Stack extractor for the react stack.

This module holds the framework-specific knowledge the indexer needs for
react: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'react'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo React en 2-3 frases técnicas. Menciona el rol funcional del grupo (Component, Hook custom, Context, Provider, Service/API client, etc.).'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto React y extrae SOLO los patrones observados. Responde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo]\nIDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo de hook/componente]\nTIPO_COMPONENTE: [function components / class components / mixed — con ejemplo]\nESTADO: [useState / Redux / Zustand / Jotai / Context — con ejemplo]\nFETCHING: [React Query / SWR / axios / fetch directo / RTK Query — con ejemplo]\nRUTAS: [React Router / TanStack Router / sin router — con ejemplo de ruta]\nFORMS: [react-hook-form / Formik / controlado nativo — con ejemplo]\nESTILOS: [Tailwind / CSS Modules / styled-components / Emotion — con ejemplo]\nMANEJO_ERRORES: [ErrorBoundary / try-catch en hooks / toast — con ejemplo]\nNAMING_COMPONENTES: [PascalCase — ejemplo: PlayerCard]\nNAMING_HOOKS: [usePrefix camelCase — ejemplo: usePlayerOverride]\nNAMING_ARCHIVOS: [PascalCase.tsx / kebab-case.tsx / camelCase.tsx — con ejemplo]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = ['.tsx', '.jsx', '.ts', '.js']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
