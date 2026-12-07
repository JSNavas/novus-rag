"""Exact identities and typed architectural evidence from indexed records.

No access to project source files: all evidence is read from the active index.
"""
import math
import re


def usable_vector(vector, dimension: int) -> bool:
    """Apply the same vector eligibility to retrieval and coverage."""
    if vector is None or len(vector) != dimension:
        return False
    return all(math.isfinite(value) for value in vector) and any(vector)


def project_branch_filter(project: str, branch: str) -> str:
    project = project.replace("'", "''")
    branch = branch.replace("'", "''")
    return f"project = '{project}' AND branch = '{branch}'"


def vector_filter(table, where: str, model: str, layer: str = "all") -> str:
    clauses = [f"({where})"]
    if hasattr(table, "schema") and "embedding_model" in table.schema.names:
        escaped = model.replace("'", "''")
        clauses.append(f"embedding_model IN ('', '{escaped}')")
    if layer == "code":
        clauses.append("type NOT IN ('summary', 'architecture', 'conventions')")
    elif layer == "intent":
        clauses.append("type = 'summary' AND starts_with(text, 'INTENT: ')")
    return " AND ".join(clauses)


def split_parameters(text):
    """Split TypeScript constructor parameters without splitting generic types."""
    depth, start, result = 0, 0, []
    for i, char in enumerate(text):
        if char in '<([{':
            depth += 1
        elif char in '>)]}':
            depth = max(0, depth - 1)
        elif char == ',' and depth == 0:
            result.append(text[start:i].strip())
            start = i + 1
    return result + ([text[start:].strip()] if text[start:].strip() else [])


def constructor_evidence(rows):
    result = []
    for row in rows:
        match = re.match(r'CONTRACT: Method constructor\((.*)\) in (\w+) \[', row['text'], re.S)
        if match:
            for parameter in split_parameters(match.group(1)):
                name, sep, typ = parameter.partition(':')
                if sep:
                    result.append((match.group(2), name.strip(), typ.strip(), row['path']))
    return list(dict.fromkeys(result))


def architecture_scope(query, rows):
    """Choose explicit class, topic files, or runtime entrypoints, never homonymous scripts."""
    classes = re.findall(r'\b[A-Z]\w*(?:Service|Controller|Repository)\b', query)
    if classes:
        return {r['path'] for r in rows if r['type'] == 'contract' and
                any(re.search(r'\bin ' + re.escape(c) + r'\b', r['text']) for c in classes)}
    if re.search(r'\bentry\s*points?\b', query, re.I):
        return {r['path'] for r in rows if
                re.search(r'(?:^|/)src/(?:main|app\.module)\.ts$|(?:^|/)app/main\.py$', r['path'])}
    tokens = set(re.findall(r'\b[a-z]{4,}\b', query.lower())) - {
        'architecture', 'pipeline', 'modules', 'main', 'flow', 'project'}
    paths = {r['path'] for r in rows if any(t in r['path'].lower().split('/')[-1] for t in tokens)}
    # Orchestration bodies connect topical helpers to their callers. Keep only
    # bodies explicitly invoking a symbol declared in a topical file.
    symbols = {m.group(1) for r in rows if r['path'] in paths and r['type'] == 'contract'
               for m in re.finditer(r'CONTRACT: (?:Method|Function) (\w+)\(', r['text'])}
    for row in rows:
        if row['type'] == 'code' and any(re.search(r'\b' + re.escape(s) + r'\(', row['text']) for s in symbols):
            paths.add(row['path'])
    if not paths:
        # A broad map starts at runtime entrypoints; proximity to a community
        # alone is never evidence of a call chain.
        paths = {r['path'] for r in rows if re.search(
            r'(?:^|/)src/(?:main|app\.module)\.ts$|(?:^|/)app/main\.py$|^app\.py$', r['path'])}
    return paths


_GRAPH_COMMUNITY_RE = re.compile(r'(?m)^ARCH MAP: community_id=(\d+)')


def graph_communities(rows):
    """Communities declared by the project's `graph.json` chunks.

    One entry per community_id, in numeric order. The chunk is written by the
    indexer (`ARCH MAP: … / MEMBERS: … / SUMMARY: …`) and is the only authority
    on membership: nothing here is inferred from file proximity.
    """
    found = {}
    for row in rows:
        text = row.get('text') or ''
        match = _GRAPH_COMMUNITY_RE.search(text)
        if not match:
            continue
        community_id = int(match.group(1))
        if community_id in found:  # first chunk wins; the index writes one per id
            continue
        members = re.search(r'(?m)^MEMBERS:\s*(.+)$', text)
        summary = re.search(r'(?ms)^SUMMARY:\s*(.+)$', text)
        found[community_id] = {
            'id': community_id,
            'members': members.group(1).strip() if members else '',
            'summary': ' '.join(summary.group(1).split()) if summary else '',
        }
    return [found[key] for key in sorted(found)]


def render_graph_communities(rows, limit=12, max_members=12, query=''):
    """Literal community list, with members and role, for `architecture`.

    When the query names terms, communities whose members or summary carry them
    come first; ties (and queries with no matching term) keep community_id
    order, so the output is deterministic.
    """
    communities = graph_communities(rows)
    out = ['### 🕸️ COMUNIDADES DEL GRAFO (literal del índice)',
           ('_Del grafo del proyecto (`graph.json`). La pertenencia a una '
            'comunidad no demuestra una llamada._')]
    if not communities:
        out.append('NO_DATA: el índice no tiene chunks de grafo (`graph.json`) '
                   'para este proyecto y rama; no se inventan comunidades. '
                   'Se generan con `novus-rag graph-build` y luego `sync`.')
        return '\n'.join(out)
    terms = {t.lower() for t in re.findall(r'[A-Za-záéíóúñ_]\w{3,}', query or '')
             if t.lower() not in {'architecture', 'communities', 'modules',
                                  'flow', 'project', 'pipeline', 'arquitectura',
                                  'comunidades', 'modulos', 'flujo', 'proyecto'}}

    def _rank(community):
        haystack = (community['members'] + ' ' + community['summary']).lower()
        hits = sum(1 for term in terms if term in haystack)
        return (-hits, -len(community['members'].split(',')), community['id'])

    ordered = sorted(communities, key=_rank) if terms else communities
    if len(communities) > limit:
        out.append(f'_Mostrando {limit} de {len(communities)} comunidades'
                   + (' (primero las que nombran términos de la consulta)'
                      if terms else '') + '; acota con el nombre de un módulo '
                   'o fichero._')
    for community in ordered[:limit]:
        role = community['summary'] or 'rol no resumido en el índice'
        out.append(f"- **community_id={community['id']}** — Rol: {role}")
        members = [m.strip() for m in community['members'].split(',') if m.strip()]
        if members:
            shown = ', '.join(members[:max_members])
            if len(members) > max_members:
                shown += f", … +{len(members) - max_members} miembros"
            out.append(f"  MEMBERS: {shown}")
        else:
            out.append('  MEMBERS: sin miembros declarados en el chunk')
    return '\n'.join(out)


def _line_of_path(rows, path):
    """First real line this path carries, from a chunk header or a MEMBERS entry."""
    for row in rows:
        if row.get('path') != path:
            continue
        match = re.search(r'\(Line (\d+)\)', row.get('text') or '')
        if match:
            return match.group(1)
    for row in rows:
        match = re.search(r'\[' + re.escape(path) + r':(\d+)\]', row.get('text') or '')
        if match:
            return match.group(1)
    for row in rows:
        match = re.search(re.escape(path) + r':(\d+)', row.get('text') or '')
        if match:
            return match.group(1)
    return ''


def render_architecture(query, rows, map_only=False):
    graph_rows = [r for r in rows if (r.get('text') or '').startswith('ARCH MAP:')]
    graph_block = render_graph_communities(
        graph_rows, query=query,
        limit=12 if map_only else 6)
    paths = architecture_scope(query, rows)
    paths.discard('graph.json')
    if not paths:
        return (graph_block + '\n\n### ⚙️ MATRIZ TÉCNICA\n'
                'NO_DATA: no se recuperó evidencia directa para el alcance '
                'pedido; especifica archivo o clase. No se infieren llamadas '
                'desde comunidades.')
    selected = [r for r in rows if r['path'] in paths]
    out = [graph_block,
           '\n### ⚙️ MATRIZ TÉCNICA', '| Archivo (path:line) | Evidencia |', '|---|---|']
    for path in sorted(paths):
        summaries = [r['text'].replace('\n', ' ').replace('|', '/') for r in selected
                     if r['path'] == path and r['type'] == 'summary']
        role = summaries[0].split('PATRON:')[0].strip() if summaries else 'Contratos y cuerpos indexados; rol no resumido'
        line = _line_of_path(rows, path)
        location = f'{path}:{line}' if line else path
        out.append(f'| `{location}` | {role} |')
    out += ['\n### 🔗 FLUJO',
            'Las siguientes relaciones son parámetros de constructor, no secuencias de ejecución.',
            '| Origen | Tipo | Destino | Parámetro | Evidencia |', '|---|---|---|---|---|']
    edges = constructor_evidence(selected)
    for owner, parameter, typ, path in edges:
        out.append(f'| {owner} | constructor_parameter | `{typ}` | {parameter} | `{path}` |')
    if not edges:
        out.append('No se recuperaron constructores: no se infieren inyecciones.')
    owners = {edge[0] for edge in edges}
    consumers = [edge for edge in constructor_evidence(rows)
                 if edge[2] in owners and edge[0] not in owners]
    if consumers:
        out.append('\nConsumidores confirmados por parámetro de constructor (impacto al cambiar el contrato):')
        for owner, parameter, typ, path in consumers[:12]:
            out.append(f'| {owner} | constructor_parameter | `{typ}` | {parameter} | `{path}` |')
        if len(consumers) > 12:
            out.append(f'Se muestran 12 de {len(consumers)} consumidores; acota para profundizar.')
    if map_only:
        return '\n'.join(out)
    code = [r for r in selected if r['type'] == 'code']
    tokens = set(re.findall(r'\b[a-z]{4,}\b', query.lower())) - {
        'architecture', 'pipeline', 'modules', 'main', 'flow', 'project'}
    topical = {r['path'] for r in selected if any(t in r['path'].split('/')[-1].lower() for t in tokens)}
    if topical and not re.search(r'\b[A-Z]\w*(?:Service|Controller|Repository)\b', query):
        symbols = {m.group(1) for r in selected if r['path'] in topical
                   for m in re.finditer(r'CONTRACT: (?:Method|Function) (\w+)\(', r['text'])}
        code = [r for r in code if r['path'] in topical or any(
            re.search(r'\b' + re.escape(name) + r'\(', r['text']) for name in symbols)]
    out.append('\n### Puntos de edición y evidencia de ejecución')
    out.append('Pide `show me the snippet of <símbolo> in <archivo>` para ver el cuerpo completo antes de editar.')
    # Apply the presentation cap after ranking the declared symbol against the
    # task, not file order: joinPrivateTournament must not disappear behind
    # earlier helpers when the user asks about joining a private tournament.
    task_words = re.sub(r'([a-z])([A-Z])', r'\1 \2', query)
    task_tokens = set(re.findall(r'[a-z]{3,}', task_words.lower())) - {
        'architecture', 'service', 'where', 'should', 'what', 'which', 'edit',
        'change', 'need', 'reuse', 'affected', 'consumers', 'the', 'and', 'for'}
    def task_score(row):
        body = row['text'].split('\n', 1)[-1]
        first = body.split('\n', 1)[0]
        words = re.sub(r'([a-z])([A-Z])', r'\1 \2', first)
        words = set(re.findall(r'[a-z]{3,}', words.lower()))
        return len(words & task_tokens)
    code.sort(key=task_score, reverse=True)
    shown = code[:16]
    if len(code) > len(shown):
        out.append(f'Mostrando {len(shown)} de {len(code)} cuerpos relacionados; acota archivo o símbolo para profundizar.')
    for row in shown:
        lines = row['text'].splitlines()
        label = lines[1].strip() if len(lines) > 1 else lines[0]
        location = re.search(r'Line (\d+)', row['text'])
        suffix = ':' + location.group(1) if location else ''
        out.append(f"- `{row['path']}{suffix}` — `{label}`")
        if 'ThreadPoolExecutor' in row['text'] and 'pool.submit' in row['text']:
            out.append('  Paralelismo explícito en este cuerpo (no secuencia lineal):')
            for line in lines:
                if 'ThreadPoolExecutor' in line or 'pool.submit' in line or 'parse_filename(' in line or 'meta = analyze(' in line:
                    out.append('  `' + line.strip() + '`')
    return '\n'.join(out)


def resolve_feature_scope(feature, contracts):
    """Use an explicitly named indexed method to scope a natural-language task.

    Never guess when multiple owners or methods match; broad tasks stay broad.
    """
    matches = set()
    explicit_paths = {r['path'] for r in contracts if r['path'] in feature}
    for row in contracts:
        if explicit_paths and row['path'] not in explicit_paths:
            continue
        match = re.search(r'CONTRACT: Method (\w+)\(.*\) .*?in ([\w.]+) \[', row['text'], re.S)
        if match and match.group(1) != 'constructor':
            method, owner = match.groups()
            if re.search(r'\b' + re.escape(method) + r'\b', feature):
                matches.add(f'{method} in {row["path"]}' if owner.endswith('.py') else f'{owner}.{method}')
    qualified = {identity for identity in matches if identity in feature}
    if len(qualified) == 1:
        return next(iter(qualified))
    services = {identity for identity in matches if identity.split('.')[0].endswith('Service')}
    if len(services) == 1 and all(identity in services or identity.split('.')[0].endswith('Controller') for identity in matches):
        return next(iter(services))
    return next(iter(matches)) if len(matches) == 1 else None


# ------------------------------------------------------------------------- FQ.4
# Provenance of evidence, inferred only from in-memory signals supplied by the
# caller. These helpers never open a project file, never call a provider and
# never infer provenance from the text of a chunk: a quoted path is not evidence
# that the file was read.

EVIDENCE_ORIGINS = ("cache", "index", "model")
ORIGIN_KEYS = EVIDENCE_ORIGINS + ("unknown",)

_ORIGIN_ALIASES = {
    "cache": "cache", "cached": "cache", "caché": "cache", "cache_hit": "cache",
    "index": "index", "indice": "index", "índice": "index", "lancedb": "index",
    "rag": "index", "search": "index",
    "model": "model", "modelo": "model", "provider": "model",
    "proveedor": "model", "llm": "model",
}


def _has_rows(rows):
    if rows is None:
        return False
    if isinstance(rows, (str, bytes)):
        return bool(rows)
    try:
        return len(rows) > 0
    except TypeError:
        # A generator would be consumed by inspection: require a materialized
        # sequence so this classifier stays free of side effects.
        raise TypeError("index_rows must be sized (pass a materialized sequence)") from None


def evidence_origin(*, cache_hit=False, index_rows=None, model_text=None, source=None):
    """Classify one piece of evidence as cache / index / model / unknown.

    The caller supplies signals from the actual work performed: `cache_hit` for
    an answered cache lookup, `index_rows` for rows returned by a retrieval,
    `model_text` for provider output. Explicit `source` (a canonical origin or
    an alias) wins; otherwise cache beats index, index beats model, and no
    signal at all is `unknown` rather than a guess.
    """
    if source is not None:
        key = str(source).strip().lower()
        if key not in _ORIGIN_ALIASES:
            raise ValueError(f"unknown evidence origin: {source}")
        return _ORIGIN_ALIASES[key]
    if cache_hit:
        return "cache"
    if _has_rows(index_rows):
        return "index"
    if model_text is not None and str(model_text).strip():
        return "model"
    return "unknown"


def origin_counts(origins):
    """Deterministic counts with every key present, for redundancy reports."""
    counts = {key: 0 for key in ORIGIN_KEYS}
    for value in origins:
        label = str(value).strip().lower()
        key = label if label in ORIGIN_KEYS else evidence_origin(source=label)
        counts[key] += 1
    return counts

