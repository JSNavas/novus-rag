"""Whole-account policy for embeddings: pinned wins, auto rotates on quota."""
import asyncio
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_embeddings as emb
import novus_mcp
import provider_errors


def _isolate(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("NOVUS_EMBED_", "NOVUS_ACCOUNT", "OPENCODE_API_KEY")):
            monkeypatch.delenv(name, raising=False)
    home = tmp_path / ".novus-rag"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setattr(novus_config, "secrets", dict)
    monkeypatch.setattr(novus_config, "load_state", lambda *a, **k: {})


def test_pinned_client_ignores_explicit_embed_key(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_config, "load_state",
                        lambda *a, **k: {"accounts": {"mode": "pinned", "account": "4"}})
    monkeypatch.setenv("OPENCODE_API_KEY_4", "key-4")
    monkeypatch.setenv("NOVUS_EMBED_API_KEY", "explicit")
    clients = emb.clients()
    assert len(clients) == 1
    assert clients[0].api_key == "key-4"


def test_auto_clients_are_in_account_order(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENCODE_API_KEY_2", "key-2")
    monkeypatch.setenv("OPENCODE_API_KEY_4", "key-4")
    assert [c.api_key for c in emb.clients()] == ["key-2", "key-4"]


def test_quota_cooldown_skips_account_in_the_next_call(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(emb, "_dead_until", {})
    monkeypatch.setenv("OPENCODE_API_KEY_1", "key-1")
    monkeypatch.setenv("OPENCODE_API_KEY_2", "key-2")
    assert [c.api_key for c in emb.clients()] == ["key-1", "key-2"]
    emb.mark_exhausted("key-1", RuntimeError("quota used up"))
    # The next call starts directly on the live account: no extra 429 round-trip.
    assert [c.api_key for c in emb.clients()] == ["key-2"]
    emb.mark_alive("key-1")
    assert [c.api_key for c in emb.clients()] == ["key-1", "key-2"]


def test_query_embedding_rotates_on_quota(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    dim = novus_mcp._MCP_EMBED.dim
    calls = []

    async def fail(**kwargs):
        calls.append("dead")
        raise RuntimeError("quota used up")

    async def ok(**kwargs):
        calls.append("alive")
        return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0] * dim)])

    fake = [SimpleNamespace(embeddings=SimpleNamespace(create=fail)),
            SimpleNamespace(embeddings=SimpleNamespace(create=ok))]
    monkeypatch.setattr(emb, "clients", lambda *_a, **_k: fake)
    monkeypatch.setattr(provider_errors, "failure_kind", lambda _e: "quota")
    monkeypatch.setattr(novus_mcp, "_embed_cache", {})
    monkeypatch.setattr(novus_mcp, "_save_embed_cache", _noop_async)

    vector, hit = asyncio.run(novus_mcp.get_embedding_async("rotation probe"))
    assert hit is False
    assert len(vector) == dim
    assert calls == ["dead", "alive"]


async def _noop_async():
    return None
