"""Table definitions (SQLAlchemy Core, read only).

Only the columns this service reads are declared. In particular mdl_user is not declared at all.
"""
from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, MetaData, Table, Text


class Tables(NamedTuple):
    metadata: MetaData
    sources: Table
    problems: Table


def build_tables(schema: str | None = "moodle") -> Tables:
    md = MetaData(schema=schema or None)  # empty string: no schema prefix (SQLite copy of the tables)
    sources = Table(
        "mdl_sources", md,
        Column("id", Integer, primary_key=True),
        Column("name", Text),
        Column("parent_id", Integer),
        Column("order", Integer),
        Column("problem_id", Integer),
        Column("verified", Boolean),
        Column("author", Integer),
        Column("time", DateTime),
    )
    problems = Table(
        "mdl_problems", md,
        Column("id", Integer, primary_key=True),
        Column("name", Text),
        Column("content", Text),
        Column("description", Text),
        Column("sample_tests_html", Text),
        Column("timelimit", Float),
        Column("memorylimit", Integer),
        Column("show_limits", Boolean),
    )
    return Tables(md, sources, problems)
