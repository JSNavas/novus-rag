"""A source module named `log` (or `logs`/`tmp`/`temp`) is code, not a runtime
artifact. `src/shared/services/log/enums/withdrawal-log.enum.ts` was excluded
by the directory name alone and produced zero chunks; the same module also
disappeared from the test-file contract route. Runtime log directories must
stay excluded.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))  # repo root: the tests live in test/

import index_project as ip
import novus_pack as pk

_ENUM = """export enum WithdrawalLogAction {
  WITHDRAWAL_REALIZED = 'withdrawal_realized',
}
export const WITHDRAWAL_LOG_DESCRIPTION_BY_ACTION: Record<WithdrawalLogAction, string> = {
  [WithdrawalLogAction.WITHDRAWAL_REALIZED]: 'Withdrawal realized',
};
"""

_SPEC = """import { WithdrawalLogAction } from './withdrawal-log.enum';

describe('withdrawal-log enum helpers', () => {
  it('maps a known action', () => {
    expect(WithdrawalLogAction.WITHDRAWAL_REALIZED).toBeDefined();
  });
});
"""

_NORMAL_ENUM = """export enum CommandName {
  AUTOMATIC_PAYMENTS = 'automatic-payments',
}
"""


def _setup(tmp_path, monkeypatch, files):
    for rel, content in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / ".novus-home"))
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    monkeypatch.setattr(ip, "_MASTER_IGNORE", tuple(pk.ignore_list(str(tmp_path))))


def test_enum_under_source_log_dir_yields_chunks_and_spec_is_discovered(tmp_path, monkeypatch):
    files = {
        "src/shared/services/log/enums/withdrawal-log.enum.ts": _ENUM,
        "src/shared/services/log/enums/withdrawal-log.enum.spec.ts": _SPEC,
        "src/shared/enum/commands.enum.ts": _NORMAL_ENUM,
        "logs/runtime.txt": "noise\n",
    }
    _setup(tmp_path, monkeypatch, files)

    enum_path = "src/shared/services/log/enums/withdrawal-log.enum.ts"
    spec_path = "src/shared/services/log/enums/withdrawal-log.enum.spec.ts"
    normal_path = "src/shared/enum/commands.enum.ts"

    assert ip.should_ignore(enum_path) is False
    assert ip.should_ignore(spec_path) is True  # specs stay out of code chunks
    assert ip.should_ignore(normal_path) is False
    assert ip.should_ignore("logs/runtime.txt") is True

    chunks = ip.extract_all_chunks(enum_path, _ENUM, ip.LANG_MAP[".ts"])
    assert chunks["chunks"]
    assert ip.extract_all_chunks(normal_path, _NORMAL_ENUM, ip.LANG_MAP[".ts"])["chunks"]

    tests = dict(ip.collect_test_files(root=str(tmp_path)))
    assert spec_path in tests
    assert "logs/runtime.txt" not in tests

    packed = dict(pk.pack_files(str(tmp_path)))
    assert enum_path in packed
    assert normal_path in packed
    assert "logs/runtime.txt" not in packed


def test_source_modules_with_other_runtime_names_are_not_artifacts(tmp_path, monkeypatch):
    files = {
        "src/log/a.ts": "export const a = 1;\n",
        "src/logs/b.ts": "export const b = 1;\n",
        "src/tmp/c.ts": "export const c = 1;\n",
        "src/temp/d.ts": "export const d = 1;\n",
        "logs/app.log": "runtime\n",
        "tmp/scratch.txt": "scratch\n",
    }
    _setup(tmp_path, monkeypatch, files)

    packed = dict(pk.pack_files(str(tmp_path)))
    for path in ("src/log/a.ts", "src/logs/b.ts", "src/tmp/c.ts", "src/temp/d.ts"):
        assert ip.should_ignore(path) is False, path
        assert path in packed, path
    assert ip.should_ignore("logs/app.log") is True
    assert ip.should_ignore("tmp/scratch.txt") is True
    assert "logs/app.log" not in packed
    assert "tmp/scratch.txt" not in packed
