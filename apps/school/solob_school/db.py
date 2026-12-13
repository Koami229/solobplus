"""Shared psycopg connection pools (one per URL and autocommit mode), opened lazily.
`connection()` keeps psycopg's transaction semantics: commit on success, rollback on exception,
then the connection goes back to the pool instead of being closed."""
from __future__ import annotations
import contextvars, os, threading
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from .errors import AppError

# The request actor. Teachers and admins are staff for the School policies (app.staff = on).
ACTOR = contextvars.ContextVar("school_actor", default=None)
_STAFF_ROLES = {"teacher", "admin", "operator", "reviewer"}

_pools: dict[tuple[str, bool], ConnectionPool] = {}
_lock = threading.Lock()

def pool(url: str, autocommit: bool = False) -> ConnectionPool:
    key = (url, autocommit)
    with _lock:
        p = _pools.get(key)
        if p is None:
            def _scope(conn):
                conn.execute("SET ROLE solob_app")
                conn.execute("SELECT set_config('app.staff', '0', false), set_config('app.org_id', '', false), set_config('app.user_id', '', false)")
                if not conn.autocommit:
                    conn.commit()
            p = ConnectionPool(url, min_size=int(os.environ.get("DB_POOL_MIN", "1")), max_size=int(os.environ.get("DB_POOL_MAX", "10")),
                               kwargs={"row_factory": dict_row, "autocommit": autocommit}, timeout=5.0, open=True,
                               configure=_scope, check=ConnectionPool.check_connection, name=f"school-{'ac' if autocommit else 'tx'}")
            _pools[key] = p
        return p

def _apply_actor(conn) -> None:
    actor = ACTOR.get()
    user_id = getattr(actor, "id", "") or ""
    staff = "on" if getattr(actor, "role", "") in _STAFF_ROLES else "off"
    conn.execute(
        "SELECT set_config('app.user_id', %s, false), set_config('app.staff', %s, false)",
        (user_id, staff),
    )


class _Conn:
    def __init__(self, url, autocommit): self._cm = pool(url, autocommit).connection()
    def __enter__(self):
        try:
            conn = self._cm.__enter__()
        except PoolTimeout:
            raise AppError(503, "DATABASE_UNAVAILABLE", "Database pool exhausted or unreachable.")
        _apply_actor(conn)
        return conn
    def __exit__(self, *exc): return self._cm.__exit__(*exc)

def connection(url: str, autocommit: bool = False) -> _Conn:
    if not url: raise AppError(503, "DATABASE_UNAVAILABLE", "School database is not configured.")
    return _Conn(url, autocommit)

def close_all() -> None:
    with _lock:
        for p in _pools.values(): p.close()
        _pools.clear()
