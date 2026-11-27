"""Regression evidence: generic nesting, inverted edges, homonyms and scope."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rag_evidence import constructor_evidence, architecture_scope, render_architecture


def row(path, text, kind='contract'):
    return dict(path=path, text=text, type=kind)


def test_constructor_generics_do_not_create_fake_dependencies():
    rows = [row('service.ts', 'CONTRACT: Method constructor(repo: Repository<Map<string, User>>, logger: PinoLogger) in Service [service.ts]')]
    assert constructor_evidence(rows) == [('Service', 'repo', 'Repository<Map<string, User>>', 'service.ts'), ('Service', 'logger', 'PinoLogger', 'service.ts')]


def test_direction_is_constructor_owner_to_parameter_not_reverse():
    rows = [row('effects.ts', 'CONTRACT: Method constructor(team: FantasyTeamService) in ConsumableEffectsService [effects.ts]'),
            row('team.ts', 'CONTRACT: Method constructor(repo: TeamRepository) in FantasyTeamService [team.ts]')]
    result = render_architecture('architecture of FantasyTeamService', rows)
    assert '| FantasyTeamService | constructor_parameter | `TeamRepository`' in result
    assert '| FantasyTeamService | constructor_parameter | `ConsumableEffectsService`' not in result
    assert 'effects.ts' not in architecture_scope('architecture of FantasyTeamService', rows)
    assert '| ConsumableEffectsService | constructor_parameter | `FantasyTeamService`' in result


def test_main_means_entrypoint_not_every_homonym():
    rows = [row('apps/api/src/main.ts', 'main', 'code'), row('scripts/research/main.py', 'main', 'code'), row('apps/ai/app/main.py', 'main', 'code')]
    assert architecture_scope('architecture modules and main entry points', rows) == {'apps/api/src/main.ts', 'apps/ai/app/main.py'}


def test_missing_constructor_does_not_invent_injection():
    result = render_architecture('architecture of UserService', [row('user.ts', 'CONTRACT: Method run() in UserService [user.ts]')])
    assert 'No se recuperaron constructores' in result


def test_triage_missing_scores_are_not_cached_and_noise_is_bounded(monkeypatch):
    import asyncio
    import novus_mcp as m
    import llm
    monkeypatch.setattr(m, '_triage_score_cache', {})
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'http://local')
    async def empty(*args, **kwargs):
        assert kwargs['max_tokens'] >= 2048
        return llm.Completion('', 'length', 2048)
    monkeypatch.setattr(llm, 'complete', empty)
    scores = asyncio.run(m.get_all_scores('query', [{'text': str(i)} for i in range(5)]))
    assert scores == [2, 2, 1, 1, 1]
    assert m._triage_score_cache == {}


def test_task_relevant_method_survives_presentation_cap():
    rows = [row('team.ts', 'CONTRACT: Method run() in FantasyTeamService [team.ts]')]
    rows += [row('team.ts', f'FILE: team.ts (Line {i})\nhelper{i}() {{}}', 'code') for i in range(20)]
    rows += [row('team.ts', 'FILE: team.ts (Line 99)\nasync joinPrivateTournament() {}', 'code')]
    result = render_architecture('architecture of FantasyTeamService: change how a user joins a private tournament', rows)
    assert 'joinPrivateTournament' in result
    assert result.index('joinPrivateTournament') < result.index('helper0')


def test_task_scope_uses_explicit_method_and_does_not_guess_ambiguous_owner():
    from rag_evidence import resolve_feature_scope
    contracts = [row('team.ts', 'CONTRACT: Method joinPrivateTournament(dto: Dto) -> Promise<void> in FantasyTeamService [team.ts]')]
    assert resolve_feature_scope('Change joining tournaments: joinPrivateTournament, validation and errors', contracts) == 'FantasyTeamService.joinPrivateTournament'
    contracts.append(row('other.ts', 'CONTRACT: Method joinPrivateTournament(dto: Dto) -> Promise<void> in OtherService [other.ts]'))
    assert resolve_feature_scope('joinPrivateTournament', contracts) is None


def test_task_scope_prefers_business_service_over_controller_but_respects_qualification():
    from rag_evidence import resolve_feature_scope
    contracts = [row('s.ts', 'CONTRACT: Method joinPrivateTournament(dto: Dto) -> Promise<void> in FantasyTeamService [s.ts]'),
                 row('c.ts', 'CONTRACT: Method joinPrivateTournament(dto: Dto) in FantasyTeamController [c.ts]')]
    assert resolve_feature_scope('Change joinPrivateTournament validation', contracts) == 'FantasyTeamService.joinPrivateTournament'
    assert resolve_feature_scope('FantasyTeamController.joinPrivateTournament', contracts) == 'FantasyTeamController.joinPrivateTournament'


def test_decorated_multiline_signature_uses_outer_parentheses():
    import novus_mcp as m
    assert m._params_de('joinPrivateTournament(\n @Body() dto: Dto,\n @Req() req: Request\n): Promise<Result>', 'joinPrivateTournament') == ['dto', 'req']
    assert m._params_de('run(values: Map<string, number>, flag: boolean)', 'run') == ['values', 'flag']


def test_exact_body_warning_removed_but_modified_body_stays_marked():
    import novus_mcp as m
    literal = 'async run(\n id: string,\n) {\n return id;\n}'
    warning = '⚠️ **[CÓDIGO DEL MODELO — `run`]**\n```ts\n' + literal + '\n```'
    assert 'CÓDIGO DEL MODELO' not in m._quitar_avisos_respaldados(warning, {'run': {'text': literal, 'path':'s.ts', 'line':1}})
    changed = warning.replace('return id;', 'return "inventado";')
    assert 'CÓDIGO DEL MODELO' in m._quitar_avisos_respaldados(changed, {'run': {'text': literal, 'path':'s.ts', 'line':1}})


def test_module_constant_is_indexed_with_source_line_without_local_variables():
    import index_project as ip
    source = 'import x from "x";\nconst RULES: Record<string,string> = {live: "start"};\nclass Service { run() { const local = 1; return RULES.live; } }\n'
    result = ip.extract_all_chunks('service.ts', source, 'typescript')
    assert any(c['text'].startswith('const RULES:') and c['line'] == 2 for c in result['chunks'])
    assert any('CONTRACT: Constant RULES ' in c for c in result['contracts'])
    assert not any('Constant local ' in c for c in result['contracts'])
