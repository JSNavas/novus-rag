"""Stack extractor for the nestjs stack.

This module holds the framework-specific knowledge the indexer needs for
nestjs: the graph summary prompt, the conventions prompt and the file
extensions that represent the stack. Adding a new stack means copying this
file, filling the three fields and registering it in ``extractors/__init__.py``.
"""
from .base import StackExtractor

NAME = 'nestjs'
GRAPH_PROMPT = 'Resume la responsabilidad de este módulo NestJS en 2-3 frases técnicas. Menciona el rol funcional del grupo.'
CONVENTIONS_PROMPT = "Eres un auditor de estándares de código NestJS. Analiza estos archivos y extrae el ESTÁNDAR REAL del proyecto observado en el código. Para cada regla, di si el proyecto la CUMPLE (con ejemplo) o la VIOLA (con el archivo donde la rompe — eso es deuda que el agente NO debe imitar). IMPORTANTE: IDIOMA_VARIABLES/METODOS se refieren al NOMBRE del identificador, NO al valor del string. Ej: `description: 'Monto en pesos'` → 'description' es INGLÉS. `const monto` → ESPAÑOL.\nResponde en este formato exacto (una línea por campo):\nIDIOMA_VARIABLES: [inglés/español/mixto — ejemplo del NOMBRE]\nIDIOMA_METODOS: [inglés/español/mixto — ejemplo del NOMBRE]\nARQUITECTURA_CAPAS: [Separación Controller→Service→Repository. ¿Dónde se arman las queries (createQueryBuilder/.find/SQL)? Regla esperada: lógica de negocio en Service, queries SOLO en Repository. Di si se respeta + ejemplo, o señala el archivo que la viola (ej: 'Service arma queries directo — VIOLA, debería ir en Repository').]\nTIPADO: [¿usa `any` o `unknown`? Regla esperada: CERO any, tipado fuerte. Reporta si está limpio o lista archivos con `any` (deuda). Ej: 'tipado fuerte, sin any' o 'usa any en X.service.ts:42 — VIOLA'.]\nVALIDACION: [¿la entrada se valida con DTOs + class-validator (@IsString, @IsNumber)? ¿O se lee el body crudo? Ej: 'DTOs con class-validator (create-x.dto.ts)' o 'lee body crudo sin DTO — VIOLA'.]\nENUMS: [¿usa enums nativos o strings mágicos en la lógica? Ej: 'enums nativos (x.enum.ts)' o 'strings mágicos en switch — VIOLA'.]\nDTOS: [dónde viven los DTOs + ¿tienen @ApiProperty/@ApiPropertyOptional? — ruta + ejemplo]\nSWAGGER: [¿usa @nestjs/swagger? SÍ/NO. ¿Endpoints decorados con @ApiOperation/@ApiResponse? ¿DTOs con @ApiProperty? Si usa Swagger, mantenerlo actualizado es obligatorio.]\nMANEJO_ERRORES: [Regla esperada: SIN try/catch manual; lanzar excepciones nativas (NotFoundException, BadRequestException) y confiar en el filtro global (all-exceptions.filter.ts). ¿Se respeta? Ej: 'throw NotFoundException, filtro global normaliza' o 'try/catch manual en service — VIOLA'.]\nINTERFACES: [dónde viven — ruta patrón, ej: *.interface.ts]\nSHARED: [¿lo compartido entre módulos (enums, interfaces, constantes, helpers) vive en shared/ o common/? ¿Constantes en *.constants.ts, interfaces en *.interface.ts? ¿O se duplican por módulo? — ruta + observación]\nNAMING_CLASES: [PascalCase con sufijo — ejemplo: OrdersManageService]\nNAMING_ARCHIVOS: [kebab-case con sufijo — ejemplo: orders-manage.service.ts]\nINYECCION: [private readonly en constructor / @Inject — con ejemplo]\nPROPOSITO: [qué ES este proyecto y para quién — 1-2 frases del dominio real deducidas del código y las rutas (ej: 'app de notas personal por usuario: libretas, etiquetas y tareas'); nada genérico del tipo 'gestión de información']\nLOGGING: [libreria y forma real de loguear (Logger de Nest, pino, winston, structlog, logging, console) — con ejemplo y archivo; 'sin logging' si no hay]\nTESTS: [framework (jest, vitest, pytest, phpunit), dónde viven (*.spec.ts junto al fichero, tests/, __tests__/) y cómo se mockean dependencias — con ejemplo y archivo; 'sin tests' si no hay]\nNo inventes: solo lo confirmable del código. Marca VIOLA solo si ves la violación real."
CONVENTIONS_FILES = ['.service.ts', '.repository.ts', '.controller.ts', '.dto.ts', '.entity.ts']


EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
