"""Stack extractor for the laravel stack.

This module holds the framework-specific knowledge the indexer needs for
laravel: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'laravel'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo Laravel/PHP en 2-3 frases técnicas. Menciona el rol funcional del grupo (Controller, Service, Repository, Model, Job, Event, etc.).'
CONVENTIONS_PROMPT = "Analiza estos archivos de un proyecto Laravel/PHP y extrae SOLO los patrones observados. Responde en este formato exacto:\nIDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo del NOMBRE del identificador, no del valor del string]\nIDIOMA_METODOS: [inglés/español/mixto — con ejemplo del NOMBRE del método]\nMODELOS: [dónde viven — ruta patrón, ej: app/Models]\nREPOSITORIOS: [dónde viven o si usan Repository pattern — ruta patrón]\nSERVICIOS: [dónde viven — ruta patrón, ej: app/Services]\nREQUESTS: [dónde viven los FormRequest — ruta patrón]\nMANEJO_ERRORES: [throw Exception / abort() / Result pattern — con ejemplo]\nNAMING_CLASES: [PascalCase con sufijo — ejemplo: OrderService]\nNAMING_ARCHIVOS: [PascalCase.php — ejemplo: OrderService.php]\nINYECCION: [constructor injection / service container / facades]\nARQUITECTURA_CAPAS: [observa la separación de responsabilidades en el código REAL. ¿Dónde se arman las queries — Eloquent (::where, DB::table) en Laravel, o Doctrine (EntityRepository, QueryBuilder, DQL) en Symfony: en el Service, en el Repository, o directo en el Controller? ¿El Service orquesta/delega/mapea o también consulta DB? Responde con el patrón observado + ejemplo, ej: 'Repository encapsula queries (OrderRepository.php), Service orquesta (OrderService.php)' o 'Service consulta DB directo, sin repository (X.php)'. Es la regla más importante: dónde vive la lógica de datos.]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes. Solo lo que puedas confirmar del código."
CONVENTIONS_FILES = ['.php']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
