"""P11-C — an indexing state must name the process that actually runs.

`os.kill(pid, 0)` only proves that *some* process owns the PID: a recycled PID
looks like a live continuation. These tests use real short-lived processes and
a temporary state dir to pin the identity check (PID + OS start token), the
stale-pid write, legacy states and what `status` reports. No real DB/config is
read or written.
"""
import errno
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

import index_project as ip
import novus_cli as cli
import novus_config as cfg


def _current_token(pid):
    """The OS start line of `pid`, read independently of the implementation.

    C/UTC is pinned here too: an independent reader in the caller's locale would
    see a different string for the very same live process.
    """
    return _token_with_env(pid, LC_ALL="C", LANG="C", TZ="UTC")


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """State files go to a temp USER_DIR; no real config or DB is touched."""
    monkeypatch.setattr(cfg, "USER_DIR", str(tmp_path / ".novus-rag"))


@pytest.fixture
def live_process():
    """A real process, alive for the whole test, and its start token."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield proc.pid, _current_token(proc.pid)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _token_with_env(pid, **overrides):
    """`ps lstart` under explicit env — the writer's view, independent of the code."""
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                         capture_output=True, text=True, timeout=3, check=False,
                         env={**os.environ, **overrides})
    return (out.stdout or "").strip()


def _state(pid, token=None, phase="llm-continuation"):
    state = {"project": "p", "branch": "main", "phase": phase,
             "pid": pid, "updated_at": "2026-12-12T00:00:00",
             "pillars": {"structural": {"status": "done"}}}
    if token is not None:
        state["pid_start_token"] = token
    return state


# ── state helper: identity, not just existence ───────────────────────────────

def test_live_continuation_with_matching_token_is_running(live_process):
    pid, _ = live_process
    assert ip._state_is_running(_state(pid, _current_token(pid))) is True


def test_reused_pid_of_a_live_foreign_process_is_not_running(live_process):
    pid, _ = live_process              # a real, live process owns this pid
    stale = _state(pid, "Mon Jan  1 00:00:00 2001")
    assert ip._state_is_running(stale) is False


def test_dead_process_is_not_running():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    token = _current_token(proc.pid)
    assert proc.wait(timeout=10) == 0
    assert ip._state_is_running(_state(proc.pid, token, phase="background")) is False


def test_legacy_state_without_token_keeps_existence_only_check(live_process):
    pid, _ = live_process
    assert ip._state_is_running(_state(pid)) is True      # legacy: pid only
    assert ip._state_is_running(_state(99999999)) is False


def test_state_without_pid_is_not_running():
    assert ip._state_is_running({"phase": "llm-continuation"}) is False


# ── write path: no stale pid on a background milestone ──────────────────────

def test_background_write_drops_the_previous_pid(live_process):
    pid, _ = live_process
    ip.write_index_state("p", "main", phase="llm-continuation", pid=pid)
    first = ip.read_index_state("p", "main")
    assert first["pid"] == pid
    assert first.get("pid_start_token") == _current_token(pid)

    ip.write_index_state("p", "main", phase="background",
                         pillars={"graph": {"status": "running"}})
    second = ip.read_index_state("p", "main")
    assert second["phase"] == "background"
    assert second.get("pid") is None
    assert not second.get("pid_start_token")
    assert ip._state_is_running(second) is False


def test_llm_progress_write_keeps_pid_and_token(live_process):
    pid, _ = live_process
    ip.write_index_state("p", "main", phase="llm-continuation", pid=pid)
    first = ip.read_index_state("p", "main")
    ip.write_index_state("p", "main", phase="llm-continuation",
                         pillars={"summaries": {"done": 3, "total": 10,
                                                "status": "partial"}})
    second = ip.read_index_state("p", "main")
    assert second["pid"] == pid
    assert second.get("pid_start_token") == first.get("pid_start_token")


# ── status CLI reports the same verdict ─────────────────────────────────────

def _use_english(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr(cfg, "output_language", lambda: "en")


def test_status_reports_running_for_a_matching_identity(live_process, capsys, monkeypatch):
    _use_english(monkeypatch)
    pid, _ = live_process
    cli._print_proyecto_progreso("p", "main", _state(pid, _current_token(pid)))
    out = capsys.readouterr().out
    assert "indexed " in out
    assert "stopped" not in out


def test_status_reports_stopped_for_a_reused_pid(live_process, capsys, monkeypatch):
    _use_english(monkeypatch)
    pid, _ = live_process
    cli._print_proyecto_progreso("p", "main", _state(pid, "Mon Jan  1 00:00:00 2001"))
    out = capsys.readouterr().out
    assert "indexing stopped at" in out
    assert "indexed " not in out


def test_status_legacy_live_pid_is_still_running(live_process, capsys, monkeypatch):
    _use_english(monkeypatch)
    pid, _ = live_process
    cli._print_proyecto_progreso("p", "main", _state(pid))   # no token: legacy
    out = capsys.readouterr().out
    assert "indexed " in out
    assert "stopped" not in out


def test_cmd_status_does_not_claim_running_on_a_reused_pid(live_process, capsys,
                                                           monkeypatch):
    _use_english(monkeypatch)
    pid, _ = live_process
    ip.write_index_state("p", "main", phase="llm-continuation", pid=pid)
    path = ip.index_state_path("p", "main")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    data["pid_start_token"] = "Mon Jan  1 00:00:00 2001"   # the previous owner
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)

    monkeypatch.setattr(cli, "_require_branch", lambda: "main")
    monkeypatch.setattr(cli, "_continuation_viva", lambda *_: False)
    monkeypatch.setattr(cli, "_live_coverage", lambda *_: None)
    assert cli.cmd_status(type("A", (), {"proyecto": "p"})) == 0
    out = capsys.readouterr().out
    assert "indexing stopped at" in out
    assert "indexed " not in out


# ── TZ/locale independence: the token describes the process, not the observer ─

def test_token_is_stable_across_tz_and_locale(live_process, monkeypatch):
    pid, _ = live_process
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    utc_token = ip.process_start_token(pid)
    monkeypatch.setenv("TZ", "America/Caracas")
    monkeypatch.setenv("LC_ALL", "es_ES.UTF-8")
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    assert utc_token
    assert ip.process_start_token(pid) == utc_token


def test_v2_token_survives_a_different_checker_tz(live_process, monkeypatch):
    pid, _ = live_process
    monkeypatch.setenv("TZ", "UTC")
    ip.write_index_state("p", "main", phase="llm-continuation", pid=pid)
    state = ip.read_index_state("p", "main")
    assert state.get("pid_start_token_v") == 2
    monkeypatch.setenv("TZ", "America/Caracas")
    assert ip._state_is_running(state) is True


def test_legacy_token_from_another_tz_is_still_running(live_process, monkeypatch):
    pid, _ = live_process
    monkeypatch.setenv("TZ", "UTC")
    legacy = _token_with_env(pid, LC_ALL="C", LANG="C", TZ="America/Caracas")
    assert legacy != ip.process_start_token(pid)
    assert ip._state_is_running(_state(pid, legacy)) is True


def test_uninterpretable_legacy_token_keeps_existence_only(live_process):
    pid, _ = live_process
    assert ip._state_is_running(_state(pid, "lun dic 12 10:29:11 2026")) is True


def test_reused_pid_with_v2_token_is_not_running(live_process):
    pid, _ = live_process
    state = _state(pid, "Sat Jan  1 00:00:00 2001")
    state["pid_start_token_v"] = 2
    assert ip._state_is_running(state) is False


# ── EPERM and timeout must not become false negatives ────────────────────────

def test_eperm_from_kill_keeps_a_live_process_alive(live_process, monkeypatch):
    pid, token = live_process

    def _denied(_pid, _sig):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    with monkeypatch.context() as m:
        m.setattr(ip.os, "kill", _denied)
        assert ip._state_is_running(_state(pid)) is True        # legacy: EPERM = exists
        assert ip._state_is_running(_state(pid, token)) is True  # token still checked


def test_ps_timeout_does_not_mark_a_live_process_stopped(live_process, monkeypatch):
    pid, _ = live_process

    def _timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(["ps"], 3)

    state = _state(pid, "Sat Dec 12 14:29:39 2026")
    state["pid_start_token_v"] = 2
    monkeypatch.setattr(ip.subprocess, "run", _timeout)
    assert ip._state_is_running(state) is True


# ── the finalize gate and status must not act on a false STOPPED ─────────────

def test_finalize_leaves_a_live_continuation_state_untouched(live_process, monkeypatch):
    pid, _ = live_process
    ip.write_index_state("p", "main", phase="llm-continuation", pid=pid)
    before = ip.read_index_state("p", "main")
    monkeypatch.setenv("TZ", "America/Caracas")
    ip._finalize_incremental_state(None, "p", "main")
    after = ip.read_index_state("p", "main")
    assert after["phase"] == "llm-continuation"
    assert after["updated_at"] == before["updated_at"]
    assert after["pid"] == pid
    assert after["pid_start_token"] == before["pid_start_token"]


def test_status_ignores_a_global_pgrep_hit_from_another_project(capsys, monkeypatch):
    """pgrep seeing any continuation must not revive this project's dead state."""
    _use_english(monkeypatch)
    estado = _state(99999999, "Sat Dec 12 14:29:39 2026")
    estado["pid_start_token_v"] = 2

    class _Pgrep:
        returncode = 0
        stdout = "12345\n"       # a foreign project's continuation

    real_run = cli.subprocess.run

    def run_fake(cmd, *args, **kwargs):
        if cmd and cmd[0] == "pgrep":
            return _Pgrep()
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(cli.subprocess, "run", run_fake)
    assert cli._continuation_viva("p", "main", estado) is False
    cli._print_proyecto_progreso("p", "main", estado)
    out = capsys.readouterr().out
    assert "indexing stopped at" in out
    assert "indexed " not in out


# ── fractional UTC zones: a legacy token is not evidence of a recycled PID ──

FRACTIONAL_ZONES = ("Asia/Kolkata", "Asia/Kathmandu", "America/St_Johns")


@pytest.mark.parametrize("zone", FRACTIONAL_ZONES)
def test_fractional_tz_legacy_token_keeps_a_live_process_running(
        live_process, monkeypatch, zone):
    """+05:30, +05:45 and -03:30 are valid zones a whole-hour sweep missed."""
    pid, _ = live_process
    legacy = _token_with_env(pid, LC_ALL="C", LANG="C", TZ=zone)
    assert legacy != ip.process_start_token(pid)
    # The checker runs in yet another zone: the verdict must be about the
    # process, not about whichever TZ happens to be in the environment.
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    assert ip._state_is_running(_state(pid, legacy)) is True


def test_finalize_leaves_a_fractional_legacy_continuation_untouched(
        live_process, monkeypatch):
    """A false STOPPED here would let finalize overwrite live enrichment state."""
    pid, _ = live_process
    ip.write_index_state("p", "main", phase="llm-continuation", pid=pid)
    path = ip.index_state_path("p", "main")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    data["pid_start_token"] = _token_with_env(
        pid, LC_ALL="C", LANG="C", TZ="Asia/Kolkata")
    data.pop("pid_start_token_v", None)   # legacy writer: no version marker
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    before = ip.read_index_state("p", "main")
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    ip._finalize_incremental_state(None, "p", "main")
    after = ip.read_index_state("p", "main")
    assert after["phase"] == before["phase"]
    assert after["updated_at"] == before["updated_at"]
    assert after["pid"] == pid
    assert after["pid_start_token"] == before["pid_start_token"]


def test_v2_reused_pid_is_not_running_even_at_a_fractional_offset(live_process):
    """A v2 mismatch stays definitive: new offsets must not weaken that guard."""
    pid, _ = live_process
    token = ip.process_start_token(pid)
    old = (datetime.strptime(token, ip._LSTART_FMT).replace(tzinfo=UTC)
           - timedelta(hours=5, minutes=30))
    state = _state(pid, old.strftime(ip._LSTART_FMT))
    state["pid_start_token_v"] = 2
    assert ip._state_is_running(state) is False


def test_legacy_pid_from_another_day_is_still_not_running(live_process):
    """The conservative fallback only covers plausible UTC offsets, not any date."""
    pid, token = live_process
    other_day = (datetime.strptime(token, ip._LSTART_FMT).replace(tzinfo=UTC)
                 + timedelta(days=2))
    assert ip._state_is_running(
        _state(pid, other_day.strftime(ip._LSTART_FMT))) is False


def test_off_grid_legacy_token_keeps_existence_only(live_process):
    """An unprovable legacy identity must not declare a live process STOPPED."""
    pid, token = live_process
    skewed = (datetime.strptime(token, ip._LSTART_FMT).replace(tzinfo=UTC)
              + timedelta(minutes=10))
    assert ip._state_is_running(
        _state(pid, skewed.strftime(ip._LSTART_FMT))) is True


def test_status_keeps_running_and_eta_with_a_fractional_legacy_token(
        live_process, monkeypatch, capsys):
    """Status must not print STOPPED or drop the ETA for a live legacy process."""
    _use_english(monkeypatch)
    pid, _ = live_process
    legacy = _token_with_env(pid, LC_ALL="C", LANG="C", TZ="Asia/Kathmandu")
    estado = _state(pid, legacy)
    estado["phase_started_at"] = (datetime.now(UTC) - timedelta(seconds=100)).isoformat()
    estado["pillars"]["summaries"] = {"done": 25, "total": 100, "status": "partial"}
    monkeypatch.setenv("TZ", "Pacific/Honolulu")
    cli._print_proyecto_progreso("p", "main", estado)
    out = capsys.readouterr().out
    assert "indexed " in out
    assert "about 5 min left" in out
    assert "stopped" not in out
