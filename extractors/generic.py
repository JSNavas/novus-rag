"""Stack extractor for the generic stack.

This module holds the framework-specific knowledge the indexer needs for
generic: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'generic'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo en 2-3 frases técnicas. Menciona el rol funcional del grupo.'
CONVENTIONS_PROMPT = "Analiza estos archivos y extrae SOLO los patrones observados.\nDevuelve UNA línea por campo, con el valor ya decidido. NO repitas las opciones ni la descripción del campo: eso es la pregunta, no la respuesta. Si un patrón no se observa en estos ficheros, escribe exactamente NO_DATA.\nCampos, con el formato de respuesta esperado:\nIDIOMA_VARIABLES: inglés — `userId`, `totalAmount`\nIDIOMA_FUNCIONES: inglés — `getUserById`\nESTRUCTURA: src/<feature>/<feature>.service.ts\nMANEJO_ERRORES: excepciones nativas — `raise ValueError(...)`\nNAMING_CLASES: PascalCase — `UserService` (NO_DATA si no hay clases)\nNAMING_ARCHIVOS: snake_case.py — `index_project.py`\nLos valores de arriba son EJEMPLOS DE FORMATO de otro proyecto: sustitúyelos por los de estos ficheros. PROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes: solo lo que puedas confirmar del código."
CONVENTIONS_FILES = ['.ts', '.js', '.py', '.php']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
