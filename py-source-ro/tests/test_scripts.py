"""Tests for scripts/load_sqlite.py, scripts/compare_semantic.py and scripts/make_urls.py."""
from __future__ import annotations

import datetime as dt
import gzip
import os
import sys
from pathlib import Path
from unittest import mock

import pytest
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import compare_semantic as cs  # noqa: E402
import load_sqlite as ls  # noqa: E402
import make_urls as mu  # noqa: E402
from pysource_ro import create_app  # noqa: E402
from pysource_ro.tables import build_tables  # noqa: E402
from test_app import PROBLEMS, SOURCES, make_engine, text  # noqa: E402

LEGACY_TEMPLATE = ROOT.parent / "source_tree" / "templates" / "source_dir.mak"


# --- helpers ---------------------------------------------------------------------------------------------------

def esc(v):
    if v is None:
        return "\\N"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def tsv(rows, cols):
    return "".join("\t".join(esc(r[c]) for c in cols) + "\n" for r in rows)


@pytest.fixture()
def exported(tmp_path):
    """The fixture tree as mysql batch files, plus a node whose name needs every escape."""
    sources = list(SOURCES) + [dict(id=13, name="A\tB\nC\\D\r<&>", parent_id=10, order=7, problem_id=0,
                                    verified=True, author=7, time=dt.datetime(2020, 1, 2, 3, 4, 5))]
    sources[-1]["time"] = dt.datetime(2020, 1, 2, 3, 4, 5)
    with open(tmp_path / "sources.tsv", "w", encoding="utf-8", newline="") as fh:
        fh.write(tsv(sources, ls.SOURCE_COLS))
    with gzip.open(tmp_path / "problems.tsv.gz", "wt", encoding="utf-8", newline="") as fh:
        fh.write(tsv(PROBLEMS, ls.PROBLEM_COLS))
    return tmp_path, len(sources), len(PROBLEMS)


# --- load_sqlite -----------------------------------------------------------------------------------------------

def test_unescape():
    assert ls.unescape("\\N") is None
    assert ls.unescape("NULL") is None                  # what `mysql -B` really prints for NULL
    assert ls.unescape("NULLS") == "NULLS" and ls.unescape("null") == "null"
    assert ls.unescape("a\\tb\\nc\\\\d\\0e") == "a\tb\nc\\d\0e"
    assert ls.unescape("plain") == "plain"
    assert ls.unescape("\\\\N") == "\\N"          # an escaped backslash then N is the text \N, not NULL


def test_load_and_serve(exported):
    tmp, n_sources, n_problems = exported
    db = str(tmp / "real.db")
    assert ls.main(["--sources", str(tmp / "sources.tsv"), "--problems", str(tmp / "problems.tsv.gz"), "--out", db,
                    "--expect-sources", str(n_sources), "--expect-problems", str(n_problems)]) == 0
    app = create_app({"DB_URL": "sqlite:///" + db, "DB_SCHEMA": ""})
    client = app.test_client()
    page = text(client.get("/py-source/source/dir/11"))
    assert "Problem one" in page and "2 задач</b>" in page
    node = client.get("/py-source/source/get/13").get_json()
    assert node["name"] == "A\tB\nC\\D\r<&>"                   # every escape survived the round trip
    assert node["time"] == "2020-01-02 03:04:05"


def test_load_checks(exported, tmp_path):
    tmp, n_sources, n_problems = exported
    db = str(tmp / "x.db")
    args = ["--sources", str(tmp / "sources.tsv"), "--problems", str(tmp / "problems.tsv.gz"), "--out", db]
    assert ls.main(args + ["--expect-sources", "999"]) == 1                      # wrong expected count
    with pytest.raises(SystemExit):
        ls.main(args)                                                           # refuses to overwrite
    assert ls.main(args + ["--force"]) == 0
    (tmp / "bad.tsv").write_text("1\tonly two\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ls.main(["--sources", str(tmp / "bad.tsv"), "--problems", str(tmp / "problems.tsv.gz"),
                 "--out", str(tmp / "y.db")])


def test_load_handles_nulls_and_zero_dates(tmp_path):
    (tmp_path / "s.tsv").write_text("1\troot\t0\t0\t0\t1\t0\t0000-00-00 00:00:00\n"
                                    "2\t\\N\t1\t\\N\t\\N\t0\t5\t2020-01-01 00:00:00\n", encoding="utf-8")
    (tmp_path / "p.tsv").write_text("1\tn\tc\t\\N\t\t1.5\t1048576\t1\n", encoding="utf-8")
    db = str(tmp_path / "n.db")
    assert ls.main(["--sources", str(tmp_path / "s.tsv"), "--problems", str(tmp_path / "p.tsv"), "--out", db]) == 0
    app = create_app({"DB_URL": "sqlite:///" + db, "DB_SCHEMA": ""})
    root = app.test_client().get("/py-source/source/get/1").get_json()
    assert root["time"] is None                                                  # MySQL zero date -> NULL
    child = app.test_client().get("/py-source/source/get/2").get_json()
    assert child["name"] is None and child["order"] is None and child["verified"] is False


# --- compare_semantic: classification --------------------------------------------------------------------------

def j(obj):
    import json
    return 200, json.dumps(obj)


def test_classify_json():
    p = "/py-source/source/get/10/children"
    assert cs.classify(p, j({"a": [1, 2]}), j({"a": [1, 2]}))[0] == "SAME"
    assert cs.classify(p, j({"a": [1, 2]}), j({"a": [2, 1]}))[0] == "ORDER"
    verdict, notes = cs.classify(p, j({"a": [1, 2]}), j({"a": [1, 3]}))
    assert verdict == "DIFF" and "a" in notes[0]
    assert cs.classify(p, (200, "not json"), j({}))[0] == "ERROR"


def test_classify_status_and_accepted():
    p = "/py-source/source/dir/330"
    assert cs.classify(p, (404, "x"), (404, "y"))[0] == "SAME"
    assert cs.classify(p, (200, "<html>"), (500, "boom"))[0] == "DIFF"
    assert cs.classify(p + "?cnt=50", (200, "<html>"), (400, "Bad params"))[0] == "ACCEPTED"
    assert cs.classify(p + "?page=0", (200, "<html>"), (400, "Bad params"))[0] == "ACCEPTED"
    assert cs.classify(p + "?cnt=5", (200, "<html>"), (400, "Bad params"))[0] == "DIFF"      # not on the list
    assert cs.classify("/py-source/source/dir/99999", (200, "Error: boom"), (404, "nf"))[0] == "ACCEPTED"


def test_kind_of():
    assert cs.kind_of("/py-source/source/dir") == "dir"
    assert cs.kind_of("/py-source/source/dir/330?page=2&cnt=5") == "dir"
    assert cs.kind_of("/py-source/source/dir/21-10") == "dir"
    assert cs.kind_of("/py-source/problem/get/1/subject/html") == "fragment"
    assert cs.kind_of("/py-source/problem/get/1/subject") == "json"
    assert cs.kind_of("/py-source/source/get/all/source") == "json"
    assert cs.kind_of("/py-source/css/source_dir/main.css") == "raw"


# --- compare_semantic: facts from the real legacy template ----------------------------------------------------------

class P:
    """Problem row as the legacy template sees it. Production columns memorylimit, content and
    sample_tests_html are NOT NULL (sql/preflight.sql); the legacy template raises TypeError on a NULL
    memorylimit, so the fixture's defensive NULLs are replaced the way the database would."""

    def __init__(self, row):
        self.__dict__.update(row._mapping)
        self.memorylimit = self.memorylimit or 0
        self.sample_tests_html = self.sample_tests_html or ""

    def __hash__(self):
        return hash(self.id)

    def __eq__(self, other):
        return isinstance(other, P) and other.id == self.id


class L:
    """Legacy-shaped view of a Node: is_root(), get_path(), get_source_path(), hashable like an ORM object."""

    def __init__(self, node):
        self.n = node

    id = property(lambda s: s.n.id)
    name = property(lambda s: s.n.name)
    parent_id = property(lambda s: s.n.parent_id)
    parent = property(lambda s: L(s.n.parent) if s.n.parent is not None else None)

    def is_root(self):
        return self.n.is_top()

    def get_path(self):
        return [L(x) for x in self.n.path()]

    def __hash__(self):
        return hash(self.n.id)

    def __eq__(self, other):
        return isinstance(other, L) and other.n.id == self.n.id


def legacy_html(captured: dict) -> str:
    from mako.template import Template
    c = captured
    problems = [P(r) for r in c["problems"]]
    ctx = dict(
        source=L(c["source"]), source_path=[L(x) for x in c["source_path"]],
        source_children=[L(x) for x in c["source_children"]],
        subject=L(c["subject"]), subject_path=[L(x) for x in c["subject_path"]],
        subject_children=[L(x) for x in c["subject_children"]],
        sources_cnt={L(_node(c, k)): v for k, v in c["sources_cnt"].items()},
        problems=problems, problems_cnt=c["problems_cnt"],
        problems_subjects={p: [L(n) for n in c["problems_subjects"][p.id]] for p in problems},
        problems_sources={p: [L(n) for n in c["problems_sources"][p.id]] for p in problems},
        cur_page=c["cur_page"], page_size=c["page_size"], page_list=c["page_list"], contest_add=None)
    # pyramid_mako escapes by default; the template uses `| n` exactly where it wants raw output
    return Template(filename=str(LEGACY_TEMPLATE), default_filters=["h"], input_encoding="utf-8").render(**ctx)


def _node(captured, node_id):
    return captured["_snapshot"].get(node_id)


@pytest.fixture()
def served(tmp_path):
    engine = make_engine()
    tables = build_tables("moodle")
    tables.metadata.create_all(engine)
    with engine.connect() as conn:
        conn.execute(insert(tables.sources), SOURCES)
        conn.execute(insert(tables.problems), PROBLEMS)
    app = create_app({}, engine=engine)
    return app, engine, tables


def render_both(app, path):
    """Return (html of pysource_ro, html of the legacy Mako template fed with the same data)."""
    import pysource_ro.views as views
    captured = {}
    real = views.render_template

    def spy(name, **kw):
        if name == "source_dir.html":
            captured.update(kw)
            captured["_snapshot"] = app.extensions["pysource"]["cache"].get()
        return real(name, **kw)

    with mock.patch.object(views, "render_template", spy):
        new_html = text(app.test_client().get(path))
    return new_html, legacy_html(captured)


@pytest.mark.skipif(not LEGACY_TEMPLATE.exists(), reason="legacy template not next to this folder")
@pytest.mark.parametrize("path", [
    "/py-source/source/dir/11",
    "/py-source/source/dir/10",
    "/py-source/source/dir/10-21",
    "/py-source/source/dir/2-3",
    "/py-source/source/dir/10?cnt=1&page=2",
    "/py-source/source/dir/21?cnt=2",
])
def test_facts_equal_for_legacy_markup_and_new_markup(served, path):
    new_html, old_html = render_both(served[0], path)
    new_facts, old_facts = cs.dir_facts(new_html), cs.dir_facts(old_html)
    assert old_facts["count"] is not None and old_facts["dirs"] and old_facts["problems"]   # parser really found things
    assert cs.diff_facts(old_facts, new_facts) == []
    assert cs.classify(path, (200, old_html), (200, new_html))[0] == "SAME"


@pytest.mark.skipif(not LEGACY_TEMPLATE.exists(), reason="legacy template not next to this folder")
def test_facts_notice_real_differences(served):
    new_html, old_html = render_both(served[0], "/py-source/source/dir/10")
    # a problem missing, a changed directory count, a changed statement
    assert cs.classify("/py-source/source/dir/10", (200, old_html), (200, new_html.replace("Problem two", "Problem 2")))[0] == "DIFF"
    assert cs.classify("/py-source/source/dir/10", (200, old_html), (200, new_html.replace("(2 задач)", "(3 задач)")))[0] == "DIFF"
    assert cs.classify("/py-source/source/dir/10", (200, old_html), (200, new_html.replace("<p>ONE</p>", "<p>ONE!</p>")))[0] == "DIFF"
    assert cs.classify("/py-source/source/dir/10", (200, old_html), (200, new_html.replace("3 задач</b>", "4 задач</b>")))[0] == "DIFF"


@pytest.mark.skipif(not LEGACY_TEMPLATE.exists(), reason="legacy template not next to this folder")
def test_legacy_escaping_of_names_is_visible(served):
    app, engine, tables = served
    with engine.connect() as conn:
        conn.execute(insert(tables.sources), [dict(id=12, name="<b>x</b> & y", parent_id=10, order=5, problem_id=0,
                                                   verified=True, author=7, time=dt.datetime(2020, 1, 1))])
    new_html, old_html = render_both(app, "/py-source/source/dir/10")
    assert cs.diff_facts(cs.dir_facts(old_html), cs.dir_facts(new_html)) == []
    # if the legacy side did NOT escape, the extractor reports it instead of hiding it
    unescaped = old_html.replace("&lt;b&gt;x&lt;/b&gt; &amp; y", "<b>x</b> & y")
    facts = cs.dir_facts(unescaped)
    assert any("<b>" in n for n in facts["raw_markup_names"])


# --- compare_paths / make_urls end to end ---------------------------------------------------------------------------

def test_compare_paths_in_process(served):
    app = served[0]
    client = app.test_client()

    def fetch(path):
        r = client.get(path)
        return r.status_code, r.get_data(as_text=True)

    paths = ["/py-source/source/dir/11", "/py-source/source/get/10", "/py-source/problem/get/1/subject/html",
             "/py-source/source/dir/10?cnt=1&page=2", "/py-source/source/dir/999"]
    results = cs.compare_paths(paths, fetch, fetch)
    assert {r["verdict"] for r in results} == {"SAME"}

    def altered(path):
        status, body = fetch(path)
        return status, body.replace("Problem two", "Problem 2")

    results = cs.compare_paths(paths, altered, fetch)
    assert [r["verdict"] for r in results].count("DIFF") >= 1

    def broken(path):
        raise cs.FetchError("legacy down")

    assert {r["verdict"] for r in cs.compare_paths(paths[:1], broken, fetch)} == {"ERROR"}


def test_make_urls_and_run_them(exported):
    tmp, _, _ = exported
    db = str(tmp / "real.db")
    ls.main(["--sources", str(tmp / "sources.tsv"), "--problems", str(tmp / "problems.tsv.gz"), "--out", db])
    urls = mu.build(mu.load(db), pairs=10, ids=5, seed=1)
    assert len(urls) == len(set(urls)) and urls[0] == "/py-source/source/dir"
    assert "/py-source/source/dir/2" in urls and "/py-source/source/dir/3-2" in urls
    assert "/py-source/source/get/all/subject" in urls
    assert any(u.endswith("?cnt=50") for u in urls) and any(u.endswith("?page=0") for u in urls)
    assert "/py-source/source/dir/13" in urls                       # the directory with markup characters in its name
    app = create_app({"DB_URL": "sqlite:///" + db, "DB_SCHEMA": ""})
    client = app.test_client()

    def fetch(path):
        r = client.get(path)
        return r.status_code, r.get_data(as_text=True)

    results = cs.compare_paths(urls, fetch, fetch)
    assert {r["verdict"] for r in results} == {"SAME"}              # app against itself: every URL parses and matches


def test_read_paths_rejects_relative():
    import io
    assert cs.read_paths(io.StringIO("# c\n\n/a\n/b?x=1\n")) == ["/a", "/b?x=1"]
    with pytest.raises(SystemExit):
        cs.read_paths(io.StringIO("py-source/x\n"))


def test_cli_over_http(exported, tmp_path, capsys):
    """The real urllib path: a local server, redirects, and the command line entry point."""
    import threading
    from werkzeug.serving import make_server

    tmp, _, _ = exported
    db = str(tmp / "real.db")
    ls.main(["--sources", str(tmp / "sources.tsv"), "--problems", str(tmp / "problems.tsv.gz"), "--out", db])
    app = create_app({"DB_URL": "sqlite:///" + db, "DB_SCHEMA": ""})
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = "http://127.0.0.1:%d" % server.server_port
        paths = tmp_path / "urls.txt"
        paths.write_text("\n".join(mu.build(mu.load(db), pairs=5, ids=3, seed=2)) + "\n", encoding="utf-8")
        report = tmp_path / "diffs.jsonl"
        rc = cs.main(["--legacy", base, "--new", base, "--paths", str(paths), "--delay", "0",
                      "--report", str(report)])
        out = capsys.readouterr().out
        assert rc == 0 and "SAME=" in out and not report.read_text()
        # an unreachable legacy side is an ERROR, not a crash
        rc = cs.main(["--legacy", "http://127.0.0.1:9", "--new", base, "--paths", str(paths), "--delay", "0",
                      "--timeout", "1", "--retry-wait", "0"])
        assert rc == 1
    finally:
        server.shutdown()


def test_mysql_batch_null_text_becomes_null(tmp_path):
    """mysql -B prints NULL as the word NULL; it used to be loaded as that word and shown on the pages."""
    (tmp_path / "s.tsv").write_text("1\troot\t0\t0\t0\t1\t0\t2020-01-01 00:00:00\n", encoding="utf-8")
    (tmp_path / "p.tsv").write_text("1\tn\t<p>c</p>\tNULL\t\t1.5\t1048576\t1\n", encoding="utf-8")
    nulls = {}
    ls.load(str(tmp_path / "s.tsv"), str(tmp_path / "p.tsv"), str(tmp_path / "n.db"), nulls=nulls)
    assert nulls == {"mdl_problems.description": 1}
    import sqlite3
    assert sqlite3.connect(str(tmp_path / "n.db")).execute("select description from mdl_problems").fetchone() == (None,)


def test_problem_subjects_listed_in_id_order_like_legacy():
    from collections import namedtuple
    R = namedtuple("R", "id name parent_id order problem_id verified author time")
    from pysource_ro.tree import Snapshot
    snap = Snapshot([R(16372, "a", 1, 0, 691, True, 0, None), R(5586, "b", 1, 1000, 691, True, 0, None)])
    assert [n.id for n in snap.by_problem[691]] == [5586, 16372]    # legacy showed 5586 first although its order is 1000
