"""Tiny PostgreSQL helper for workers.

Workers call `PgWriter.upsert()` per processed item, so each successful
collection is durably persisted at collection time. Connections are pooled
and kept open for the worker's lifetime to avoid per-job connect overhead.
"""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Optional

import psycopg
from psycopg_pool import ConnectionPool


log = logging.getLogger(__name__)


def _dsn_from_env() -> str:
    dsn = os.getenv("PG_DSN")
    if dsn:
        return dsn
    host = os.getenv("PG_HOST", "localhost")
    port = os.getenv("PG_PORT", "5432")
    user = os.getenv("PG_USER", "postgres")
    pwd = os.getenv("PG_PASSWORD", "postgres")
    db = os.getenv("PG_DB", "news")
    return f"postgresql://{user}:{pwd}@{host}:{port}/{db}"


class PgWriter:
    def __init__(self, dsn: Optional[str] = None, min_size: int = 1, max_size: int = 4) -> None:
        self.dsn = dsn or _dsn_from_env()
        self.pool = ConnectionPool(self.dsn, min_size=min_size, max_size=max_size, open=True)

    @contextmanager
    def cursor(self) -> Iterator[psycopg.Cursor]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                yield cur

    def execute(self, sql: str, params: Optional[tuple[Any, ...]] = None) -> None:
        with self.cursor() as cur:
            cur.execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[tuple[Any, ...]]) -> None:
        with self.cursor() as cur:
            cur.executemany(sql, rows)

    def close(self) -> None:
        try:
            self.pool.close()
        except Exception:
            log.exception("error closing pg pool")
