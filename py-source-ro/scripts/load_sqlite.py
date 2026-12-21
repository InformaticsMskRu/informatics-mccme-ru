#!/usr/bin/env python3
"""Load the two exported tables into a SQLite file.

Input: `mysql -N -B` output (tab separated, no header, backslash escapes), optionally .gz. NULL is the text `NULL`
(mysql batch mode; `\\N` is the SELECT INTO OUTFILE spelling and is accepted too). Both spellings are turned into SQL NULL,
so a real text value exactly "NULL" would be lost: the per-column NULL counts are printed so they can be checked
against the database.
  sources:  id, name, parent_id, order, problem_id, verified, author, time
  problems: id, name, content, description, sample_tests_html, timelimit, memorylimit, show_limits
The table definitions come from pysource_ro.tables, so the file matches what the app queries.
Run the app on it with:  DB_URL=sqlite:///<out> DB_SCHEMA= gunicorn ... (empty DB_SCHEMA = no schema prefix).

usage: load_sqlite.py --sources sources.tsv.gz --problems problems.tsv.gz --out real.db
                      [--expect-sources N] [--expect-problems N] [--force]
Exit code 0 only if every line parsed and the optional expected counts match.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import os
import sys
from typing import Callable, Iterator, List, Optional, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from sqlalchemy import create_engine, insert  # noqa: E402

from pysource_ro.tables import build_tables  # noqa: E402

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "b": "\b", "Z": "\x1a"}


NULL_TOKENS = ("NULL", "\\N")


def unescape(field: str) -> Optional[str]:
    """Undo mysql batch-mode escaping. A field that is exactly NULL (or \\N) is SQL NULL."""
    if field in NULL_TOKENS:
        return None
    if "\\" not in field:
        return field
    out: List[str] = []
    i = 0
    while i < len(field):
        ch = field[i]
        if ch == "\\" and i + 1 < len(field):
            nxt = field[i + 1]
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def read_rows(path: str, ncols: int) -> Iterator[List[Optional[str]]]:
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="\n") as fh:  # '\r' inside data must survive
        for lineno, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != ncols:
                raise ValueError("%s line %d: expected %d fields, got %d" % (path, lineno, ncols, len(fields)))
            yield [unescape(f) for f in fields]


def _int(v: Optional[str]) -> Optional[int]:
    return None if v is None else int(v)


def _float(v: Optional[str]) -> Optional[float]:
    return None if v is None else float(v)


def _bool(v: Optional[str]) -> Optional[bool]:
    return None if v is None else bool(int(v))


def _datetime(v: Optional[str]) -> Optional[dt.datetime]:
    if v is None or v.startswith("0000-00-00"):
        return None  # MySQL zero date
    return dt.datetime.strptime(v, "%Y-%m-%d %H:%M:%S")


def convert(row: Sequence[Optional[str]], casts: Sequence[Callable], names: Sequence[str]) -> dict:
    return {n: c(v) for n, c, v in zip(names, casts, row)}


SOURCE_COLS = ["id", "name", "parent_id", "order", "problem_id", "verified", "author", "time"]
SOURCE_CASTS = [_int, lambda v: v, _int, _int, _int, _bool, _int, _datetime]
PROBLEM_COLS = ["id", "name", "content", "description", "sample_tests_html", "timelimit", "memorylimit", "show_limits"]
PROBLEM_CASTS = [_int, lambda v: v, lambda v: v, lambda v: v, lambda v: v, _float, _int, _bool]


def load(sources_path: str, problems_path: str, out: str, force: bool = False, nulls: Optional[dict] = None) -> tuple:
    if os.path.exists(out):
        if not force:
            raise SystemExit("%s exists (use --force to replace it)" % out)
        os.remove(out)
    tables = build_tables(None)
    engine = create_engine("sqlite:///" + out)
    tables.metadata.create_all(engine)
    counts = []
    with engine.begin() as conn:
        for path, table, cols, casts in (
            (sources_path, tables.sources, SOURCE_COLS, SOURCE_CASTS),
            (problems_path, tables.problems, PROBLEM_COLS, PROBLEM_CASTS),
        ):
            batch, total = [], 0
            for row in read_rows(path, len(cols)):
                if nulls is not None:
                    for name, value in zip(cols, row):
                        if value is None:
                            key = "%s.%s" % (table.name, name)
                            nulls[key] = nulls.get(key, 0) + 1
                batch.append(convert(row, casts, cols))
                if len(batch) >= 2000:
                    conn.execute(insert(table), batch)
                    total += len(batch)
                    batch = []
            if batch:
                conn.execute(insert(table), batch)
                total += len(batch)
            counts.append(total)
    engine.dispose()
    return tuple(counts)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--problems", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--expect-sources", type=int)
    ap.add_argument("--expect-problems", type=int)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    nulls: dict = {}
    n_sources, n_problems = load(args.sources, args.problems, args.out, args.force, nulls)
    print("loaded %d sources, %d problems into %s" % (n_sources, n_problems, args.out))
    print("NULL fields per column: %s" % (", ".join("%s=%d" % kv for kv in sorted(nulls.items())) or "none"))
    ok = True
    for label, got, want in (("sources", n_sources, args.expect_sources), ("problems", n_problems, args.expect_problems)):
        if want is not None and got != want:
            print("MISMATCH: %s loaded %d, expected %d" % (label, got, want), file=sys.stderr)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
