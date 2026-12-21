#!/usr/bin/env python3
"""Build the URL sample for compare_semantic.py from the SQLite copy made by load_sqlite.py.

usage: make_urls.py --db real.db [--pairs 100] [--ids 50] [--seed 1] > urls.txt
Add the most requested real URLs from the nginx logs separately (one path per line) and cat the files together.

The sample covers: the home page and both top nodes (the `_subject` top is /py-source/source/dir/330 on
production), every directory down to depth 3, random subject x source pairs, deep and last pages with several
page sizes, directories whose names contain < > &, directories holding leaves whose problem is missing, and
the JSON/HTML getters for random nodes and problems. It also adds a few requests that must be refused
(cnt above 20, page 0) to exercise the accepted differences.
"""
from __future__ import annotations

import argparse
import os
import random
import sqlite3
import sys
from collections import namedtuple
from typing import Iterable, List, Optional, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from pysource_ro.tree import Snapshot  # noqa: E402

Row = namedtuple("Row", "id name parent_id order problem_id verified author time")


def load(db: str) -> Snapshot:
    con = sqlite3.connect(db)
    rows = [Row(i, n, p, o, pr, bool(v) if v is not None else None, a, t) for i, n, p, o, pr, v, a, t in con.execute(
        'SELECT id, name, parent_id, "order", problem_id, verified, author, time FROM mdl_sources '
        'ORDER BY "order", name, id')]
    existing = [r[0] for r in con.execute("SELECT id FROM mdl_problems")]
    con.close()
    return Snapshot(rows, existing)


def dirs_to_depth(snap: Snapshot, top, depth: int) -> List:
    out, level = [], [top]
    for _ in range(depth):
        level = [c for n in level for c in snap.dir_children(n)]
        out += level
    return out


def build(snap: Snapshot, pairs: int, ids: int, seed: int) -> List[str]:
    rnd = random.Random(seed)
    subject, source = snap.top("_subject"), snap.top("_source")
    if subject is None or source is None:
        raise SystemExit("no _subject/_source top node in this database")
    urls: List[str] = ["/py-source/source/dir",
                       "/py-source/source/dir/%d" % subject.id,
                       "/py-source/source/dir/%d" % source.id,
                       "/py-source/source/dir/%d-%d" % (source.id, subject.id)]

    subj_dirs = dirs_to_depth(snap, subject, 3)
    src_dirs = dirs_to_depth(snap, source, 3)
    urls += ["/py-source/source/dir/%d" % n.id for n in subj_dirs + src_dirs]

    # random pairs; first the pairs that have an intersection are the interesting ones, so keep both kinds
    all_subj = snap.all_dirs(subject)
    all_src = snap.all_dirs(source)
    for _ in range(pairs):
        if all_subj and all_src:
            urls.append("/py-source/source/dir/%d-%d" % (rnd.choice(all_src).id, rnd.choice(all_subj).id))

    # paging: the 10 biggest directories, pages 1, 2 and the last, page sizes 5 and 20
    biggest = sorted(all_subj + all_src, key=lambda n: -len(snap.problems_under(n)))[:10]
    for n in biggest:
        total = len(snap.problems_under(n))
        for cnt in (5, 20):
            last = max(1, (total + cnt - 1) // cnt)
            for page in sorted({1, 2, last}):
                urls.append("/py-source/source/dir/%d?page=%d&cnt=%d" % (n.id, page, cnt))
    for cnt in (1, 2, 5, 10, 20):
        urls.append("/py-source/source/dir/%d-%d?cnt=%d" % (source.id, subject.id, cnt))

    # names with markup characters, and directories holding leaves of a missing problem
    odd = [n for n in snap.nodes.values() if n.problem_id == 0 and any(ch in (n.name or "") for ch in "<>&")]
    urls += ["/py-source/source/dir/%d" % n.id for n in odd]
    missing = [n for n in snap.nodes.values()
               if n.problem_id > 0 and not snap.problem_exists(n.problem_id) and n.parent is not None]
    urls += ["/py-source/source/dir/%d" % n.parent.id for n in missing]

    # getters
    urls += ["/py-source/source/get/all/subject", "/py-source/source/get/all/source"]
    for n in rnd.sample(list(snap.nodes.values()), min(ids, len(snap.nodes))):
        urls += ["/py-source/source/get/%d" % n.id, "/py-source/source/get/%d/children" % n.id]
    for pid in rnd.sample(sorted(snap.by_problem), min(ids, len(snap.by_problem))):
        for kind in ("subject", "source"):
            urls += ["/py-source/problem/get/%d/%s" % (pid, kind), "/py-source/problem/get/%d/%s/html" % (pid, kind)]

    # must be refused here (accepted differences)
    urls += ["/py-source/source/dir/%d?cnt=50" % subject.id, "/py-source/source/dir/%d?page=0" % subject.id]

    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--pairs", type=int, default=100)
    ap.add_argument("--ids", type=int, default=50)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)
    urls = build(load(args.db), args.pairs, args.ids, args.seed)
    print("\n".join(urls))
    print("%d urls" % len(urls), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
