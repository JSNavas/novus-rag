"""Provider failures must fail promptly without destroying published files."""
import asyncio
from types import SimpleNamespace

import httpx
import lancedb
import pytest
from openai import RateLimitError

import index_project as ip
from provider_errors import failure_kind, retry_after_seconds


@pytest.mark.asyncio
async def test_empty_response_retries_keep_the_fallback_time_reservation(monkeypatch):
    import llm

    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: (
        'opencode:primary#1', ['opencode:backup#1'], ''))
    monkeypatch.setattr(llm, '_retry_at', {})
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(llm.time, 'monotonic', lambda: clock.now)
    attempts = []

    async def complete(spec, prompt, system, tokens, timeout):
        attempts.append((spec, timeout))
        if 'backup' in spec:
            clock.now += 0.5
            return llm.Completion('usable answer', 'stop', 10)
        needed = 4 if len(attempts) == 1 else 8
        clock.now += min(needed, timeout)
        if needed > timeout:
            raise TimeoutError()
        return llm.Completion('', 'length', tokens)

    async def wait_for(coroutine, timeout):
        return await coroutine  # The fake provider advances the virtual clock.

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    monkeypatch.setattr(llm.asyncio, 'wait_for', wait_for)
    result = await llm.complete('conventions', max_tokens=1500, timeout=20,
                                openrouter=None, openrouter_model='')
    assert result.text == 'usable answer'
    assert [spec for spec, _ in attempts] == [
        'opencode:primary#1', 'opencode:primary#1', 'opencode:backup#1']
    assert attempts[1][1] == pytest.approx(6)
    assert clock.now == pytest.approx(1010.5)


def test_quota_differs_from_transient_rate_limit():
    error = RateLimitError('GoUsageLimitError: weekly limit',
        response=httpx.Response(429, request=httpx.Request('POST', 'http://test'),
                                headers={'Retry-After': '120'}), body=None)
    assert failure_kind(error) == 'quota'
    assert retry_after_seconds(error) == 120
    assert failure_kind(SimpleNamespace(status_code=429)) == 'rate'
    assert retry_after_seconds(SimpleNamespace(headers={'Retry-After': 'bad'})) == 20


@pytest.mark.asyncio
async def test_exhausted_embedding_batch_is_not_split_or_retried(monkeypatch):
    calls = []
    error = RateLimitError('GoUsageLimitError',
        response=httpx.Response(429, request=httpx.Request('POST', 'http://test')), body=None)

    async def create(**kwargs):
        calls.append(kwargs)
        raise error

    monkeypatch.setattr(ip, 'embed_client', SimpleNamespace(embeddings=SimpleNamespace(create=create)))
    monkeypatch.setattr(ip, '_embed_cache', SimpleNamespace(get=lambda text: None))
    batcher = ip.BatchEmbedder()
    loop = asyncio.get_running_loop()
    batch = [(str(i), loop.create_future()) for i in range(8)]
    await batcher._dispatch(batch)
    results = await asyncio.gather(*(future for _, future in batch), return_exceptions=True)
    assert all(result is error for result in results)
    with pytest.raises(RateLimitError):
        await batcher.embed('another file')
    assert len(calls) == 1


def row(path, text='old', project='sample'):
    return ip.CodeIndex(vector=[0.0] * ip.EMBED_DIM, path=path, text=text,
                        project=project, branch='main', type='code', file_hash='hash', indexed_at='2026-12-05T00:00:00Z')


def test_incremental_publication_is_one_scoped_commit(tmp_path):
    table = ip._open_or_create_table(lancedb.connect(tmp_path / 'db'))
    table.add([row("a'file.py"), row('deleted.py'), row('untouched.py'),
               row('deleted.py', project='other')])
    version = table.version
    ip._publish_file_records(table, [row("a'file.py", 'new')],
        paths={"a'file.py", 'deleted.py'}, project_name='sample', branch='main')
    assert table.version == version + 1
    rows = table.to_arrow().to_pylist()
    assert {(r['project'], r['path'], r['text']) for r in rows} == {
        ('sample', "a'file.py", 'new'), ('sample', 'untouched.py', 'old'),
        ('other', 'deleted.py', 'old')}
    ip._publish_file_records(table, [], paths={"a'file.py"}, project_name='sample', branch='main')
    assert table.count_rows("project = 'sample'") == 1


@pytest.mark.asyncio
async def test_staging_failure_preserves_previous_rows(tmp_path, monkeypatch):
    table = ip._open_or_create_table(lancedb.connect(tmp_path / 'db'))
    table.add([row('main.py')])
    version = table.version
    path = tmp_path / 'main.py'
    path.write_text('value = 2\n')

    async def fail(*args, **kwargs):
        kwargs['records_sink'].append(row('main.py', 'partial'))
        raise RuntimeError('provider unavailable')

    monkeypatch.setattr(ip, 'process_file', fail)
    with pytest.raises(RuntimeError, match='provider unavailable'):
        await ip._stage_incremental_records(table, 'sample', 'main', '',
            code_paths=[str(path)], test_paths=[], business_paths=[], hashes={})
    assert table.version == version
    assert table.to_arrow().to_pylist()[0]['text'] == 'old'


@pytest.mark.asyncio
async def test_transient_embedding_rate_limit_respects_retry_after(monkeypatch):
    calls = []
    sleeps = []
    error = RateLimitError('rate_limit_error',
        response=httpx.Response(429, request=httpx.Request('POST', 'http://test'),
                                headers={'Retry-After': '3'}), body=None)

    async def create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise error
        return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0])])

    async def sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(ip, 'embed_client', SimpleNamespace(embeddings=SimpleNamespace(create=create)))
    monkeypatch.setattr(ip, '_embed_cache', SimpleNamespace(set=lambda *args: None, flush=lambda: None))
    monkeypatch.setattr(ip.asyncio, 'sleep', sleep)
    batcher = ip.BatchEmbedder()
    future = asyncio.get_running_loop().create_future()
    await batcher._dispatch([('text', future)])
    assert await future == [1.0]
    assert len(calls) == 2
    assert sleeps == [3]


def test_current_seal_does_not_create_a_new_snapshot(tmp_path):
    table = ip._open_or_create_table(lancedb.connect(tmp_path / 'db'))
    record = row('main.py')
    record.commit_sha = 'same'
    table.add([record])
    version = table.version
    assert ip.resellar_rama(table, 'sample', 'main', 'same') == 0
    assert table.version == version


@pytest.mark.asyncio
async def test_paid_quota_skips_same_account_across_paid_models(monkeypatch):
    import llm
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: (
        'opencode:primary#1', ['opencode:primary#2', 'opencode:backup#1', 'opencode:backup#2'], ''))
    monkeypatch.setattr(llm, '_retry_at', {})
    calls = []

    async def complete(spec, *args):
        calls.append(spec)
        if spec == 'opencode:primary#1':
            raise llm.LLMUnavailableError('HTTP 429 GoUsageLimitError weekly')
        if spec == 'opencode:primary#2':
            raise llm.LLMUnavailableError('HTTP 503 temporary outage')
        return llm.Completion('ok', 'stop', 1)

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    result = await llm.complete('prompt', timeout=5, openrouter=None, openrouter_model='')
    assert result.text == 'ok'
    assert calls == ['opencode:primary#1', 'opencode:primary#2', 'opencode:backup#2']


@pytest.mark.asyncio
async def test_slow_primary_leaves_time_for_fallback(monkeypatch):
    import llm
    monkeypatch.setattr(llm, 'endpoint_base_url', lambda: 'opencode-directo')
    monkeypatch.setattr(llm, 'opencode_directo', lambda: True)
    monkeypatch.setattr(llm, '_endpoint_chain', lambda: (
        'opencode:primary#1', ['opencode:backup#1'], ''))
    monkeypatch.setattr(llm, '_retry_at', {})
    clock = {'now': 1000.0}
    monkeypatch.setattr(llm.time, 'monotonic', lambda: clock['now'])
    budgets = []

    async def complete(spec, prompt, system, tokens, timeout):
        budgets.append(timeout)
        if 'primary' in spec:
            clock['now'] += timeout
            raise TimeoutError('slow primary')
        return llm.Completion('recovered', 'stop', 1)

    monkeypatch.setattr(llm, '_complete_opencode', complete)
    result = await llm.complete('prompt', timeout=45, openrouter=None, openrouter_model='')
    assert result.text == 'recovered'
    assert budgets == [22.5, 22.5]


@pytest.mark.asyncio
async def test_successful_embedding_batch_survives_a_later_failed_batch(tmp_path, monkeypatch):
    cache_path = str(tmp_path / 'embeddings.json')
    cache = ip.EmbeddingCache(cache_path)
    monkeypatch.setattr(ip, '_embed_cache', cache)
    calls = []

    async def create(**kwargs):
        calls.append(kwargs['input'])
        if 'bad' in kwargs['input']:
            raise RuntimeError('provider temporarily unavailable')
        return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1] * ip.EMBED_DIM)
                                     for _ in kwargs['input']])

    monkeypatch.setattr(ip, 'embed_client', SimpleNamespace(embeddings=SimpleNamespace(create=create)))
    batcher = ip.BatchEmbedder()
    loop = asyncio.get_running_loop()
    first = loop.create_future()
    await batcher._dispatch([('paid chunk', first)])
    await first
    second = loop.create_future()
    await batcher._dispatch([('bad', second)])
    with pytest.raises(RuntimeError):
        await second
    # A fresh cache/batcher represents the next update process. No final
    # success flush is needed for the already completed batch.
    monkeypatch.setattr(ip, '_embed_cache', ip.EmbeddingCache(cache_path))
    vector = await ip.BatchEmbedder().embed('paid chunk')
    assert len(vector) == ip.EMBED_DIM
    assert calls == [['paid chunk'], ['bad']]
