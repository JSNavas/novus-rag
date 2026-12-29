"""Local context/evidence cache for NOVUS RAG (stdlib only, no model calls).

The cache is a deterministic store of already-produced context keyed by an opaque
``context_id`` derived from query, effective params, selected sections/symbols,
token budget, contract/config versions and an explicit scope fingerprint.

Times (``created_at``/``expires_at``) are Unix timestamps in seconds. Tokens are
estimated deterministically as ``max(1, (len(text) + 3) // 4)`` for non-empty
text (and 0 for empty text). Cache files are JSON written atomically (temp file
in the same directory + fsync + os.replace) with mode 0600.

Read failures caused by permissions are reported as
``CACHE_MISS / UNKNOWN_CONTEXT`` (with a descriptive ``foundation``) and counted
in ``permission_error``. Save failures never raise: they return ``None`` and are
counted as ``quota_error`` or ``permission_error``.

Cache directory: by default entries are stored under
``<USER_DIR>/cache/contexts`` (or ``<NOVUS_HOME>/cache/contexts`` when
``NOVUS_HOME`` is set). The ``NOVUS_CONTEXT_CACHE_DIR`` environment variable
overrides that directory; it is resolved at call time so tests and benchmarks
can isolate the cache in a temporary path without touching the real
``~/.novus-rag``.

Response budget contract: ``max_tokens`` bounds the complete serialized JSON
response, including hits and ``CACHE_MISS`` envelopes. The minimum supported
response budget is ``MIN_RESPONSE_TOKENS`` (the compact
``{"status":"CACHE_MISS","reason":"BUDGET_TOO_SMALL"}`` envelope). Requesting a
smaller, negative or non-integer budget raises ``ValueError`` explicitly; it is
never answered with an over-budget payload. Misses serialized under a budget
use the compact ``format_miss_response`` helper, which drops metadata and only
whole ``missing`` items, never cutting a name or citation in half.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import inspect
import json
import os
import re
import tempfile
import threading
import time

import novus_config

SCHEMA_VERSION = 1
DEFAULT_TTL_HOURS = 24

CACHE_MISS_REASONS = {
    "UNKNOWN_CONTEXT": "No existe una entrada de caché para este context_id.",
    "EXPIRED": "La entrada de caché expiró (TTL vencido).",
    "INDEX_CHANGED": "El sello/generación del índice cambió respecto a la entrada guardada.",
    "INDEX_INCOMPLETE": "Algún índice está en estado partial/error; no se usa la caché.",
    "SCOPE_MISMATCH": "El ámbito (capa, usuario, repo, worktree/gitdir/rama/dirty o permisos) no coincide.",
    "SCOPE_UNPROVEN": "El ámbito no está validado o carece de prueba/autorización.",
    "CONFIG_CHANGED": "La configuración o los embeddings cambiaron respecto a la entrada guardada.",
    "MEMORY_CHANGED": "La huella de memoria local cambió respecto a la entrada guardada.",
    "CORRUPT_ENTRY": "La entrada almacenada no es JSON válido o no cumple el esquema.",
    "MISSING_SECTION": "Faltan secciones solicitadas en la entrada almacenada.",
    "MISSING_SYMBOL": "Faltan símbolos solicitados en la entrada almacenada.",
    "BUDGET_TOO_SMALL": "El presupuesto de tokens no alcanza para incluir ninguna entrada seleccionada.",
}

LOCAL_SCOPE_FIELDS = (
    "layer",
    "user",
    "indexes",
    "config",
    "embeddings",
    "permissions",
    "worktree_root",
    "gitdir",
    "branch",
    "dirty",
    "memory",
)
COMMON_SCOPE_FIELDS = (
    "layer",
    "user",
    "repo_id",
    "indexes",
    "config",
    "embeddings",
    "permissions",
    "authorized_worktrees",
)
LOCAL_ONLY_FIELDS = ("worktree_root", "gitdir", "branch", "dirty", "memory")

REQUIRED_RECORD_FIELDS = (
    "schema_version",
    "context_id",
    "scope_fingerprint",
    "scope",
    "indexes",
    "config",
    "embeddings",
    "permissions",
    "memory",
    "created_at",
    "expires_at",
    "sections",
    "symbols",
    "tokens",
    "citations",
    "freshness",
    "query_hash",
    "params_hash",
    "contract_version",
    "config_version",
    "token_budget",
)

_COUNTER_KEYS = (
    "created",
    "hit",
    "miss",
    "evicted",
    "invalidated",
    "corrupt",
    "quota_error",
    "permission_error",
    "lock_wait",
)
_COUNTERS = {key: 0 for key in _COUNTER_KEYS}
_COUNTERS_LOCK = threading.Lock()
_IO_LOCK = threading.Lock()
_CONTEXT_ID_RE = re.compile(r"^ctx_[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Counters and locking
# ---------------------------------------------------------------------------


def _inc(key: str) -> None:
    with _COUNTERS_LOCK:
        _COUNTERS[key] = _COUNTERS.get(key, 0) + 1


def counters() -> dict:
    """Return a thread-safe snapshot of the cache counters."""
    with _COUNTERS_LOCK:
        return dict(_COUNTERS)


def reset_counters() -> dict:
    """Reset all counters to zero and return the zeroed snapshot."""
    with _COUNTERS_LOCK:
        for key in _COUNTER_KEYS:
            _COUNTERS[key] = 0
        return dict(_COUNTERS)


@contextlib.contextmanager
def _io_lock():
    if not _IO_LOCK.acquire(blocking=False):
        _inc("lock_wait")
        _IO_LOCK.acquire()
    try:
        yield
    finally:
        _IO_LOCK.release()


def _count_fs_error(exc: BaseException) -> None:
    err = getattr(exc, "errno", None)
    if err in (errno.ENOSPC, errno.EDQUOT):
        _inc("quota_error")
    elif isinstance(exc, PermissionError) or err in (
        errno.EACCES,
        errno.EPERM,
        errno.EROFS,
    ):
        _inc("permission_error")
    else:
        _inc("permission_error")


# ---------------------------------------------------------------------------
# Cross-process locks and in-process single-flight
# ---------------------------------------------------------------------------


class CacheLockTimeout(TimeoutError):
    """Raised when a cache key lock cannot be acquired before its timeout."""


def _locks_dir() -> str:
    return os.path.join(cache_dir(), ".locks")


def _lock_path(key: str) -> str:
    if not isinstance(key, str) or not key:
        raise ValueError("lock key must be a non-empty string")
    return os.path.join(_locks_dir(), _sha256(key) + ".lock")


def _stale_lock_inode(path: str, stale_after: float):
    """Return the inode of *path* when it is a recoverable orphan lock, else None."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    age = time.time() - st.st_mtime
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return None
    except OSError:
        return st.st_ino if age > stale_after else None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return st.st_ino
    if not isinstance(data, dict):
        return st.st_ino
    pid = data.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return st.st_ino
    if age > stale_after:
        return st.st_ino
    if pid == os.getpid():
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return st.st_ino
    except PermissionError:
        return None
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ESRCH:
            return st.st_ino
        return None
    return None


def _remove_if_same_lock(path: str, inode) -> None:
    if inode is None:
        return
    try:
        st = os.stat(path)
        if st.st_ino != inode:
            return
        os.unlink(path)
    except OSError:
        pass


def _release_lock(path: str, token: str, inode, dev) -> None:
    try:
        st = os.stat(path)
    except OSError:
        return
    if inode is not None and (st.st_ino != inode or (dev is not None and st.st_dev != dev)):
        return
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError):
        data = None
    if isinstance(data, dict) and data.get("token") != token:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


@contextlib.contextmanager
def acquire_cache_lock(
    key: str,
    *,
    timeout: float = 2.0,
    stale_after: float = 30.0,
    poll_interval: float = 0.02,
):
    """Acquire an exclusive file lock for *key* across processes.

    The lock is a 0600 JSON marker under ``<cache_dir>/.locks/<hash>.lock``
    created with ``O_CREAT | O_EXCL``. Contention increments ``lock_wait``
    once per acquisition and waits up to *timeout* seconds before raising
    ``CacheLockTimeout``. Orphan locks (dead PID, malformed content or older
    than *stale_after*) are recovered. The lock is always removed on exit.
    """
    path = _lock_path(key)
    if isinstance(timeout, bool):
        raise TypeError("timeout must be numeric")
    timeout = max(0.0, float(timeout))
    stale_after = max(0.0, float(stale_after))
    poll_interval = max(0.001, float(poll_interval))
    directory = _locks_dir()
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    except OSError as exc:
        _count_fs_error(exc)
        raise
    token = os.urandom(16).hex()
    payload = _canonical(
        {
            "pid": os.getpid(),
            "token": token,
            "created_at": time.time(),
        }
    ).encode("utf-8")
    deadline = time.monotonic() + timeout
    waited = False
    inode = None
    dev = None
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not waited:
                _inc("lock_wait")
                waited = True
            stale_inode = _stale_lock_inode(path, stale_after)
            if stale_inode is not None:
                _remove_if_same_lock(path, stale_inode)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CacheLockTimeout(
                    f"timed out waiting for cache lock {key!r} after {timeout:g}s"
                )
            time.sleep(min(poll_interval, remaining))
            continue
        except FileNotFoundError:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            continue
        except OSError as exc:
            _count_fs_error(exc)
            raise
        try:
            try:
                os.write(fd, payload)
                try:
                    os.fsync(fd)
                except OSError:
                    pass
                st = os.fstat(fd)
                inode, dev = st.st_ino, st.st_dev
            finally:
                os.close(fd)
        except OSError as exc:
            _count_fs_error(exc)
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        break
    try:
        yield
    finally:
        _release_lock(path, token, inode, dev)


def run_with_cache_lock(
    key: str,
    *,
    check,
    build,
    timeout: float = 2.0,
    stale_after: float = 30.0,
):
    """Double-checked cache fill protected by an inter-process lock.

    ``check()`` is called first without acquiring the lock; a non-None result
    is returned directly. Otherwise the lock is acquired, ``check()`` is
    called again, and when still ``None`` ``build()`` is called once. A lock
    timeout propagates as ``CacheLockTimeout``.
    """
    result = check()
    if result is not None:
        return result
    with acquire_cache_lock(key, timeout=timeout, stale_after=stale_after):
        result = check()
        if result is not None:
            return result
        return build()


class _Flight:
    __slots__ = ("event", "exc", "result")

    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.exc = None


_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT: dict = {}
_ASYNC_INFLIGHT: dict = {}


def single_flight(key, builder):
    """Run *builder* once per key among concurrent threads.

    Concurrent callers with the same key wait for the leader and receive the
    same result (or re-raise the leader's exception). Different keys never
    block each other. The key is released when the leader finishes, so a
    later call (or a retry after failure) runs the builder again.
    """
    with _INFLIGHT_LOCK:
        flight = _INFLIGHT.get(key)
        if flight is None:
            flight = _Flight()
            _INFLIGHT[key] = flight
            leader = True
        else:
            leader = False
    if leader:
        try:
            result = builder()
        except BaseException as exc:
            flight.exc = exc
            with _INFLIGHT_LOCK:
                if _INFLIGHT.get(key) is flight:
                    _INFLIGHT.pop(key, None)
            flight.event.set()
            raise
        flight.result = result
        with _INFLIGHT_LOCK:
            if _INFLIGHT.get(key) is flight:
                _INFLIGHT.pop(key, None)
        flight.event.set()
        return result
    flight.event.wait()
    if flight.exc is not None:
        raise flight.exc
    return flight.result


async def _call_async_builder(builder_coro):
    result = builder_coro() if callable(builder_coro) else builder_coro
    if inspect.isawaitable(result):
        return await result
    return result


async def async_single_flight(key, builder_coro):
    """Async counterpart of ``single_flight`` for one running event loop."""
    loop = asyncio.get_running_loop()
    flights = _ASYNC_INFLIGHT.get(loop)
    if flights is None:
        flights = {}
        _ASYNC_INFLIGHT[loop] = flights
    task = flights.get(key)
    if task is None:

        async def _lead():
            try:
                return await _call_async_builder(builder_coro)
            finally:
                current = _ASYNC_INFLIGHT.get(loop)
                if current is not None and current.get(key) is task:
                    current.pop(key, None)
                if current is not None and not current:
                    _ASYNC_INFLIGHT.pop(loop, None)

        task = loop.create_task(_lead())
        flights[key] = task
    return await asyncio.shield(task)


# ---------------------------------------------------------------------------
# Paths, canonical JSON and token estimation
# ---------------------------------------------------------------------------


def cache_dir() -> str:
    """Resolve the cache directory at call time (tests can override env/USER_DIR)."""
    override = os.environ.get("NOVUS_CONTEXT_CACHE_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    home = os.environ.get("NOVUS_HOME")
    if home:
        base = novus_config.expand_data_path(home)
    else:
        base = novus_config.USER_DIR
    return os.path.join(base, "cache", "contexts")


def _cache_dir_fingerprint(directory: str | None = None) -> dict | None:
    """Fingerprint the real cache directory (identity, mode and effective access).

    Never creates or modifies the directory. Returns ``None`` when the
    directory cannot be inspected reliably.
    """
    target = cache_dir() if directory is None else directory
    try:
        st = os.stat(target)
        if (st.st_mode & 0o170000) != 0o040000:
            return None
        real = os.path.realpath(target)
        supports_effective = os.access in os.supports_effective_ids
        access = {}
        for name, flag in (("read", os.R_OK), ("write", os.W_OK), ("execute", os.X_OK)):
            try:
                if supports_effective:
                    allowed = os.access(target, flag, effective_ids=True)
                else:
                    allowed = os.access(target, flag)
            except (NotImplementedError, TypeError):
                allowed = os.access(target, flag)
            access[name] = bool(allowed)
        effective_uid = os.geteuid() if hasattr(os, "geteuid") else None
        effective_gid = os.getegid() if hasattr(os, "getegid") else None
    except (OSError, ValueError, TypeError):
        return None
    return {
        "realpath": real,
        "uid": int(st.st_uid),
        "gid": int(st.st_gid),
        "mode": int(st.st_mode & 0o7777),
        "access": access,
        "effective_uid": effective_uid,
        "effective_gid": effective_gid,
    }


def _entry_path(context_id: str) -> str:
    return os.path.join(cache_dir(), f"{context_id}.json")


def _canonical(obj) -> str:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate (chars/4, minimum 1 for non-empty text)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


MIN_RESPONSE_TOKENS = estimate_tokens(
    json.dumps(
        {"status": "CACHE_MISS", "reason": "BUDGET_TOO_SMALL"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
)


def _as_timestamp(now) -> float:
    if now is None:
        return time.time()
    if hasattr(now, "timestamp"):
        return float(now.timestamp())
    return float(now)


# ---------------------------------------------------------------------------
# Scopes
# ---------------------------------------------------------------------------


def _canonical_path(path) -> str:
    if not isinstance(path, (str, os.PathLike)) or not str(path):
        raise ValueError("invalid path in scope")
    return os.path.realpath(os.path.expanduser(os.fspath(path)))


def validate_review_paths(worktree_root, paths) -> list[str]:
    """Resolve review paths and ensure every one stays inside *worktree_root*.

    The root and every path are canonicalized with ``realpath`` so symlinks
    that escape the worktree and ``..`` segments are rejected with
    ``ValueError``. Returns safe relative paths (POSIX separators). Performs
    no write I/O; the root/paths need not exist.
    """
    if not isinstance(worktree_root, (str, os.PathLike)):
        raise ValueError("invalid worktree_root")  # noqa: TRY004
    root_raw = os.fspath(worktree_root)
    if not isinstance(root_raw, str) or not root_raw or "\x00" in root_raw:
        raise ValueError("invalid worktree_root")
    root = os.path.realpath(os.path.expanduser(root_raw))
    if isinstance(paths, (str, os.PathLike)):
        raw_paths = [paths]
    else:
        try:
            raw_paths = list(paths)
        except TypeError as exc:
            raise ValueError("paths must be an iterable of paths") from exc
    result = []
    for item in raw_paths:
        if not isinstance(item, (str, os.PathLike)):
            raise ValueError("invalid review path")  # noqa: TRY004
        raw = os.fspath(item)
        if not isinstance(raw, str) or not raw or "\x00" in raw:
            raise ValueError("invalid review path")
        expanded = os.path.expanduser(raw)
        candidate = expanded if os.path.isabs(expanded) else os.path.join(root, expanded)
        resolved = os.path.realpath(candidate)
        try:
            common = os.path.commonpath([root, resolved])
        except ValueError as exc:
            raise ValueError(f"review path escapes worktree: {raw}") from exc
        if common != root:
            raise ValueError(f"review path escapes worktree: {raw}")
        rel = os.path.relpath(resolved, root)
        if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
            raise ValueError(f"review path escapes worktree: {raw}")
        if os.sep != "/":
            rel = rel.replace(os.sep, "/")
        result.append(rel)
    return result


def _check_indexes(indexes) -> None:
    if not isinstance(indexes, dict):
        raise ValueError("indexes must be a dict")  # noqa: TRY004
    for name, meta in indexes.items():
        if not isinstance(name, str) or not name:
            raise ValueError("invalid index name")
        if not isinstance(meta, dict):
            raise ValueError("index metadata must be a dict")  # noqa: TRY004
        if meta.get("status") not in ("ok", "partial", "error"):
            raise ValueError("invalid index status")
        if "stamp" not in meta and "generation" not in meta:
            raise ValueError("index metadata requires stamp or generation")
        if "date" in meta and not isinstance(meta["date"], (str, int, float)):
            raise ValueError("invalid index date")
        try:
            _canonical(meta)
        except (TypeError, ValueError) as exc:
            raise ValueError("index metadata is not JSON serializable") from exc


def _check_json_field(value, field: str) -> None:
    try:
        _canonical(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"scope field {field!r} is not JSON serializable") from exc


def validate_scope(scope) -> bool:
    """Validate a scope dict; raise ValueError when incoherent or unproven."""
    if not isinstance(scope, dict):
        raise ValueError("scope must be a dict")  # noqa: TRY004
    layer = scope.get("layer")
    if layer not in ("local", "common"):
        raise ValueError("unknown scope layer")

    if layer == "local":
        allowed = set(LOCAL_SCOPE_FIELDS)
        if set(scope) != allowed:
            missing = sorted(allowed - set(scope))
            extra = sorted(set(scope) - allowed)
            raise ValueError(f"invalid local scope fields (missing={missing}, extra={extra})")
        if not isinstance(scope["user"], str) or not scope["user"]:
            raise ValueError("local scope requires user")
        for field in ("worktree_root", "gitdir"):
            value = scope[field]
            if not isinstance(value, str) or not value or not os.path.isabs(value):
                raise ValueError(f"local scope requires absolute {field}")
        if not isinstance(scope["branch"], str):
            raise ValueError("local scope requires branch")
        if scope["dirty"] is None:
            raise ValueError("local scope requires dirty fingerprint")
        if scope["memory"] is None:
            raise ValueError("local scope requires memory marker")
        _check_json_field(scope["dirty"], "dirty")
        _check_json_field(scope["memory"], "memory")
    else:
        allowed = set(COMMON_SCOPE_FIELDS)
        if set(scope) != allowed:
            missing = sorted(allowed - set(scope))
            extra = sorted(set(scope) - allowed)
            raise ValueError(f"invalid common scope fields (missing={missing}, extra={extra})")
        if not isinstance(scope["user"], str) or not scope["user"]:
            raise ValueError("common scope requires user")
        if not isinstance(scope["repo_id"], str) or not scope["repo_id"]:
            raise ValueError("common scope requires repo_id")
        authorized = scope["authorized_worktrees"]
        if not isinstance(authorized, list) or not authorized:
            raise ValueError("scope_unproven")
        seen = set()
        for path in authorized:
            if not isinstance(path, str) or not path or not os.path.isabs(path):
                raise ValueError("scope_unproven")
            if path in seen:
                raise ValueError("authorized_worktrees must be canonical and unique")
            seen.add(path)
        for field in LOCAL_ONLY_FIELDS:
            if field in scope:
                raise ValueError("common scope cannot contain local-only fields")

    _check_indexes(scope["indexes"])
    for field in ("config", "embeddings", "permissions"):
        _check_json_field(scope[field], field)
    return True


def scope_fingerprint(scope) -> str:
    """Deterministic sha256 fingerprint of a validated scope."""
    validate_scope(scope)
    if scope["layer"] == "local":
        payload = {field: scope[field] for field in LOCAL_SCOPE_FIELDS}
    else:
        authorized = sorted(scope["authorized_worktrees"])
        payload = {
            "layer": "common",
            "user": scope["user"],
            "repo_id": scope["repo_id"],
            "indexes": scope["indexes"],
            "config": scope["config"],
            "embeddings": scope["embeddings"],
            "permissions": scope["permissions"],
            "authorized_worktrees_hash": _sha256(_canonical(authorized)),
        }
    return _sha256(_canonical(payload))


def make_local_scope(
    *,
    user,
    indexes,
    worktree_root,
    gitdir,
    branch,
    dirty,
    memory="disabled",
    config=None,
    embeddings=None,
    permissions=None,
) -> dict:
    """Build a validated local scope from local metadata only."""
    scope = {
        "layer": "local",
        "user": user,
        "indexes": indexes,
        "config": {} if config is None else config,
        "embeddings": {} if embeddings is None else embeddings,
        "permissions": {} if permissions is None else permissions,
        "worktree_root": _canonical_path(worktree_root),
        "gitdir": _canonical_path(gitdir),
        "branch": branch,
        "dirty": dirty,
        "memory": "disabled" if memory is None else memory,
    }
    validate_scope(scope)
    return scope


def make_common_scope(
    *,
    user,
    repo_id,
    indexes,
    worktree_root,
    authorized_worktrees,
    config=None,
    embeddings=None,
    permissions=None,
) -> dict:
    """Build a validated common (immutable evidence) scope.

    ``worktree_root`` must be present and authorized. Missing proof raises
    ``ValueError("scope_unproven")``; an unauthorized worktree raises
    ``PermissionError``. Common scopes never include local memory/dirty/branch.
    """
    if worktree_root is None or not str(worktree_root):
        raise ValueError("scope_unproven")
    if authorized_worktrees is None:
        raise ValueError("scope_unproven")
    if isinstance(authorized_worktrees, (str, os.PathLike)):
        raise ValueError("scope_unproven")  # noqa: TRY004
    try:
        authorized = sorted({_canonical_path(path) for path in authorized_worktrees})
    except (TypeError, ValueError) as exc:
        raise ValueError("scope_unproven") from exc
    if not authorized:
        raise ValueError("scope_unproven")
    root = _canonical_path(worktree_root)
    if root not in authorized:
        raise PermissionError("worktree not authorized for common scope")
    scope = {
        "layer": "common",
        "user": user,
        "repo_id": repo_id,
        "indexes": indexes,
        "config": {} if config is None else config,
        "embeddings": {} if embeddings is None else embeddings,
        "permissions": {} if permissions is None else permissions,
        "authorized_worktrees": authorized,
    }
    validate_scope(scope)
    return scope


# ---------------------------------------------------------------------------
# Entry normalization
# ---------------------------------------------------------------------------


def _normalize_entries(entries, field: str) -> dict:
    if entries is None:
        entries = {}
    if not isinstance(entries, dict):
        raise TypeError(f"{field} must be a dict")
    normalized = {}
    for name, entry in entries.items():
        if not isinstance(name, str):
            raise TypeError(f"{field} names must be strings")
        if isinstance(entry, str):
            content = entry
            citations = []
        elif isinstance(entry, dict):
            content = entry.get("content", "")
            if not isinstance(content, str):
                raise TypeError(f"{field}.{name}.content must be a string")
            citations = entry.get("citations", [])
            if citations is None:
                citations = []
        else:
            raise TypeError(f"{field}.{name} must be a string or dict")
        if not isinstance(citations, list) or any(not isinstance(c, str) for c in citations):
            raise TypeError(f"{field}.{name}.citations must be a list of strings")
        normalized[name] = {
            "content": content,
            "citations": list(citations),
            "tokens": estimate_tokens(content),
        }
    return normalized


def _normalize_citations(citations) -> list:
    if citations is None:
        return []
    if not isinstance(citations, (list, tuple)) or any(not isinstance(c, str) for c in citations):
        raise TypeError("citations must be a list of strings")
    return list(citations)


def _all_indexes_ok(indexes) -> bool:
    if not isinstance(indexes, dict):
        return False
    return all(
        isinstance(meta, dict) and meta.get("status") == "ok"
        for meta in indexes.values()
    )


def _incomplete_index_names(indexes) -> list:
    if not isinstance(indexes, dict):
        return []
    return [
        name
        for name, meta in indexes.items()
        if not isinstance(meta, dict) or meta.get("status") != "ok"
    ]


def _index_versions(indexes) -> dict:
    versions = {}
    for name, meta in indexes.items():
        versions[name] = {
            "stamp": meta.get("stamp"),
            "generation": meta.get("generation"),
            "version": meta.get("version"),
        }
    return versions


# ---------------------------------------------------------------------------
# Atomic persistence
# ---------------------------------------------------------------------------


def _atomic_write(context_id: str, record: dict) -> bool:
    directory = cache_dir()
    target = _entry_path(context_id)
    tmp_path = None
    fd = None
    try:
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        except OSError as exc:
            _count_fs_error(exc)
            return False
        fingerprint = _cache_dir_fingerprint(directory)
        if fingerprint is None:
            _inc("permission_error")
            return False
        record = dict(record)
        record["cache_dir_fingerprint"] = fingerprint
        try:
            payload = _canonical(record)
        except (TypeError, ValueError):
            return False
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
        except OSError as exc:
            _count_fs_error(exc)
            return False
        try:
            fh = os.fdopen(fd, "w", encoding="utf-8")
            fd = None
            with fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target)
            tmp_path = None
            try:
                dfd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
            return True
        except OSError as exc:
            _count_fs_error(exc)
            return False
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
    finally:
        pass


_OPPORTUNISTIC_PURGE_INTERVAL_SECONDS = 60.0
_OPPORTUNISTIC_PURGE_MAX_DIRECTORIES = 32
_OPPORTUNISTIC_PURGE_LAST: dict[str, float] = {}


def _purge_expired_unlocked(now_ts: float, exclude: str | None = None) -> int:
    directory = cache_dir()
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        name = entry.name
        if not (name.startswith("ctx_") and name.endswith(".json")):
            continue
        if exclude is not None and name == f"{exclude}.json":
            continue
        try:
            with open(entry.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            expires = data.get("expires_at") if isinstance(data, dict) else None
            if (
                isinstance(expires, (int, float))
                and not isinstance(expires, bool)
                and now_ts >= float(expires)
            ):
                try:
                    os.unlink(entry.path)
                    _inc("evicted")
                    removed += 1
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    _count_fs_error(exc)
        except (OSError, ValueError, TypeError):
            continue
    return removed


def _opportunistic_purge_unlocked(now_ts: float, exclude: str | None = None) -> None:
    try:
        directory = cache_dir()
        monotonic_now = time.monotonic()
        last = _OPPORTUNISTIC_PURGE_LAST.get(directory)
        elapsed = None if last is None else monotonic_now - last
        if elapsed is not None and 0.0 <= elapsed < _OPPORTUNISTIC_PURGE_INTERVAL_SECONDS:
            return
        _OPPORTUNISTIC_PURGE_LAST.pop(directory, None)
        _OPPORTUNISTIC_PURGE_LAST[directory] = monotonic_now
        while len(_OPPORTUNISTIC_PURGE_LAST) > _OPPORTUNISTIC_PURGE_MAX_DIRECTORIES:
            oldest = next(iter(_OPPORTUNISTIC_PURGE_LAST))
            _OPPORTUNISTIC_PURGE_LAST.pop(oldest, None)
        _purge_expired_unlocked(now_ts, exclude=exclude)
    except (OSError, ValueError, TypeError):
        pass


# ---------------------------------------------------------------------------
# Context identifier
# ---------------------------------------------------------------------------


def _context_name_list(value, field: str) -> list:
    if value is None:
        return []
    if isinstance(value, dict):
        names = list(value.keys())
    elif isinstance(value, (str, bytes)):
        raise TypeError(f"{field} must be a dict or an iterable of names")
    else:
        try:
            names = list(value)
        except TypeError as exc:
            raise TypeError(f"{field} must be a dict or an iterable of names") from exc
    if any(not isinstance(name, str) for name in names):
        raise TypeError(f"{field} names must be strings")
    return sorted(set(names))


def _context_id_from_parts(
    *,
    query,
    params,
    contract_version,
    config_version,
    scope_fp,
    layer,
    section_names,
    symbol_names,
    token_budget,
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "query": query,
        "params": params,
        "contract_version": contract_version,
        "config_version": config_version,
        "scope_fingerprint": scope_fp,
        "layer": layer,
        "sections": section_names,
        "symbols": symbol_names,
        "token_budget": token_budget,
    }
    return "ctx_" + _sha256(_canonical(payload))


def compute_context_id(
    *,
    query,
    params=None,
    contract_version,
    config_version,
    scope,
    sections=None,
    symbols=None,
    token_budget=None,
) -> str:
    """Compute the deterministic opaque context_id before generating content.

    ``sections``/``symbols`` accept an iterable of names or a dict (its keys are
    used). Only names/filters are part of the id, never the generated content.
    """
    validate_scope(scope)
    scope_fp = scope_fingerprint(scope)
    params_norm = {} if params is None else params
    section_names = _context_name_list(sections, "sections")
    symbol_names = _context_name_list(symbols, "symbols")
    return _context_id_from_parts(
        query=query,
        params=params_norm,
        contract_version=contract_version,
        config_version=config_version,
        scope_fp=scope_fp,
        layer=scope["layer"],
        section_names=section_names,
        symbol_names=symbol_names,
        token_budget=token_budget,
    )


# ---------------------------------------------------------------------------
# Save / get / invalidate / purge
# ---------------------------------------------------------------------------


def save_context(
    *,
    query,
    params=None,
    contract_version,
    config_version,
    scope,
    sections,
    symbols=None,
    citations=None,
    freshness=None,
    ttl_hours=None,
    now=None,
    token_budget=None,
) -> str | None:
    """Validate and atomically save a context entry. Returns context_id or None."""
    try:
        validate_scope(scope)
    except (ValueError, TypeError):
        return None
    if not _all_indexes_ok(scope["indexes"]):
        return None
    try:
        norm_sections = _normalize_entries(sections, "sections")
        norm_symbols = _normalize_entries(symbols, "symbols")
        citations_norm = _normalize_citations(citations)
        freshness_norm = {} if freshness is None else freshness
        params_norm = {} if params is None else params
        now_ts = _as_timestamp(now)
        ttl = DEFAULT_TTL_HOURS if ttl_hours is None else float(ttl_hours)
    except (TypeError, ValueError):
        return None
    if ttl < 0:
        return None
    expires_at = now_ts + ttl * 3600.0
    scope_fp = scope_fingerprint(scope)
    memory = scope["memory"] if scope["layer"] == "local" else "disabled"
    try:
        query_hash = _sha256(_canonical(query))
        params_hash = _sha256(_canonical(params_norm))
        context_id = _context_id_from_parts(
            query=query,
            params=params_norm,
            contract_version=contract_version,
            config_version=config_version,
            scope_fp=scope_fp,
            layer=scope["layer"],
            section_names=sorted(set(norm_sections)),
            symbol_names=sorted(set(norm_symbols)),
            token_budget=token_budget,
        )
        _canonical(freshness_norm)
        _canonical(contract_version)
        _canonical(config_version)
    except (TypeError, ValueError):
        return None
    tokens = sum(e["tokens"] for e in norm_sections.values()) + sum(
        e["tokens"] for e in norm_symbols.values()
    )
    record = {
        "schema_version": SCHEMA_VERSION,
        "context_id": context_id,
        "scope_fingerprint": scope_fp,
        "scope": scope,
        "indexes": scope["indexes"],
        "config": scope["config"],
        "embeddings": scope["embeddings"],
        "permissions": scope["permissions"],
        "memory": memory,
        "created_at": now_ts,
        "expires_at": expires_at,
        "sections": norm_sections,
        "symbols": norm_symbols,
        "tokens": tokens,
        "citations": citations_norm,
        "freshness": freshness_norm,
        "query_hash": query_hash,
        "params_hash": params_hash,
        "contract_version": contract_version,
        "config_version": config_version,
        "token_budget": token_budget,
    }
    with _io_lock():
        _opportunistic_purge_unlocked(now_ts, exclude=context_id)
        if not _atomic_write(context_id, record):
            return None
        _inc("created")
        return context_id


_REASONS_EN = {
    "UNKNOWN_CONTEXT": "There is no cache entry for this context_id.",
    "EXPIRED": "The cache entry expired (TTL reached).",
    "INDEX_CHANGED": "The index changed since the entry was saved.",
    "INDEX_INCOMPLETE": "An index is in partial/error state; the cache is not used.",
    "SCOPE_MISMATCH": "The scope (layer, user, repo, worktree/gitdir/branch/dirty or permissions) does not match.",
    "SCOPE_UNPROVEN": "The scope is not validated or has no proof/authorization.",
    "CONFIG_CHANGED": "The configuration or the embeddings changed since the entry was saved.",
    "MEMORY_CHANGED": "The local memory fingerprint changed since the entry was saved.",
    "CORRUPT_ENTRY": "The stored entry is not valid JSON or does not follow the schema.",
    "MISSING_SECTION": "Requested sections are missing from the stored entry.",
    "MISSING_SYMBOL": "Requested symbols are missing from the stored entry.",
    "BUDGET_TOO_SMALL": "The token budget cannot fit any selected entry.",
    "No se pudo leer la entrada de caché (error de permisos o E/S).":
        "The cache entry could not be read (permission or I/O error).",
    "La entrada no contiene una huella verificable del directorio de caché.":
        "The entry has no verifiable fingerprint of the cache directory.",
    "No se pudo comprobar la huella del directorio de caché.":
        "The fingerprint of the cache directory could not be checked.",
    "La huella del directorio de caché cambió respecto a la entrada guardada.":
        "The fingerprint of the cache directory changed since the entry was saved.",
}


def _reason_text(reason, foundation: str | None = None) -> str:
    """Why the cache missed, in the configured output language."""
    if novus_config.output_language() == "en":
        text = _REASONS_EN.get(foundation or reason)
        if text:
            return text
    return foundation or CACHE_MISS_REASONS.get(reason) or "CACHE_MISS"


def _miss(reason: str, context_id, missing=None, foundation: str | None = None) -> dict:
    """Build a full CACHE_MISS envelope (counted once as a miss).

    The returned dict is not budgeted by itself: when a response budget is
    requested, serialize it through :func:`format_miss_response` with
    ``max_tokens`` so ``MIN_RESPONSE_TOKENS`` is enforced and the serialized
    envelope never exceeds the requested budget.
    """
    _inc("miss")
    text = _reason_text(reason, foundation)
    return {
        "status": "CACHE_MISS",
        "reason": reason,
        "context_id": context_id,
        "missing": list(missing or []),
        "foundation": text,
    }


def _check_response_budget(max_tokens) -> int:
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int):
        raise ValueError(  # noqa: TRY004 - contract requires ValueError
            f"max_tokens={max_tokens!r} must be an integer >= "
            f"MIN_RESPONSE_TOKENS={MIN_RESPONSE_TOKENS} (minimum supported budget "
            f"is {MIN_RESPONSE_TOKENS})"
        )
    if max_tokens < MIN_RESPONSE_TOKENS:
        raise ValueError(
            f"max_tokens={max_tokens} is below MIN_RESPONSE_TOKENS="
            f"{MIN_RESPONSE_TOKENS}; minimum supported budget is "
            f"{MIN_RESPONSE_TOKENS} tokens"
        )
    return max_tokens


def format_miss_response(
    context_id,
    reason,
    *,
    missing=None,
    foundation=None,
    max_tokens=None,
) -> str:
    """Serialize a CACHE_MISS envelope, optionally under a strict budget.

    With ``max_tokens is None`` the output is the canonical non-compact JSON
    with ``status``, ``reason``, ``context_id``, ``missing`` and ``foundation``.
    With a budget, ``max_tokens`` must be an integer >= ``MIN_RESPONSE_TOKENS``
    (smaller, negative or non-integer values raise ``ValueError``). The output
    is compact JSON whose ``estimate_tokens`` is guaranteed to be <= budget:
    ``foundation`` is dropped first, then complete trailing ``missing`` items
    are omitted (adding ``missing_omitted`` only if it fits), and finally
    optional metadata is dropped while preserving a valid
    ``{"status":"CACHE_MISS","reason":...}`` envelope. If the reason itself
    cannot fit, the minimal ``BUDGET_TOO_SMALL`` envelope is returned.
    """
    if max_tokens is not None:
        max_tokens = _check_response_budget(max_tokens)

    missing_list = list(missing or [])
    reason_text = reason if isinstance(reason, str) and reason else "BUDGET_TOO_SMALL"
    foundation_text = _reason_text(reason_text, foundation)

    if max_tokens is None:
        payload = {
            "status": "CACHE_MISS",
            "reason": reason_text,
            "context_id": context_id,
            "missing": missing_list,
            "foundation": foundation_text,
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    def _compact(payload: dict) -> str:
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def _fit(payload: dict) -> str | None:
        try:
            text = _compact(payload)
        except (TypeError, ValueError):
            return None
        if estimate_tokens(text) > max_tokens:
            return None
        try:
            decoded = json.loads(text)
        except (TypeError, ValueError):
            return None
        if not isinstance(decoded, dict) or decoded.get("status") != "CACHE_MISS":
            return None
        if not isinstance(decoded.get("reason"), str) or not decoded["reason"]:
            return None
        return text

    full = {
        "status": "CACHE_MISS",
        "reason": reason_text,
        "context_id": context_id,
        "missing": missing_list,
        "foundation": foundation_text,
    }
    text = _fit(full)
    if text is not None:
        return text

    base = {
        "status": "CACHE_MISS",
        "reason": reason_text,
        "context_id": context_id,
    }

    # 1) Drop foundation; keep all missing items.
    candidate = dict(base)
    candidate["missing"] = missing_list
    text = _fit(candidate)
    if text is not None:
        return text

    # 2) Omit complete trailing missing items, never cutting one in half.
    total = len(missing_list)
    for kept_count in range(total - 1, -1, -1):
        kept = missing_list[:kept_count]
        omitted_count = total - kept_count
        with_count = dict(base)
        with_count["missing"] = kept
        with_count["missing_omitted"] = omitted_count
        text = _fit(with_count)
        if text is not None:
            return text
        without_count = dict(base)
        without_count["missing"] = kept
        text = _fit(without_count)
        if text is not None:
            return text

    # 3) Drop optional metadata while keeping a valid CACHE_MISS envelope.
    for candidate in (
        {"status": "CACHE_MISS", "reason": reason_text, "context_id": context_id},
        {"status": "CACHE_MISS", "reason": reason_text},
    ):
        text = _fit(candidate)
        if text is not None:
            return text

    # The minimal BUDGET_TOO_SMALL envelope always fits because
    # MIN_RESPONSE_TOKENS <= max_tokens.
    return _compact({"status": "CACHE_MISS", "reason": "BUDGET_TOO_SMALL"})


def _validate_entry_dict(entries, field: str) -> None:
    if not isinstance(entries, dict):
        raise ValueError(f"{field} must be a dict")  # noqa: TRY004
    for name, entry in entries.items():
        if not isinstance(name, str):
            raise ValueError(f"{field} names must be strings")  # noqa: TRY004
        if not isinstance(entry, dict):
            raise ValueError(f"{field}.{name} must be a dict")  # noqa: TRY004
        if not isinstance(entry.get("content"), str):
            raise ValueError(f"{field}.{name}.content must be a string")  # noqa: TRY004
        citations = entry.get("citations")
        if not isinstance(citations, list) or any(not isinstance(c, str) for c in citations):
            raise ValueError(f"{field}.{name}.citations must be a list of strings")
        tokens = entry.get("tokens")
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
            raise ValueError(f"{field}.{name}.tokens must be a non-negative int")


def _validate_record(record, context_id: str) -> None:
    if not isinstance(record, dict):
        raise ValueError("record must be a dict")  # noqa: TRY004
    if not set(REQUIRED_RECORD_FIELDS) <= set(record):
        raise ValueError("record is missing required fields")
    version = record["schema_version"]
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise ValueError("unsupported schema_version")
    if record["context_id"] != context_id:
        raise ValueError("context_id mismatch")
    if not isinstance(record["scope_fingerprint"], str):
        raise ValueError("scope_fingerprint must be a string")  # noqa: TRY004
    scope = record["scope"]
    validate_scope(scope)
    if scope_fingerprint(scope) != record["scope_fingerprint"]:
        raise ValueError("scope_fingerprint mismatch")
    for field in ("indexes", "config", "embeddings", "permissions"):
        if _canonical(record[field]) != _canonical(scope[field]):
            raise ValueError(f"record {field} differs from scope")
    if scope["layer"] == "local":
        if _canonical(record["memory"]) != _canonical(scope["memory"]):
            raise ValueError("record memory differs from local scope")
    elif record["memory"] != "disabled":
        raise ValueError("common scope cannot carry memory")
    for field in ("created_at", "expires_at"):
        value = record[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{field} must be numeric")  # noqa: TRY004
    tokens = record["tokens"]
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
        raise ValueError("tokens must be a non-negative int")
    _validate_entry_dict(record["sections"], "sections")
    _validate_entry_dict(record["symbols"], "symbols")
    entries_tokens = sum(e["tokens"] for e in record["sections"].values()) + sum(
        e["tokens"] for e in record["symbols"].values()
    )
    if entries_tokens != tokens:
        raise ValueError("tokens do not match entries")
    if not isinstance(record["citations"], list) or any(
        not isinstance(c, str) for c in record["citations"]
    ):
        raise ValueError("citations must be a list of strings")
    _canonical(record["freshness"])
    for field in ("query_hash", "params_hash"):
        if not isinstance(record[field], str):
            raise ValueError(f"{field} must be a string")  # noqa: TRY004
    _canonical(record["contract_version"])
    _canonical(record["config_version"])
    _canonical(record.get("token_budget"))


def _scope_names_filter(value, field: str):
    if value is None:
        return None
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise TypeError(f"{field} must be a list of names or None")
    names = list(value)
    if any(not isinstance(name, str) for name in names):
        raise TypeError(f"{field} names must be strings")
    return names


def get_context(
    context_id,
    expected_scope,
    *,
    sections=None,
    symbols=None,
    max_tokens=None,
    now=None,
) -> dict:
    """Read and filter stored context only. Never generates or calls models.

    ``max_tokens`` here is the entry-selection budget: complete stored entries
    are included while their summed token estimate fits, and any omitted entry
    is reported in ``omitted`` / ``omitted_sections`` / ``omitted_symbols``
    (never partially included). Serialized response budgets must be at least
    ``MIN_RESPONSE_TOKENS``: the response layer enforces the whole serialized
    envelope with :func:`format_miss_response` for misses and rejects a
    non-integer or below-minimum requested budget explicitly with ``ValueError``
    rather than answering over budget.
    """
    with _io_lock():
        if not isinstance(context_id, str) or not _CONTEXT_ID_RE.match(context_id):
            return _miss("UNKNOWN_CONTEXT", context_id)
        path = _entry_path(context_id)
        if not os.path.isfile(path):
            _opportunistic_purge_unlocked(_as_timestamp(now))
            return _miss("UNKNOWN_CONTEXT", context_id)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = fh.read()
        except OSError as exc:
            _count_fs_error(exc)
            return _miss(
                "UNKNOWN_CONTEXT",
                context_id,
                foundation="No se pudo leer la entrada de caché (error de permisos o E/S).",
            )
        try:
            record = json.loads(raw)
        except (ValueError, TypeError):
            _inc("corrupt")
            return _miss("CORRUPT_ENTRY", context_id)
        try:
            _validate_record(record, context_id)
        except (ValueError, TypeError, KeyError):
            _inc("corrupt")
            return _miss("CORRUPT_ENTRY", context_id)

        stored_fingerprint = record.get("cache_dir_fingerprint")
        if not isinstance(stored_fingerprint, dict):
            return _miss(
                "CORRUPT_ENTRY",
                context_id,
                foundation="La entrada no contiene una huella verificable del directorio de caché.",
            )
        current_fingerprint = _cache_dir_fingerprint(cache_dir())
        if current_fingerprint is None:
            return _miss(
                "SCOPE_UNPROVEN",
                context_id,
                foundation="No se pudo comprobar la huella del directorio de caché.",
            )
        if stored_fingerprint != current_fingerprint:
            return _miss(
                "SCOPE_MISMATCH",
                context_id,
                foundation="La huella del directorio de caché cambió respecto a la entrada guardada.",
            )

        now_ts = _as_timestamp(now)
        if now_ts >= float(record["expires_at"]):
            try:
                os.unlink(path)
                _inc("evicted")
            except FileNotFoundError:
                pass
            except OSError as exc:
                _count_fs_error(exc)
            _opportunistic_purge_unlocked(now_ts, exclude=context_id)
            return _miss("EXPIRED", context_id)

        expected_indexes = expected_scope.get("indexes") if isinstance(expected_scope, dict) else None
        if isinstance(expected_indexes, dict):
            if not _all_indexes_ok(record["indexes"]) or not _all_indexes_ok(expected_indexes):
                incomplete = _incomplete_index_names(record["indexes"]) + _incomplete_index_names(
                    expected_indexes
                )
                return _miss("INDEX_INCOMPLETE", context_id, missing=incomplete)
            if _index_versions(record["indexes"]) != _index_versions(expected_indexes):
                changed = []
                for name in record["indexes"]:
                    if name not in expected_indexes or _index_versions(
                        record["indexes"]
                    )[name] != _index_versions(expected_indexes).get(name):
                        changed.append(name)
                for name in expected_indexes:
                    if name not in record["indexes"]:
                        changed.append(name)
                return _miss("INDEX_CHANGED", context_id, missing=changed)

        try:
            validate_scope(expected_scope)
        except (ValueError, TypeError):
            return _miss("SCOPE_UNPROVEN", context_id)

        stored_scope = record["scope"]
        if stored_scope["layer"] != expected_scope["layer"]:
            return _miss("SCOPE_MISMATCH", context_id)
        if _canonical(expected_scope["config"]) != _canonical(record["config"]) or _canonical(
            expected_scope["embeddings"]
        ) != _canonical(record["embeddings"]):
            return _miss("CONFIG_CHANGED", context_id)

        if expected_scope["layer"] == "local":
            if _canonical(expected_scope["memory"]) != _canonical(stored_scope["memory"]):
                return _miss("MEMORY_CHANGED", context_id)
            for field in (
                "user",
                "worktree_root",
                "gitdir",
                "branch",
                "dirty",
                "permissions",
            ):
                if _canonical(expected_scope[field]) != _canonical(stored_scope[field]):
                    return _miss("SCOPE_MISMATCH", context_id)
        else:
            for field in ("user", "repo_id", "permissions"):
                if _canonical(expected_scope[field]) != _canonical(stored_scope[field]):
                    return _miss("SCOPE_MISMATCH", context_id)
            if _sha256(_canonical(sorted(expected_scope["authorized_worktrees"]))) != _sha256(
                _canonical(sorted(stored_scope["authorized_worktrees"]))
            ):
                return _miss("SCOPE_MISMATCH", context_id)

        try:
            expected_fp = scope_fingerprint(expected_scope)
        except (ValueError, TypeError):
            return _miss("SCOPE_UNPROVEN", context_id)
        if expected_fp != record["scope_fingerprint"]:
            return _miss("SCOPE_MISMATCH", context_id)

        try:
            req_sections = _scope_names_filter(sections, "sections")
            req_symbols = _scope_names_filter(symbols, "symbols")
            budget = None if max_tokens is None else max(0, int(max_tokens))
        except (TypeError, ValueError):
            return _miss("MISSING_SECTION", context_id)

        stored_sections = record["sections"]
        stored_symbols = record["symbols"]
        if req_sections is not None:
            missing_sections = [name for name in req_sections if name not in stored_sections]
            if missing_sections:
                return _miss("MISSING_SECTION", context_id, missing=missing_sections)
            wanted_sections = set(req_sections)
            selected_sections = [
                (name, entry)
                for name, entry in stored_sections.items()
                if name in wanted_sections
            ]
        else:
            selected_sections = list(stored_sections.items())

        if req_symbols is not None:
            missing_symbols = [name for name in req_symbols if name not in stored_symbols]
            if missing_symbols:
                return _miss("MISSING_SYMBOL", context_id, missing=missing_symbols)
            wanted_symbols = set(req_symbols)
            selected_symbols = [
                (name, entry)
                for name, entry in stored_symbols.items()
                if name in wanted_symbols
            ]
        else:
            selected_symbols = list(stored_symbols.items())

        flattened = [("section", name, entry) for name, entry in selected_sections] + [
            ("symbol", name, entry) for name, entry in selected_symbols
        ]
        included_sections = {}
        included_symbols = {}
        omitted = []
        omitted_sections = []
        omitted_symbols = []
        used = 0
        for kind, name, entry in flattened:
            cost = entry["tokens"]
            if budget is None or used + cost <= budget:
                if kind == "section":
                    included_sections[name] = entry
                else:
                    included_symbols[name] = entry
                used += cost
            else:
                omitted.append(name)
                if kind == "section":
                    omitted_sections.append(name)
                else:
                    omitted_symbols.append(name)
        if budget is not None and flattened and not included_sections and not included_symbols:
            return _miss(
                "BUDGET_TOO_SMALL",
                context_id,
                missing=[name for _, name, _ in flattened],
            )

        content = "\n\n".join(
            [entry["content"] for entry in included_sections.values()]
            + [entry["content"] for entry in included_symbols.values()]
        )
        citations = []
        seen_citations = set()
        for citation in list(record["citations"]) + [
            c
            for entry in list(included_sections.values()) + list(included_symbols.values())
            for c in entry["citations"]
        ]:
            if citation not in seen_citations:
                seen_citations.add(citation)
                citations.append(citation)

        _inc("hit")
        return {
            "status": "hit",
            "context_id": context_id,
            "sections": included_sections,
            "symbols": included_symbols,
            "content": content,
            "citations": citations,
            "tokens": used,
            "truncated": bool(omitted),
            "omitted": omitted,
            "omitted_sections": omitted_sections,
            "omitted_symbols": omitted_symbols,
            "freshness": record["freshness"],
        }


def context_scope_hint(context_id) -> dict | None:
    """Read only the stored scope metadata needed to rebuild the expected scope.

    Returns ``None`` for an invalid or missing id. Never returns section/symbol
    content and never creates, evicts or rewrites entries. A present but
    unreadable/corrupt file reports ``found=True, readable=False`` so the caller
    can let ``get_context`` emit the proper CACHE_MISS reason without generating
    any work.
    """
    if not isinstance(context_id, str) or not _CONTEXT_ID_RE.match(context_id):
        return None
    path = _entry_path(context_id)
    if not os.path.isfile(path):
        return None
    with _io_lock():
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = fh.read()
        except OSError:
            return {"found": True, "readable": False, "projects": [], "layer": None}
    try:
        record = json.loads(raw)
        _validate_record(record, context_id)
    except (ValueError, TypeError, KeyError):
        return {"found": True, "readable": False, "projects": [], "layer": None}
    scope = record["scope"]
    projects = sorted(
        name for name in (scope.get("indexes") or {}) if isinstance(name, str)
    )
    return {
        "found": True,
        "readable": True,
        "projects": projects,
        "layer": scope.get("layer"),
    }


def invalidate_context(context_id) -> bool:
    """Delete one cache entry. Returns True if it existed and was removed."""
    if not isinstance(context_id, str) or not _CONTEXT_ID_RE.match(context_id):
        return False
    with _io_lock():
        path = _entry_path(context_id)
        try:
            os.unlink(path)
        except FileNotFoundError:
            return False
        except OSError as exc:
            _count_fs_error(exc)
            return False
        _inc("invalidated")
        return True


def purge_expired(now=None) -> int:
    """Remove expired context entries opportunistically. Returns removed count."""
    ts = _as_timestamp(now)
    with _io_lock():
        return _purge_expired_unlocked(ts)


def invalidate_all(reason: str | None = None) -> int:
    """Best-effort removal of every stored context entry.

    Only removes ``ctx_*.json`` regular files inside the context cache
    directory; foreign files are left untouched. Missing/unreadable
    directories return 0 and never raise. ``reason`` is accepted for
    call-site symmetry (logging belongs to the caller). Returns the count of
    removed entries and updates the ``invalidated`` counter.
    """
    directory = cache_dir()
    removed = 0
    with _io_lock():
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return 0
        for entry in entries:
            name = entry.name
            if not (name.startswith("ctx_") and name.endswith(".json")):
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            try:
                os.unlink(entry.path)
                _inc("invalidated")
                removed += 1
            except FileNotFoundError:
                pass
            except OSError as exc:
                _count_fs_error(exc)
    return removed
