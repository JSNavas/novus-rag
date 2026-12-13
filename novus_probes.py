"""Task probes: the executable condition a ticket must satisfy to be called done.

A probe is a JSON file per project/ticket with an ordered list of checks. It is
pure Python (no MCP, no index access): the caller supplies the raw output of an
`index`/`answer` check through a runner, so every kind is testable offline.

Checks:
  command   shell command must exit 0 and, when `expect` is set, print it;
            runs in the probe's saved workdir (or the check's own `cwd`
            resolved there); a missing cwd blocks it before execution. Only a
            workdir recorded as accredited by the plan at probe creation runs a
            command: a saved workdir with no such provenance (legacy/inferred)
            blocks it too
  index     the RAG answer must contain `expect` (a text or a `path:line`)
  answer    an analyze_feature answer: no model code, no critical error,
            at most 40,000 bytes and the expected marker
  approval  never passes: it always asks for human approval

Each probe also keeps a `failures` count: every failed execution increments it,
whatever the cause. That is all it means. A recorded FAIL says a run failed — a
broken test or a missing dependency can fail a check just as the symptom can — so
it never proves the check detected the symptom, and no PASS is presented as
certainty. Probes saved before the field existed keep it `None` (history unknown),
never a guessed zero.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime

import novus_config as cfg

KINDS = ("command", "index", "answer", "approval")
WORKDIR_FROM_PLAN = "plan"
ANSWER_MAX_BYTES = 40_000
ANSWER_FORBIDDEN = ("CÓDIGO DEL MODELO", "Error Crítico")
DEFAULT_TIMEOUT = 120

PROBES_ROOT = os.path.join(cfg.USER_DIR, "state", "probes")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _clean(value: str) -> str:
    """One path component, never a traversal: the probe lives under PROBES_ROOT."""
    name = re.sub(r"[^\w.\-]+", "_", str(value or "").strip())
    name = name.strip("._")
    return name or "unnamed"


def probe_path(project: str, ticket: str) -> str:
    """`~/.novus-rag/state/probes/<project>/<ticket>.json`."""
    return os.path.join(PROBES_ROOT, _clean(project), _clean(ticket) + ".json")


def normalize_checks(checks) -> list[dict]:
    """Accept a list of checks or `{checks: [...], title}`; validate every kind."""
    if isinstance(checks, dict):
        checks = checks.get("checks")
    if not checks:
        raise ValueError("a probe needs at least one check")
    out = []
    for raw in checks:
        if not isinstance(raw, dict):
            raise TypeError(f"check is not an object: {raw!r}")
        kind = str(raw.get("kind") or "").strip().lower()
        if kind not in KINDS:
            raise ValueError(f"unknown check kind {kind!r}; valid: {', '.join(KINDS)}")
        run = str(raw.get("run") or "").strip()
        if kind != "approval" and not run:
            raise ValueError(f"check {kind!r} needs 'run'")
        check = {"kind": kind, "run": run, "expect": str(raw.get("expect") or "")}
        if raw.get("cwd"):
            check["cwd"] = str(raw["cwd"])
        if raw.get("timeout"):
            check["timeout"] = int(raw["timeout"])
        out.append(check)
    return out


def new_probe(project: str, ticket: str, checks, title: str = "",
              index_version: str = "", workdir: str = "") -> dict:
    """The baseline probe, with the exact schema stored on disk.

    `workdir` is the project/subtask checkout supplied by the explicit plan:
    `command` checks run there, not in the cwd of whichever agent happened to
    define the probe. Only a workdir passed here is recorded as accredited by
    the plan; a saved workdir without that record is not trusted.
    """
    return {
        "ticket": ticket,
        "project": project,
        "title": title or ticket,
        "checks": normalize_checks(checks),
        "index_version": index_version or "",
        "workdir": workdir or "",
        "workdir_source": (WORKDIR_FROM_PLAN if workdir else ""),
        "created_at": _now(),
        "attempts": 0,
        "failures": 0,
        "last_result": None,
    }


def save_probe(project: str, probe: dict) -> str:
    """Write the probe atomically and return its path."""
    path = probe_path(project, probe.get("ticket", ""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".probe-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(probe, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def load_probe(project: str, ticket: str) -> dict | None:
    """The stored probe, or None when this ticket has no baseline yet."""
    try:
        with open(probe_path(project, ticket), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    data.setdefault("attempts", 0)
    # Legacy probes have no failure history: None means unknown, never assume zero.
    data.setdefault("failures", None)
    data.setdefault("last_result", None)
    data.setdefault("checks", [])
    data.setdefault("workdir", "")
    # A legacy probe may carry a workdir but has no proof the plan accredited it.
    data.setdefault("workdir_source", "")
    return data


def record_result(project: str, ticket: str, result: dict) -> dict:
    """Store the last run and count one execution and any failed execution."""
    probe = load_probe(project, ticket)
    if probe is None:
        raise FileNotFoundError(probe_path(project, ticket))
    probe["attempts"] = int(probe.get("attempts") or 0) + 1
    if not (result or {}).get("passed"):
        probe["failures"] = int(probe.get("failures") or 0) + 1
    entry = dict(result or {})
    entry.setdefault("evidence", [])
    entry["at"] = _now()
    entry["attempt"] = probe["attempts"]
    probe["last_result"] = entry
    save_probe(project, probe)
    return probe


def attempts(project: str, ticket: str) -> int:
    """How many times this probe has been run, passing or failing."""
    probe = load_probe(project, ticket)
    return int(probe.get("attempts") or 0) if probe else 0


def has_recorded_failure(probe: dict) -> bool | None:
    """Whether a failed execution is on record for this probe.

    `True` means at least one run failed, `False` means none is on record, and
    `None` means the probe predates failure tracking and its history cannot be
    inferred. A recorded failure is not proof that the symptom was detected: a
    broken test or a missing dependency fails a run just as the symptom does.
    """
    failures = probe.get("failures")
    if failures is None:
        return None
    return int(failures) > 0


def _evidence(check: dict, ok: bool, reason: str) -> dict:
    return {"kind": check.get("kind", ""), "ok": bool(ok), "reason": reason}


def _run_command(check: dict, cwd: str | None = None) -> dict:
    run = check["run"]
    expect = check.get("expect") or ""
    timeout = int(check.get("timeout") or DEFAULT_TIMEOUT)
    # `run` is an explicit shell command written by the probe author, not data
    # pasted into a command; the options live apart so the call site stays clear.
    opciones = {"shell": True, "cwd": cwd, "capture_output": True, "text": True,
                "timeout": timeout}
    try:
        done = subprocess.run(run, check=False, **opciones)
    except subprocess.TimeoutExpired:
        return _evidence(check, False, f"timeout after {timeout}s")
    except OSError as exc:
        return _evidence(check, False, f"could not run: {exc}")
    if done.returncode != 0:
        return _evidence(check, False, f"exit {done.returncode} (expected 0)")
    if expect:
        output = (done.stdout or "") + (done.stderr or "")
        if expect not in output:
            return _evidence(check, False, f"missing marker {expect!r}")
    return _evidence(check, True, "exit 0" + (" and expected marker" if expect else ""))


def _run_index(check: dict, raw: str) -> dict:
    expect = check.get("expect") or ""
    if not (raw or "").strip():
        return _evidence(check, False, "empty answer")
    if expect and expect not in raw:
        return _evidence(check, False, f"missing marker {expect!r}")
    return _evidence(check, True, f"answer contains {expect!r}" if expect else "answer received")


def _run_answer(check: dict, raw: str) -> dict:
    text = raw or ""
    size = len(text.encode("utf-8"))
    limit = int(check.get("max_bytes") or ANSWER_MAX_BYTES)
    if size > limit:
        return _evidence(check, False, f"answer is {size} bytes (max {limit})")
    for marker in ANSWER_FORBIDDEN:
        if marker in text:
            return _evidence(check, False, f"answer contains forbidden marker {marker!r}")
    expect = check.get("expect") or ""
    if expect and expect not in text:
        return _evidence(check, False, f"missing marker {expect!r}")
    return _evidence(check, True, f"answer {size} bytes and clean")


def _command_cwd(check: dict, workdir: str) -> tuple[str | None, str]:
    """Resolve the check's cwd inside the probe's accredited checkout.

    An absolute `cwd` is used as-is; a relative one is resolved against that
    checkout. A path that does not exist or is not a directory is refused with a
    precise reason instead of returning None: a None cwd would make subprocess
    run in the server's cwd, executing an untrusted command in a foreign repo.
    `run_probe` calls this only with an existing workdir.
    """
    explicit = str(check.get("cwd") or "")
    if not explicit:
        return workdir, ""
    absolute = os.path.isabs(explicit)
    cwd = explicit if absolute else os.path.join(workdir, explicit)
    if not os.path.isdir(cwd):
        origin = ("absolute check cwd" if absolute
                  else f"relative check cwd {explicit!r} in workdir {workdir!r}")
        return None, (f"command blocked: {origin} resolves to {cwd!r}, which does not "
                      "exist or is not a directory; the command was NOT executed "
                      "(no fallback to the server cwd)")
    return cwd, ""


def _blocked_command_reason(workdir: str, source: str) -> str:
    """Why a command check was refused, without executing anything."""
    if not workdir:
        return ("command blocked: no accredited workdir from the plan; the command was "
                "NOT executed (the server cwd is not a project checkout)")
    if source != WORKDIR_FROM_PLAN:
        return (f"command blocked: saved workdir {workdir!r} has no explicit plan "
                "provenance (legacy or inferred); the command was NOT executed. "
                "Redefine the probe with `verify_task(ticket, checks=[...])` so the "
                "current plan accredits its workdir")
    return (f"command blocked: accredited workdir {workdir!r} no longer exists; "
            "the command was NOT executed")


def run_probe(project: str, probe: dict, runner=None) -> dict:
    """Run the checks in order; stop at the first failure.

    `runner(check)` returns the RAW text for `index`/`answer` checks. `command`
    and `approval` are executed here, so a probe made only of them needs no
    runner. A command check runs only in the probe's saved workdir that the plan
    accredited when the probe was defined (or the check's own `cwd` resolved
    inside it). With no workdir, one recorded without plan provenance (a legacy
    or inferred one), a workdir that no longer exists, or a check `cwd` that does
    not exist, the command is blocked before execution and never falls back to
    the server's cwd. Other check kinds ignore the workdir entirely. Returns
    `{"passed": bool, "evidence": ...}`.
    """
    evidence = []
    workdir = str(probe.get("workdir") or "")
    source = str(probe.get("workdir_source") or "")
    for check in probe.get("checks") or []:
        kind = check.get("kind")
        if kind == "command":
            if not workdir or source != WORKDIR_FROM_PLAN or not os.path.isdir(workdir):
                item = _evidence(check, False, _blocked_command_reason(workdir, source))
            else:
                cwd, reason = _command_cwd(check, workdir)
                item = (_evidence(check, False, reason) if reason
                        else _run_command(check, cwd=cwd))
        elif kind == "approval":
            item = _evidence(check, False, "requires human approval")
        elif kind in ("index", "answer"):
            if runner is None:
                item = _evidence(check, False, f"no runner for a {kind} check")
            else:
                try:
                    raw = runner(check)
                except Exception as exc:  # noqa: BLE001 - a runner failure is a failed check
                    item = _evidence(check, False, f"runner error: {exc}")
                else:
                    if isinstance(raw, dict):
                        raw = raw.get("output") or raw.get("text") or ""
                    raw = "" if raw is None else str(raw)
                    item = (_run_index(check, raw) if kind == "index"
                            else _run_answer(check, raw))
        else:
            item = _evidence(check, False, f"unknown check kind {kind!r}")
        evidence.append(item)
        if not item["ok"]:
            return {"passed": False, "evidence": evidence}
    return {"passed": True, "evidence": evidence}
