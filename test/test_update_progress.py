"""Presentation-only contract for the ``novus-rag update`` progress renderer.

Scope (deliberately narrow): the progress class in ``index_project.py``.  It
must never claim success — ``✅ 100% … files`` — merely because every *file*
was parsed.  The published index is the truth: the success line belongs after
the LanceDB commit/publication, and a run that aborts before it (for example
``Summaries unavailable``) must end with a non-success final line.

These tests are a shared probe (``_ProgressProbe``): the same harness drives a
failing and a succeeding lifecycle.  They are hermetic — no provider, no git,
no real index, no config changes on disk.  The summary *policy* and retry
logic live in ``test_update_summary_recovery.py`` (another agent) and are not
asserted here.
"""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import index_project as ip


class _Stream(io.StringIO):
    """StringIO that can pretend to be a terminal (for the carriage-return path)."""

    def __init__(self, tty=False):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


@pytest.fixture
def probe(monkeypatch):
    """Common probe: capture everything the renderer writes, in a chosen language."""
    class _Probe:
        def __init__(self):
            self.out = _Stream(tty=True)
            monkeypatch.setattr(ip, "_PROGRESS_STREAM", self.out)

        def text(self):
            return self.out.getvalue()

        def start(self, total):
            ip._Progress.start(total)

        def done(self, path):
            ip._Progress.done(path, 1)

    # Isolate the class state left over from any other test.
    ip._Progress.total = 0
    ip._Progress.facts = 0
    ip._Progress.current = ""
    ip._Progress.started_at = 0.0
    return _Probe()


def _set_language(monkeypatch, lang):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
    import novus_config
    novus_config.load_state.cache_clear()


# --- Baseline reproduction: these FAIL before the fix -----------------------

def test_no_success_claim_when_update_aborts_before_publication(probe, monkeypatch):
    """All files processed, then the summary check aborts: no ✅ 100% success.

    Mirrors ``_stage_incremental_records`` → ``_publish_file_records``: the
    per-file loop finishes, the ``Summaries unavailable`` check raises, and
    publication never runs.  Parsing every file is NOT a committed index.
    """
    _set_language(monkeypatch, "en")
    probe.start(3)
    probe.done("a.py")
    probe.done("b.py")
    probe.done("c.py")  # 3/3 files parsed — but nothing is published yet

    # The caller aborts here (LLMUnavailableError from the summary check).
    # Expected after the fix: the renderer's final line is a failure/partial
    # line, not the ✅ success banner.
    ip._Progress.abort("Summaries unavailable")

    out = probe.text()
    assert "✅ 100%" not in out, (
        "renderer claimed success while the update aborted before publication: " + out
    )
    assert ip._Progress.total == 0, "abort must close the progress run"


def test_success_claim_only_after_publication(probe, monkeypatch):
    """The ✅ 100% line must be emitted at commit/publication, not per-file."""
    _set_language(monkeypatch, "en")
    probe.start(2)
    probe.done("a.py")
    probe.done("b.py")
    # Still no success before the commit signal.
    assert "✅ 100%" not in probe.text()

    ip._Progress.published()  # caller just committed/published the index

    out = probe.text()
    assert "✅ 100%" in out
    assert "2/2" in out
    assert ip._Progress.total == 0


# --- EN/ES preservation (must also pass before the fix, must keep passing) ---

@pytest.mark.parametrize("lang,word", [("en", "files"), ("es", "archivos")])
def test_final_success_line_is_localized(probe, monkeypatch, lang, word):
    _set_language(monkeypatch, lang)
    probe.start(1)
    probe.done("a.py")
    ip._Progress.published()
    out = probe.text()
    assert word in out, f"{lang} final line must use {word!r}: {out}"


@pytest.mark.parametrize("lang,word", [("en", "pending"), ("es", "pendiente")])
def test_abort_line_is_localized(probe, monkeypatch, lang, word):
    _set_language(monkeypatch, lang)
    probe.start(1)
    probe.done("a.py")
    ip._Progress.abort("Summaries unavailable")
    out = probe.text()
    assert word in out, f"{lang} abort line must use {word!r}: {out}"
    assert "✅" not in out
