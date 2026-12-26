"""Resolución e informe del estado de la skill por cliente compatible.

Todos los casos usan ``tmp_path`` con dobles inyectados: nunca se lee el HOME
real, nunca se escanean perfiles y nunca se escribe fuera del destino simulado.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_skill_clients as S

SOURCE = "src-skill"


def _inspect(states, calls, versions=None):
    def inspect_fn(path, source):
        calls.append(("inspect", path, source))
        state = states.get(path, "missing")
        if isinstance(state, BaseException):
            raise state
        if state == "missing":
            return {"status": "missing", "path": path, "version": None,
                    "reason": "ausente"}
        version = (versions or {}).get(path, "2.1")
        reason = state
        if state == "outdated":
            reason = ("copia oficial obsoleta; actualización disponible; "
                      "exporta la nueva a un directorio nuevo con "
                      "`novus-rag skill install --to <directorio-nuevo>`")
        return {"status": state, "path": path, "version": version,
                "reason": reason}
    return inspect_fn


def _install(calls, error=None):
    def install_fn(path, source):
        calls.append(("install", path, source))
        if error is not None:
            raise error
        return {"status": "installed", "path": path, "version": "2.1",
                "reason": "instalada"}
    return install_fn


def _run(client, home, *, states=None, enabled=True, install=True, env=None,
         install_error=None, versions=None):
    calls = []
    result = S.skill_status(
        client, home, SOURCE, enabled=enabled, install=install,
        inspect_fn=_inspect(states or {}, calls, versions=versions),
        install_fn=_install(calls, error=install_error),
        env=env,
    )
    return result, calls


def _installs(calls):
    return [c for c in calls if c[0] == "install"]


def test_claude_installed_uses_skill_channel(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run("claude", tmp_path, states={path: "installed"})
    assert res["client"] == "claude"
    assert res["status"] == "installed"
    assert res["path"] == path
    assert res["version"] == "2.1"
    assert res["channel"] == "skill"
    assert res["activation_verified"] is False
    assert not _installs(calls)


def test_codex_path_is_the_agents_skills_exact_route(tmp_path):
    path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    res, _ = _run("codex", tmp_path, states={path: "unchanged"})
    assert res["path"] == path
    assert res["status"] == "unchanged"
    assert res["channel"] == "skill"


def test_disabled_never_installs(tmp_path):
    res, calls = _run("claude", tmp_path, enabled=False, install=True)
    assert res["status"] == "missing"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert not _installs(calls)
    assert "desactivada" in res["reason"]


def test_install_not_requested_reports_missing(tmp_path):
    res, calls = _run("claude", tmp_path, install=False, enabled=True)
    assert res["status"] == "missing"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert not _installs(calls)
    assert "no solicitada" in res["reason"]


def test_readonly_destination_skips_install(tmp_path):
    os.chmod(tmp_path, 0o500)
    try:
        res, calls = _run("claude", tmp_path, install=True, enabled=True)
    finally:
        os.chmod(tmp_path, 0o700)
    assert res["status"] == "missing"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert not _installs(calls)
    assert "permiso" in res["reason"]


def test_opencode_reuses_single_compatible_alternative(tmp_path):
    codex_path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    res, calls = _run("opencode", tmp_path, states={codex_path: "installed"})
    assert res["path"] == codex_path
    assert res["status"] == "installed"
    assert res["channel"] == "skill"
    assert not _installs(calls), "no debe duplicar la alternativa existente"


def test_opencode_installs_into_its_own_dir_when_absent(tmp_path):
    res, calls = _run("opencode", tmp_path)
    own = str(tmp_path / ".config" / "opencode" / "skills" / "novus-rag")
    assert res["status"] == "installed"
    assert res["path"] == own
    installs = _installs(calls)
    assert len(installs) == 1
    assert installs[0][1] == own
    assert installs[0][2] == SOURCE


def test_opencode_detects_config_dir_home(tmp_path):
    home = tmp_path / ".config" / "opencode"
    home.mkdir(parents=True)
    res, calls = _run("opencode", home)
    assert res["path"] == str(home / "skills" / "novus-rag")
    assert len(_installs(calls)) == 1


def test_opencode_multiple_copies_warn_without_writing(tmp_path):
    codex_path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    claude_path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run("opencode", tmp_path,
                      states={codex_path: "installed", claude_path: "custom"})
    assert res["status"] == "custom"
    assert res["path"] is None
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert res["activation_verified"] is False
    assert not _installs(calls)
    assert "copias" in res["reason"]


def test_opencode_reuses_compatible_multiple_copies_without_writing(tmp_path):
    codex_path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    claude_path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run("opencode", tmp_path,
                      states={codex_path: "installed", claude_path: "unchanged"})
    assert res["status"] == "installed"
    assert res["path"] == codex_path
    assert res["version"] == "2.1"
    assert res["channel"] == S.SKILL_CHANNEL
    assert res["activation_verified"] is False
    assert not _installs(calls)
    assert "reutilizada" in res["reason"]


def test_opencode_multiple_copies_with_different_versions_is_custom(tmp_path):
    codex_path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    claude_path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run(
        "opencode", tmp_path,
        states={codex_path: "installed", claude_path: "installed"},
        versions={codex_path: "2.1", claude_path: "2.0"},
    )
    assert res["status"] == "custom"
    assert res["path"] is None
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert not _installs(calls)


def test_custom_skill_is_never_overwritten(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run("claude", tmp_path, states={path: "custom"},
                      install=True, enabled=True)
    assert res["status"] == "custom"
    assert res["path"] == path
    assert res["channel"] == "skill"
    assert not _installs(calls)


def test_install_permission_error_does_not_abort(tmp_path):
    res, calls = _run("claude", tmp_path,
                      install_error=PermissionError(13, "denegado"))
    assert res["status"] == "missing"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert res["activation_verified"] is False
    assert "permiso" in res["reason"].casefold()
    assert len(_installs(calls)) == 1


def test_inspect_exception_returns_fallback_without_raising(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, _ = _run("claude", tmp_path, states={path: RuntimeError("boom")})
    assert res["status"] == "unavailable"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "boom" in res["reason"]


def test_unknown_client_falls_back_without_touching_paths(tmp_path):
    res, calls = _run("cursor", tmp_path)
    assert res["status"] == "unavailable"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "desconocido" in res["reason"]
    assert calls == []


def test_relative_home_falls_back(tmp_path):
    res, calls = _run("claude", Path("relative/home"))
    assert res["status"] == "unavailable"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "home inválido" in res["reason"]
    assert calls == []


def test_ambiguous_env_override_falls_back(tmp_path):
    res, calls = _run("claude", tmp_path,
                      env={"NOVUS_SKILL_PATH": "skills/novus-rag"})
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "ambiguo" in res["reason"]
    assert calls == []

    res, calls = _run("claude", tmp_path,
                      env={"NOVUS_SKILL_PATH": str(tmp_path / "*" / "x")})
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert calls == []


def test_conflicting_env_overrides_fall_back(tmp_path):
    env = {"NOVUS_SKILL_PATH": str(tmp_path / "a"),
           "NOVUS_SKILL_PATH_CLAUDE": str(tmp_path / "b")}
    res, calls = _run("claude", tmp_path, env=env)
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "ambiguo" in res["reason"]
    assert calls == []


def test_valid_env_override_is_the_single_destination(tmp_path):
    dest = tmp_path / "custom-dest" / "novus-rag"
    res, calls = _run("opencode", tmp_path, env={"NOVUS_SKILL_PATH": str(dest)})
    assert res["status"] == "installed"
    assert res["path"] == str(dest)
    installs = _installs(calls)
    assert len(installs) == 1
    assert installs[0][1] == str(dest)
    inspects = [c for c in calls if c[0] == "inspect"]
    assert len(inspects) == 1, "el override descarta el descubrimiento"


def test_result_shape_is_stable(tmp_path):
    res, _ = _run("claude", tmp_path)
    assert set(res) == {"client", "status", "path", "version", "reason",
                        "channel", "activation_verified"}
    assert res["activation_verified"] is False


def test_format_es_reports_all_required_fields(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, _ = _run("claude", tmp_path, states={path: "installed"})
    out = S.format_skill_status(res, lang="es", memory_enabled=False)
    assert "ruta=" + path in out
    assert "versión=2.1" in out
    assert "estado=instalada" in out
    assert "canal=skill" in out
    assert "respaldo novus_rag_contract" in out
    assert "Engram: desactivado por defecto" in out
    assert "no comprobable" in out
    assert "no se garantiza la desactivación de copias externas" in out


def test_format_en_reports_all_required_fields(tmp_path):
    res, _ = _run("claude", tmp_path, install=False)
    out = S.format_skill_status(res, lang="en", memory_enabled=True)
    assert "path=" in out
    assert "version=" in out
    assert "state=missing" in out
    assert "channel=novus_rag_contract" in out
    assert "fallback novus_rag_contract" in out
    assert "Engram: enabled (opt-in)" in out
    assert "not verifiable" in out
    assert "deactivation of external copies not guaranteed" in out


def test_format_never_claims_external_copies_deactivated(tmp_path):
    res, _ = _run("claude", tmp_path, states={
        str(tmp_path / ".claude" / "skills" / "novus-rag"): "installed"})
    out_es = S.format_skill_status(res, lang="es", memory_enabled=False)
    out_en = S.format_skill_status(res, lang="en", memory_enabled=False)
    assert "copias externas desactivadas" not in out_es
    assert "external copies deactivated" not in out_en


def test_outdated_copy_reports_update_without_current_channel_or_writing(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run("claude", tmp_path, states={path: "outdated"},
                      versions={path: "1.1.0"})
    assert res["status"] == "outdated"
    assert res["path"] == path
    assert res["version"] == "1.1.0"
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert res["channel"] != S.SKILL_CHANNEL
    assert res["activation_verified"] is False
    assert "actualización" in res["reason"]
    assert "novus-rag skill install --to" in res["reason"]
    assert not _installs(calls)
    out_es = S.format_skill_status(res, lang="es", memory_enabled=False)
    assert "actualización disponible" in out_es
    assert "canal=novus_rag_contract" in out_es


def test_format_outdated_es_gives_actionable_backup_and_new_path(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, _ = _run("claude", tmp_path, states={path: "outdated"},
                  versions={path: "1.1.0"})
    out = S.format_skill_status(res, lang="es", memory_enabled=False)
    assert "respaldo" in out
    assert "novus-rag skill install --to" in out
    assert "nueva ruta" in out
    assert "no se sobrescribe" in out
    assert "canal=novus_rag_contract" in out
    assert "no comprobable" in out


def test_format_outdated_en_gives_actionable_backup_and_new_path(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, _ = _run("claude", tmp_path, states={path: "outdated"},
                  versions={path: "1.1.0"})
    out = S.format_skill_status(res, lang="en", memory_enabled=False)
    assert "backup" in out
    assert "novus-rag skill install --to" in out
    assert "new path" in out and "new directory" in out
    assert "not overwritten" in out
    assert "channel=novus_rag_contract" in out
    assert "not verifiable" in out


def test_format_no_skill_keeps_opt_out_and_never_claims_auto_activation(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, _ = _run("claude", tmp_path, states={path: "installed"},
                  enabled=False, install=False)
    out_es = S.format_skill_status(res, lang="es", memory_enabled=False)
    out_en = S.format_skill_status(res, lang="en", memory_enabled=False)
    assert "desactivada" in out_es and "conservada" in out_es
    assert "activación automática" not in out_es
    assert "no comprobable" in out_es
    assert "disabled" in out_en and "kept" in out_en
    assert "not activated automatically" in out_en
    assert "not verifiable" in out_en


def test_no_skill_with_existing_copy_respects_opt_out_without_deleting(tmp_path):
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run("claude", tmp_path, states={path: "installed"},
                      enabled=False, install=False)
    assert res["status"] == "installed"
    assert res["path"] == path
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "desactivada" in res["reason"]
    assert "conservada" in res["reason"]
    assert not _installs(calls)
    inspects = [c for c in calls if c[0] == "inspect"]
    assert len(inspects) == 1


def test_outdated_and_installed_same_version_are_ambiguous_duplicates(tmp_path):
    codex_path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    claude_path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run(
        "opencode", tmp_path,
        states={codex_path: "installed", claude_path: "outdated"},
        versions={codex_path: "2.1", claude_path: "2.1"},
    )
    assert res["status"] == "custom"
    assert res["path"] is None
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert "copias" in res["reason"]
    assert not _installs(calls)


def test_duplicate_outdated_copies_are_ambiguous_and_never_reused(tmp_path):
    codex_path = str(tmp_path / ".agents" / "skills" / "novus-rag")
    claude_path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, calls = _run(
        "opencode", tmp_path,
        states={codex_path: "outdated", claude_path: "outdated"},
        versions={codex_path: "1.1.0", claude_path: "1.1.0"},
    )
    assert res["status"] == "custom"
    assert res["path"] is None
    assert res["channel"] == S.CONTRACT_CHANNEL
    assert not _installs(calls)


def test_module_never_reads_home_or_environment(tmp_path, monkeypatch):
    source = (Path(__file__).resolve().parents[1]
              / "novus_skill_clients.py").read_text(encoding="utf-8")
    assert "os.environ" not in source
    assert "Path.home" not in source
    assert "expanduser" not in source

    def _boom(cls):
        raise AssertionError("HOME no debe leerse")

    monkeypatch.setattr(Path, "home", classmethod(_boom))
    path = str(tmp_path / ".claude" / "skills" / "novus-rag")
    res, _ = _run("claude", tmp_path, states={path: "installed"})
    assert res["status"] == "installed"
