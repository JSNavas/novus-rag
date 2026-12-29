"""Puente entre los tests-script y pytest.

`test_mcp_health.py` y `test_chunk_integrity.py` nacieron como scripts
(`python test_x.py [proyecto]`): cada `test_*` DEVUELVE su lista de errores y
`main()` la imprime. pytest los recoge por el nombre y hacia dos cosas mal:
  - los que piden `project_root`/`mod` daban ERROR (fixture inexistente), y
  - los que no piden nada PASABAN aunque devolvieran errores, porque pytest
    ignora el valor de retorno. `test_no_duplicate_top_level_defs` habria
    dado verde con dos `_index_stamp` definidos — justo el bug que existe
    para cazar.
Aqui se dan los fixtures y se convierte "devolvio errores" en un fallo.
"""
import asyncio
import atexit
import importlib.util
import inspect
import os
import pwd
import shutil
import sys
import tempfile

import pytest

# The setup wizard must never install real git hooks from a test.
os.environ.setdefault("NOVUS_NO_EXTRAS", "1")
# The canonical warning text and several fixtures are authored in Spanish. CI
# has no user config, so pin the default before any test imports i18n; tests
# that exercise English still switch the language explicitly.
os.environ.setdefault("NOVUS_OUTPUT_LANGUAGE", "es")

# novus_config applies ~/.novus-rag/config.toml to os.environ on import, so the
# suite must isolate the user's home and keys BEFORE any test module imports it.
_ISOLATED_HOME = tempfile.mkdtemp(prefix="novus-rag-test-home-")
atexit.register(shutil.rmtree, _ISOLATED_HOME, ignore_errors=True)
os.environ["NOVUS_HOME"] = _ISOLATED_HOME
# The index, hashes, logs and caches live in the account's home itself, outside NOVUS_HOME, and
# ignore $HOME on purpose. Without this, the suite writes in the real home of whoever runs it.
_real_getpwuid = pwd.getpwuid


def _isolated_account(uid):
    entry = list(_real_getpwuid(uid))
    if uid == os.getuid():
        entry[5] = _ISOLATED_HOME
    return pwd.struct_passwd(entry)


pwd.getpwuid = _isolated_account
for _name, _file in (("NOVUS_RAG_HASHES", "hashes.json"), ("NOVUS_MCP_LOG", "mcp.log"),
                     ("NOVUS_SUMMARIZER_CACHE", "summarizer.json")):      # and for its child processes
    os.environ[_name] = os.path.join(_ISOLATED_HOME, _file)
for _name in list(os.environ):
    if _name.startswith(("NOVUS_EMBED_", "NOVUS_ACCOUNT", "OPENCODE_API_KEY")):
        del os.environ[_name]

_SCRIPTS = {"test_mcp_health", "test_chunk_integrity"}
# Proyecto indexado contra el que corren los tests de integración. Sin él, esos tests se saltan:
# cada usuario apunta al suyo (NOVUS_TEST_PROJECT), nada fijo a una máquina.
_PROYECTO = os.environ.get("NOVUS_TEST_PROJECT", "")


@pytest.fixture(autouse=True)
def _recargar_config_tras_cada_test():
    """Varios tests recargan novus_config contra un HOME temporal y lo dejan así.

    `importlib.reload` muta el módulo en sitio: el resto de la sesión seguía
    leyendo el HOME del test (idioma de salida, rutas de la BD…) y hacía
    fallar a tests posteriores por orden de ejecución. Al terminar cada test se
    recarga con el entorno ya restaurado por monkeypatch.
    """
    # The exploration budget is MCP process state: every test starts with the
    # counter at zero so it never depends on execution order.
    _mcp = sys.modules.get("novus_mcp")
    if _mcp is not None and hasattr(_mcp, "_reset_exploration_budget"):
        _mcp._reset_exploration_budget()
    yield
    # The CLI marks its own process as quiet or without banner: no other test may inherit it.
    for name in ("NOVUS_VERBOSE", "NOVUS_NO_BANNER"):
        os.environ.pop(name, None)
    import novus_config
    novus_config.load_state.cache_clear()
    importlib.reload(novus_config)
    novus_config.load_state.cache_clear()


@pytest.fixture(autouse=True)
def _aislar_config_usuario(_recargar_config_tras_cada_test, monkeypatch, tmp_path):
    """Cada test arranca con un NOVUS_HOME vacío y sin claves/overrides del host.

    Depende de `_recargar_config_tras_cada_test` para que el monkeypatch se
    deshaga ANTES de la recarga final de novus_config.
    """
    home = tmp_path / ".novus-rag"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    for name in list(os.environ):
        if name.startswith(("NOVUS_EMBED_", "NOVUS_ACCOUNT", "OPENCODE_API_KEY")):
            monkeypatch.delenv(name, raising=False)
    yield


@pytest.fixture
def project_root():
    if not os.path.isdir(_PROYECTO):
        pytest.skip(f"test fixture does not exist: {_PROYECTO}")
    return _PROYECTO


@pytest.fixture(scope="session")
def mod():
    _ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "index_project.py")
    _spec = importlib.util.spec_from_file_location("index_project_t", _ruta)
    _m = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_m)
    return _m


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    if pyfuncitem.module.__name__ not in _SCRIPTS:
        return None
    _f = pyfuncitem.obj
    _args = {k: pyfuncitem.funcargs[k] for k in pyfuncitem._fixtureinfo.argnames}
    _r = _f(**_args)
    if inspect.iscoroutine(_r):
        _r = asyncio.run(_r)
    # `test_real_project` devuelve (n_ficheros, errores).
    if isinstance(_r, tuple) and len(_r) == 2 and isinstance(_r[1], list):
        _r = _r[1]
    if _r:
        pytest.fail(f"{len(_r)} error(es):\n  " + "\n  ".join(map(str, _r[:25])),
                    pytrace=False)
    return True
