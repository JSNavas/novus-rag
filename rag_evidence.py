"""Exact identities and typed architectural evidence from indexed records.

No access to project source files: all evidence is read from the active index.
"""
import re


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


def render_architecture(query, rows, map_only=False):
    paths = architecture_scope(query, rows)
    if not paths:
        return '### 🕸️ COMUNIDADES DEL GRAFO\nNO_DATA: no se recuperó evidencia directa para el alcance pedido; especifica archivo o clase. No se infieren llamadas desde comunidades.'
    selected = [r for r in rows if r['path'] in paths]
    out = ['### 🕸️ COMUNIDADES DEL GRAFO',
           'Mapa de evidencia directa. La pertenencia a una comunidad no demuestra una llamada.',
           '\n### ⚙️ MATRIZ TÉCNICA', '| Archivo | Evidencia |', '|---|---|']
    for path in sorted(paths):
        summaries = [r['text'].replace('\n', ' ').replace('|', '/') for r in selected
                     if r['path'] == path and r['type'] == 'summary']
        role = summaries[0].split('PATRON:')[0].strip() if summaries else 'Contratos y cuerpos indexados; rol no resumido'
        out.append(f'| `{path}` | {role} |')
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
