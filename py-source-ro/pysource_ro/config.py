"""Settings come from environment variables only."""
from __future__ import annotations

import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class Config:
    # mysql+pymysql://pysource_ro:<password>@<host>/moodle?charset=utf8mb4
    DB_URL = os.environ.get("DB_URL", "")
    # Schema (database) that holds the mdl_* tables.
    DB_SCHEMA = os.environ.get("DB_SCHEMA", "moodle")
    # How long the in-memory tree is trusted before a refresh is attempted.
    TREE_TTL_SECONDS = _int("TREE_TTL_SECONDS", 60)
    # Largest page size accepted by source/dir. nginx rejects bigger values too.
    MAX_PAGE_SIZE = _int("MAX_PAGE_SIZE", 20)
    DEFAULT_PAGE_SIZE = _int("DEFAULT_PAGE_SIZE", 5)
    # Browser/nginx cache lifetimes (seconds).
    DIR_MAX_AGE = _int("DIR_MAX_AGE", 300)
    JSON_MAX_AGE = _int("JSON_MAX_AGE", 60)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "info").upper()
