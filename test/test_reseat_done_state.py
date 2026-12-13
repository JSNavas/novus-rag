"""A failed re-seal must not let the state claim the current commit.

`reseat_branch` returns 0 both when nothing needed sealing and when the update
failed. The finalizers used to write `phase="done"` with the current SHA even
while rows stayed sealed at the previous commit, so `status` said the index was
complete and the MCP rejected queries for "branch moved" again. These tests use
an isolated LanceDB and state directory, never the developer's index.
"""
import lancedb
import pytest

import index_project as ip
import novus_config as cfg

PROJECT = "p"
BRANCH = "main"
OLD = "old-commit"
NEW = "new-commit"


class FailingSeal:
    """Real LanceDB reads, but every seal update fails (e.g. missing column)."""

    def __init__(self, table):
        self._table = table
        self.attempts = 0

    def update(self, where, values):
        self.attempts += 1
        raise RuntimeError("missing column")

    def count_rows(self, where=None):
        return self._table.count_rows(where)

    def __getattr__(self, name):
        return getattr(self._table, name)


def _row(path, kind, sha):
    return ip.CodeIndex(
        vector=[0.5] * ip.EMBED_DIM, text=f"{kind}: {path}", path=path,
        project=PROJECT, branch=BRANCH, type=kind,
        indexed_at="2026-12-12T00:00:00Z", commit_sha=sha, file_hash="h")


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setattr(ip, "_COMMIT_SHA", NEW)
    table = ip._open_or_create_table(lancedb.connect(str(tmp_path / "db")))
    table.add([_row("main.py", "code", OLD),
               _row("p-conventions", "conventions", OLD)])
    ip.write_index_state(PROJECT, BRANCH, phase="background", pid=None,
                         commit_sha=OLD, pillars={
                             "summaries": {"status": "running"},
                             "graph": {"status": "pending"},
                             "conventions": {"status": "running"}})
    return table


def test_failed_seal_drops_the_unverified_commit_and_does_not_mutate_rows(seeded):
    failing = FailingSeal(seeded)

    assert ip.reseat_branch(failing, PROJECT, BRANCH, NEW) == 0
    assert failing.attempts == 1
    ip._finalize_incremental_state(failing, PROJECT, BRANCH)

    state = ip.read_index_state(PROJECT, BRANCH)
    assert state["phase"] == "degraded"
    assert not state.get("commit_sha")
    assert seeded.count_rows(f"commit_sha = '{OLD}'") == 2
    assert seeded.count_rows(f"commit_sha = '{NEW}'") == 0


def test_successful_seal_reaches_done_at_the_current_commit(seeded):
    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    ip._finalize_incremental_state(seeded, PROJECT, BRANCH)

    state = ip.read_index_state(PROJECT, BRANCH)
    assert state["phase"] == "done"
    assert state["commit_sha"] == NEW
    assert seeded.count_rows(f"commit_sha = '{NEW}'") == 2


def test_mixed_seals_are_not_treated_as_current(seeded):
    """Incremental indexes mix SHAs until the seal lands: that is not `done`."""
    seeded.add([_row("other.py", "code", NEW)])

    assert ip.check_branch_seal(seeded, PROJECT, BRANCH, NEW) is False
    ip._finalize_incremental_state(seeded, PROJECT, BRANCH)
    assert ip.read_index_state(PROJECT, BRANCH)["phase"] == "degraded"

    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    assert ip.check_branch_seal(seeded, PROJECT, BRANCH, NEW) is True


def test_no_sha_or_uncheckable_adapter_does_not_block_done():
    class NoCount:
        pass

    assert ip.check_branch_seal(NoCount(), PROJECT, BRANCH, "") is True
    assert ip.check_branch_seal(NoCount(), PROJECT, BRANCH, NEW) is True


def test_live_continuation_state_is_untouched_even_with_a_broken_seal(
        seeded, monkeypatch):
    ip.write_index_state(PROJECT, BRANCH, phase="llm-continuation",
                         pid=999999, commit_sha=OLD)
    monkeypatch.setattr(ip, "_state_is_running", lambda *_: True)
    before = ip.read_index_state(PROJECT, BRANCH)

    ip._finalize_incremental_state(FailingSeal(seeded), PROJECT, BRANCH)

    assert ip.read_index_state(PROJECT, BRANCH) == before


class ExplodingCount:
    """`count_rows` exists but raises from inside — not an absent adapter method."""

    def __init__(self, table, exc):
        self._table = table
        self.exc = exc

    def count_rows(self, where=None):
        raise self.exc

    def __getattr__(self, name):
        return getattr(self._table, name)


@pytest.mark.parametrize("exc", [AttributeError("schema drift"), KeyError("commit_sha")])
def test_internal_count_rows_error_is_not_treated_as_a_missing_method(exc):
    assert ip.check_branch_seal(ExplodingCount(None, exc), PROJECT, BRANCH, NEW) is False


def test_prior_new_state_with_old_rows_is_not_confirmed_by_a_broken_probe(seeded):
    ip.write_index_state(PROJECT, BRANCH, phase="done", pid=None, commit_sha=NEW)

    ip._finalize_incremental_state(ExplodingCount(seeded, AttributeError("boom")),
                                   PROJECT, BRANCH)

    state = ip.read_index_state(PROJECT, BRANCH)
    assert state["phase"] == "degraded"
    assert not state.get("commit_sha")
    assert seeded.count_rows(f"commit_sha = '{NEW}'") == 0


def test_empty_sha_clears_an_unverified_claim(seeded):
    ip.write_index_state(PROJECT, BRANCH, phase="degraded", commit_sha=NEW)
    ip.write_index_state(PROJECT, BRANCH, phase="degraded", commit_sha="")
    assert not ip.read_index_state(PROJECT, BRANCH).get("commit_sha")


def test_degraded_state_with_matching_sha_still_retries(seeded):
    """The SHA matched the tip, yet the enrichment never finished: retry."""
    ip.write_index_state(PROJECT, BRANCH, phase="degraded", pid=None, commit_sha=NEW)
    state = ip.read_index_state(PROJECT, BRANCH)

    assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is True


def test_moved_branch_tip_still_retries(seeded):
    """Regression: the original SHA-based continuation trigger is preserved."""
    ip.write_index_state(PROJECT, BRANCH, phase="done", pid=None, commit_sha=OLD)
    state = ip.read_index_state(PROJECT, BRANCH)

    assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is True


def test_valid_done_seal_does_not_spawn_another_continuation(seeded):
    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    ip._finalize_incremental_state(seeded, PROJECT, BRANCH)
    state = ip.read_index_state(PROJECT, BRANCH)

    assert state["phase"] == "done"
    assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is False


def test_live_continuation_is_not_duplicated(seeded, monkeypatch):
    ip.write_index_state(PROJECT, BRANCH, phase="llm-continuation",
                         pid=999999, commit_sha=NEW)
    monkeypatch.setattr(ip, "_state_is_running", lambda *_: True)
    state = ip.read_index_state(PROJECT, BRANCH)

    assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is False


def test_quota_degraded_state_with_valid_seal_never_retries(seeded):
    """A quota failure leaves the seal intact: no LLM spend on later syncs."""
    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    ip.write_index_state(
        PROJECT, BRANCH, phase="degraded", pid=None, commit_sha=NEW,
        pillars={"semantic": {"status": "failed", "reason": "quota exhausted"},
                 "conventions": {"status": "failed", "reason": "quota exhausted"}})
    state = ip.read_index_state(PROJECT, BRANCH)

    assert state["phase"] == "degraded"
    for _ in range(3):
        assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is False


def test_conventions_failure_with_valid_seal_never_retries(seeded):
    """A failed conventions pillar is not a seal failure."""
    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    ip.write_index_state(
        PROJECT, BRANCH, phase="degraded", pid=None, commit_sha=NEW,
        pillars={"conventions": {"status": "failed", "reason": "no conventions row"}})
    state = ip.read_index_state(PROJECT, BRANCH)

    for _ in range(3):
        assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is False


def test_failed_seal_retries_then_stops_after_a_successful_seal(seeded):
    """Only a demonstrably broken seal earns a retry, and only until it heals."""
    failing = FailingSeal(seeded)
    assert ip.reseat_branch(failing, PROJECT, BRANCH, NEW) == 0
    ip._finalize_incremental_state(failing, PROJECT, BRANCH)
    state = ip.read_index_state(PROJECT, BRANCH)

    assert state["phase"] == "degraded"
    assert not state.get("commit_sha")
    assert ip._incremental_needs_continuation(state, failing, PROJECT, BRANCH) is True

    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    ip._finalize_incremental_state(seeded, PROJECT, BRANCH)
    state = ip.read_index_state(PROJECT, BRANCH)

    assert state["phase"] == "done"
    for _ in range(3):
        assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is False


def test_broken_seal_probe_does_not_demonstrate_a_failure(seeded):
    """An unreadable count_rows is not proof of a stale seal: no retry."""
    ip._finalize_incremental_state(ExplodingCount(seeded, AttributeError("boom")),
                                   PROJECT, BRANCH)
    state = ip.read_index_state(PROJECT, BRANCH)
    broken = ExplodingCount(seeded, RuntimeError("boom"))

    assert state["phase"] == "degraded"
    for _ in range(3):
        assert ip._incremental_needs_continuation(state, broken, PROJECT, BRANCH) is False


def test_cleared_sha_with_a_valid_seal_does_not_retry(seeded):
    """An empty SHA alone is not a seal failure when the DB is sealed."""
    ip.reseat_branch(seeded, PROJECT, BRANCH, NEW)
    ip.write_index_state(PROJECT, BRANCH, phase="degraded", pid=None, commit_sha="")
    state = ip.read_index_state(PROJECT, BRANCH)

    assert ip._incremental_needs_continuation(state, seeded, PROJECT, BRANCH) is False
