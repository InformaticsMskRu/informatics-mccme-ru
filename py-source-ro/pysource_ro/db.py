"""Engine factory.

AUTOCOMMIT on purpose: the server default is REPEATABLE-READ, and a long lived transaction would keep an old
snapshot. Every statement here is a single read, so each one should see current data and release at once.
There is no global Session.

Pool size: each gunicorn worker has its own pool, and the account allows 8 connections in all
(sql/pysource_ro.sql). 2 workers x 3 = 6, leaving room for a diagnostic session; a busy request waits for a
connection instead of being refused by the server (error 1226).
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


def make_engine(url: str) -> Engine:
    if not url:
        raise RuntimeError("DB_URL is not set")
    kwargs = {"isolation_level": "AUTOCOMMIT"}
    if not url.startswith("sqlite"):
        kwargs.update(pool_pre_ping=True, pool_recycle=1800, pool_size=3, max_overflow=0, pool_timeout=10)
    return create_engine(url, **kwargs)
