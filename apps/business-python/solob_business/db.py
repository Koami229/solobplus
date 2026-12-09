"""One transaction per business action. A denial rolls back, then its audit row is committed."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from decimal import Decimal

from psycopg.rows import dict_row
from psycopg.types.json import Json, set_json_loads
from psycopg_pool import ConnectionPool, PoolTimeout

from .errors import AppError, Denied
from .ids import new_id


def _jsonable(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def convert_row(row):
    if row is None:
        return None
    return {k: _jsonable(v) for k, v in row.items()}


def _prepare(conn):
    set_json_loads(json.loads, conn)


class Db:
    def __init__(self, url: str):
        import os
        self.pool = ConnectionPool(
            url,
            min_size=1,
            max_size=int(os.environ.get("DB_POOL_MAX", "10")),
            kwargs={"row_factory": dict_row},
            configure=_prepare,
            open=True,
        )

    def close(self):
        self.pool.close()

    def tx(self, fn):
        try:
            conn_cm = self.pool.connection()
        except (PoolTimeout, Exception) as e:
            if isinstance(e, (PoolTimeout, OSError)):
                raise AppError(503, "DATABASE_UNAVAILABLE", "Business database is unavailable.") from e
            raise
        try:
            conn = conn_cm.__enter__()
        except Exception as e:
            raise AppError(503, "DATABASE_UNAVAILABLE", "Business database is unavailable.") from e
        try:
            try:
                result = fn(conn)
                conn.commit()
                return result
            except Denied as denied:
                conn.rollback()
                audit(conn, denied.actor, denied.action, denied.target_type, denied.target_id, "DENIED", denied.meta)
                conn.commit()
                raise
            except Exception:
                conn.rollback()
                raise
        finally:
            conn_cm.__exit__(None, None, None)


def exec_(conn, sql, *args):
    return conn.execute(sql, args).rowcount


def rows(conn, sql, *args):
    return [convert_row(r) for r in conn.execute(sql, args).fetchall()]


def one(conn, sql, *args):
    found = rows(conn, sql, *args)
    return found[0] if found else None


def audit(conn, actor, action, target_type, target_id, status, meta):
    exec_(
        conn,
        """INSERT INTO audit_events (id,actor_user_id,actor_role,pillar,action,target_type,target_id,status,redacted_metadata_json)
           VALUES (%s,%s,%s,'business',%s,%s,%s,%s,%s::jsonb)""",
        new_id("aud"), actor.id, actor.role, action, target_type, target_id, status, Json(meta or {}),
    )


def notify(conn, user_id, category, title, message):
    exec_(
        conn,
        "INSERT INTO notifications (id,user_id,category,title,message,link_path) VALUES (%s,%s,%s,%s,%s,'/business')",
        new_id("ntf"), user_id, category, title, message,
    )
