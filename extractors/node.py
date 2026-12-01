"""Stack extractor for the node stack.

This module holds the framework-specific knowledge the indexer needs for
node: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'node'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo Node.js en 2-3 frases técnicas. Menciona el rol funcional del grupo.'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto Node.js y extrae SOLO los patrones observados. Responde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo]\nIDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo]\nESTRUCTURA: [rutas, controllers, services — ruta patrón]\nMANEJO_ERRORES: [throw / next(err) / Result pattern — con ejemplo]\nNAMING_CLASES: [PascalCase con sufijo — ejemplo: OrderService]\nNAMING_ARCHIVOS: [kebab-case / camelCase — ejemplo: order.service.js]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = ['.js', '.ts']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
