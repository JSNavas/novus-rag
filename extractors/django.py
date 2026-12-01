"""Stack extractor for the django stack.

This module holds the framework-specific knowledge the indexer needs for
django: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'django'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo Django en 2-3 frases técnicas. Menciona el rol funcional del grupo (View, Model, Serializer, Signal, etc.).'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto Django y extrae SOLO los patrones observados. Responde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo del NOMBRE del identificador, no del valor del string]\nIDIOMA_METODOS: [inglés/español/mixto — con ejemplo del NOMBRE del método]\nVISTAS: [CBV / FBV / ViewSets DRF — con ejemplo]\nSERIALIZERS: [dónde viven — ruta patrón]\nMODELOS: [dónde viven — ruta patrón]\nMANEJO_ERRORES: [raise ValidationError / Response(status=400) / custom exception — con ejemplo]\nNAMING_CLASES: [PascalCase con sufijo — ejemplo: OrderViewSet]\nNAMING_ARCHIVOS: [snake_case — ejemplo: order_views.py]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = ['.py']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
