import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm
import novus_config
import novus_embeddings


def _clean(monkeypatch, home: Path):
    for name in list(os.environ):
        if name.startswith(("NOVUS_EMBED_", "NOVUS_ACCOUNT", "OPENCODE_API_KEY")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    novus_config.load_state.cache_clear()
    monkeypatch.setattr(novus_config, "load_state", lambda *a, **k: {})
    # The CI runner has no ~/.novus-rag/.env; the local machine has four keys.
    # Isolate the provider so the expected chain does not depend on the host.
    monkeypatch.setattr(llm, "_read_project_env", dict)
    monkeypatch.setattr(novus_config, "secrets", dict)


def test_auto_by_default(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    assert novus_config.account_selection() == ("auto", None)


def test_pinned_account_from_env_controls_both_providers(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_ACCOUNT", "4")
    monkeypatch.setenv("OPENCODE_API_KEY_1", "key-1")
    monkeypatch.setenv("OPENCODE_API_KEY_4", "key-4")
    assert novus_config.account_selection() == ("pinned", 4)
    assert llm._opencode_keys() == ["key-4"]
    assert novus_embeddings._opencode_key() == "key-4"


def test_pinned_account_wins_over_explicit_embed_key(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_ACCOUNT", "4")
    monkeypatch.setenv("OPENCODE_API_KEY_4", "key-4")
    monkeypatch.setenv("NOVUS_EMBED_API_KEY", "explicit")
    assert novus_embeddings.opencode_keys() == ["key-4"]
    assert novus_embeddings._opencode_key() == "key-4"
    assert novus_embeddings.resolve().api_key == "key-4"


def test_auto_orders_accounts_from_the_first_one(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENCODE_API_KEY_1", "key-1")
    monkeypatch.setenv("OPENCODE_API_KEY_3", "key-3")
    monkeypatch.setenv("OPENCODE_API_KEY_4", "key-4")
    assert novus_embeddings.opencode_keys() == ["key-1", "key-3", "key-4"]


def test_pinned_missing_account_falls_back_to_auto(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_ACCOUNT", "99")
    monkeypatch.setenv("OPENCODE_API_KEY_2", "key-2")
    # The requested account does not exist, so the normal chain stays intact.
    assert novus_config.account_selection() == ("pinned", 99)
    assert llm._opencode_keys() == ["key-2"]
