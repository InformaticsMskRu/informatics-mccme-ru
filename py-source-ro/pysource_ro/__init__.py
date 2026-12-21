"""Read-only port of the public part of the legacy /py-source (source_tree) app."""
from __future__ import annotations

import logging
from typing import Optional

from flask import Flask
from sqlalchemy.engine import Engine

from .config import Config
from .db import make_engine
from .tables import build_tables
from .tree import TreeCache, load_snapshot
from .views import bp


def create_app(config: Optional[dict] = None, engine: Optional[Engine] = None) -> Flask:
    """`config` overrides Config values (tests). `engine` lets tests pass their own engine."""
    cfg = {k: getattr(Config, k) for k in dir(Config) if k.isupper()}
    cfg.update(config or {})

    logging.basicConfig(level=getattr(logging, str(cfg["LOG_LEVEL"]), logging.INFO),
                        format="[%(asctime)s] %(levelname)s %(name)s: %(message)s")

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1024  # GET only
    tables = build_tables(cfg["DB_SCHEMA"])
    engine = engine if engine is not None else make_engine(cfg["DB_URL"])
    cache = TreeCache(lambda: load_snapshot(engine, tables.sources, tables.problems), float(cfg["TREE_TTL_SECONDS"]))
    app.extensions["pysource"] = {"config": cfg, "engine": engine, "tables": tables, "cache": cache}
    app.register_blueprint(bp)
    return app
