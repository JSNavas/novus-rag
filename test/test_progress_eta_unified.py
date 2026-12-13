"""Unified progress bar and a visible ETA — regressions written before the fix.

The user reported two symptoms while indexing a large project: the progress bar rendered
as several lines/bars instead of the single bar shown in the demo, and neither
the indexing output nor `novus-rag status` exposed when the work would finish.

Scope: presentation only.  The renderer in ``index_project.py`` must draw the
same single bar in a terminal and when stdout is captured, and both the bar and
`status` must expose an evidence-based ETA.  No provider, git or real index is
touched; the clock is injected.
"""
import io
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import index_project as ip
import novus_cli as cli
import novus_config as cfg


class _Stream(io.StringIO):
    """StringIO that can pretend to be a terminal."""

    def __init__(self, tty=False):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


class _Clock:
    def __init__(self, value=1000.0):
        self.value = value

    def time(self):
        return self.value


@pytest.fixture
def bar(monkeypatch):
    out = _Stream(tty=False)  # captured output: the case that used to scroll
    monkeypatch.setattr(ip, "_PROGRESS_STREAM", out)
    ip._Progress.total = 0
    ip._Progress.facts = 0
    ip._Progress.current = ""
    ip._Progress.started_at = 0.0
    return out


@pytest.fixture
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "USER_DIR", str(tmp_path / ".novus-rag"))
    return tmp_path


# --- one bar, same design everywhere ----------------------------------------

def test_captured_output_keeps_one_bar_instead_of_scrolling(bar):
    ip._Progress.start(3)
    ip._Progress.done("a.py", 1)
    ip._Progress.done("b.py", 1)
    text = bar.getvalue()
    assert "\r" in text, "the demo design overwrites one line"
    assert "\n" not in text, "no intermediate line may scroll in captured output"
    assert text.count("\r") == 3, "start + two updates share the same bar"
    assert "█" in text and "░" in text


def test_tty_and_captured_output_use_the_same_bar_design(monkeypatch):
    lines = {}
    for tty in (True, False):
        out = _Stream(tty=tty)
        monkeypatch.setattr(ip, "_PROGRESS_STREAM", out)
        ip._Progress.total = ip._Progress.facts = 0
        ip._Progress.current, ip._Progress.started_at = "", 0.0
        ip._Progress.start(2)
        ip._Progress.done("a.py", 1)
        lines[tty] = out.getvalue()
    assert lines[True] == lines[False], "the bar must not depend on isatty()"


def test_processing_and_done_share_the_same_bar(bar):
    ip._Progress.start(2)
    ip._Progress.processing("a.py")
    ip._Progress.done("a.py", 1)
    text = bar.getvalue()
    assert text.count("\r") >= 2
    assert "░" in text


def test_final_line_starts_after_the_single_bar(bar):
    ip._Progress.start(2)
    ip._Progress.done("a.py", 1)
    ip._Progress.done("b.py", 1)
    ip._Progress.published()
    text = bar.getvalue()
    assert "\n  ✅ 100%" in text, "success must begin on a fresh line"
    assert ip._Progress.total == 0


def test_abort_line_starts_after_the_single_bar(bar):
    ip._Progress.start(1)
    ip._Progress.done("a.py", 1)
    ip._Progress.abort("Summaries unavailable")
    assert "\n  ⛔" in bar.getvalue()


# --- ETA from observed progress ---------------------------------------------

def test_eta_helper_formats_remaining_time():
    assert ip.estimate_eta(25, 100, 1000.0, now=1100.0) == "5m 00s"
    assert ip.estimate_eta(5, 100, 1000.0, now=1010.0) == "3m 10s"
    assert ip.estimate_eta(9, 10, 1000.0, now=1004.0) == "0s"


def test_eta_helper_does_not_invent_a_deadline_without_samples():
    assert ip.estimate_eta(1, 100, 1000.0, now=1002.0) == ""
    assert ip.estimate_eta(0, 10, 1000.0, now=1100.0) == ""
    assert ip.estimate_eta(10, 10, 1000.0, now=1100.0) == ""
    assert ip.estimate_eta(1, 10, 1000.0, now=1000.0) == ""
    assert ip.estimate_eta(1, 10, 0.0, now=1000.0) == ""


def test_bar_reports_eta_after_enough_samples(bar, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(ip, "time", clock)
    ip._Progress.start(100)
    clock.value = 1100.0
    for n in range(10):
        ip._Progress.done(f"f{n}.py", 1)
    assert "ETA ~15m" in bar.getvalue()


def test_bar_does_not_report_eta_before_samples(bar):
    ip._Progress.start(100)
    ip._Progress.done("a.py", 1)
    assert "ETA" not in bar.getvalue()


# --- status exposes the same estimate --------------------------------------

def test_state_records_phase_start_and_keeps_it_across_progress(isolated_state):
    ip.write_index_state("p", "main", phase="background",
                         pillars={"summaries": {"done": 0, "total": 10,
                                                "status": "running"}})
    first = ip.read_index_state("p", "main")
    assert first.get("phase_started_at")
    ip.write_index_state("p", "main", phase="background",
                         pillars={"summaries": {"done": 5, "total": 10,
                                                "status": "partial"}})
    second = ip.read_index_state("p", "main")
    assert second["phase_started_at"] == first["phase_started_at"]
    assert second["pillars"]["summaries"]["done"] == 5


def _state_with_progress(phase_started_at, done=25, total=100, phase="llm-continuation"):
    return {"project": "p", "branch": "b", "phase": phase,
            "phase_started_at": phase_started_at,
            "pillars": {
                "structural": {"status": "done"},
                "summaries": {"done": done, "total": total, "status": "partial"},
                "semantic": {"done": done, "total": total,
                             "pct": round(done * 100 / total), "status": "running"},
                "graph": {"status": "pending"},
                "conventions": {"status": "pending"},
            }}


def test_status_shows_eta_while_indexing_in_the_background(capsys):
    started = (datetime.now(UTC) - timedelta(seconds=100)).isoformat()
    cli._print_index_state(_state_with_progress(started), alive=True)
    out = capsys.readouterr().out
    assert "ETA estimado" in out or "Estimated ETA" in out
    assert "~5m" in out


def test_status_says_calculating_when_there_are_no_samples_yet(capsys):
    started = datetime.now(UTC).isoformat()
    cli._print_index_state(_state_with_progress(started, done=0, phase="background"),
                           alive=True)
    out = capsys.readouterr().out
    assert "ETA estimado" in out or "Estimated ETA" in out
    assert "calculando" in out or "not enough samples" in out


def test_status_does_not_claim_eta_when_the_background_job_is_dead(capsys):
    started = (datetime.now(UTC) - timedelta(seconds=100)).isoformat()
    cli._print_index_state(_state_with_progress(started), alive=False)
    out = capsys.readouterr().out
    assert "ETA estimado" not in out and "Estimated ETA" not in out


def test_old_state_uses_the_process_start_not_the_moving_state_write(capsys, monkeypatch):
    """A state without phase_started_at must not restart the ETA on every write."""
    # `ps lstart` is pinned to C/UTC, so build the fixture in UTC too.
    ago = datetime.now(UTC) - timedelta(seconds=100)
    estado = _state_with_progress(None)
    estado["pid"] = 4242
    estado["updated_at"] = datetime.now(UTC).isoformat()  # "just written"
    process_start = ago.strftime("%a %b %d %H:%M:%S %Y")

    class _Done:
        stdout = process_start + "\n"

    # The ETA is presented only for a verified live continuation; the mocked
    # pid is not a real process, so pin that verdict and test the clock alone.
    monkeypatch.setattr(ip, "state_process_alive", lambda *_: True)
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: _Done())
    cli._print_index_state(estado, alive=True)
    out = capsys.readouterr().out
    assert "~5m" in out, "ETA must come from the process start ~100 s ago"


def test_live_intent_line_explains_the_core_selection(capsys, monkeypatch):
    class _Table:
        version = 7
        schema = type("S", (), {"names": []})()
    live = {"table": _Table(),
            "coverage": {"structural_files": 1177,
                         "code_files": (1149, 1149),
                         "code_chunks": (15235, 15235),
                         "intent_files": (222, 1149)},
            "dimension": 3072}
    monkeypatch.setattr(cli, "_live_coverage", lambda p, r: live)
    cli._print_live_coverage("p", "main")
    out = capsys.readouterr().out
    assert ("INTENT (archivos): 222/1149" in out
            or "INTENT (files): 222/1149" in out)
    assert "núcleo seleccionado" in out or "selected core only" in out


def test_old_state_eta_uses_its_total_not_all_code_files(capsys):
    started = (datetime.now(UTC) - timedelta(seconds=100)).isoformat()
    estado = _state_with_progress(started, done=0, total=224)
    live = {"coverage": {"intent_files": (100, 1149)}}
    cli._print_index_state(estado, alive=True, live=live)
    out = capsys.readouterr().out
    assert "~2m" in out, "24 of 224 selected files remain, not 1049 of 1149"
