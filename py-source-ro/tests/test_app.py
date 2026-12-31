"""Tests against an in-memory SQLite copy of the two tables.

Expected values were derived by hand from the legacy rules in source_tree/utils/source.py and
source_tree/view/source.py (see the comments next to each fixture group).
"""
from __future__ import annotations

import datetime as dt
import threading
import time

import pytest
from sqlalchemy import create_engine, delete, event, insert
from sqlalchemy.pool import StaticPool

from pysource_ro import create_app
from pysource_ro.tables import build_tables
from pysource_ro.tree import Snapshot, TreeCache

T = dt.datetime(2020, 1, 2, 3, 4, 5)


def make_engine():
    engine = create_engine("sqlite+pysqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False}, isolation_level="AUTOCOMMIT")

    @event.listens_for(engine, "connect")
    def _attach(dbapi_conn, _):
        dbapi_conn.execute("ATTACH DATABASE ':memory:' AS moodle")

    return engine


def src(id, name, parent, order=0, problem=0, verified=True):
    return dict(id=id, name=name, parent_id=parent, order=order, problem_id=problem,
                verified=verified, author=7, time=T)


# Tree (ids):  1 root
#   2 _subject
#     10 Math
#       11 Graphs        -> leaves 100 (problem 1), 101 (problem 2)
#       102 leaf         -> problem 3 (directly under Math)
#   3 _source
#     20 Olymp 2020
#       21 Round1        -> leaves 103 (p1), 104 (p2), 105 (p4, NOT verified)
SOURCES = [
    src(1, "root", 0),
    src(2, "_subject", 1), src(3, "_source", 1),
    src(10, "Math", 2, 1), src(11, "Graphs", 10, 1), src(102, "P3", 10, 2, 3),
    src(100, "P1", 11, 1, 1), src(101, "P2", 11, 2, 2),
    src(20, "Olymp 2020", 3, 1), src(21, "Round1", 20, 1),
    src(103, "P1", 21, 1, 1), src(104, "P2", 21, 2, 2), src(105, "P4", 21, 3, 4, verified=False),
]
PROBLEMS = [
    dict(id=1, name="Problem one", content="<p>ONE</p>", description=None, sample_tests_html="",
         timelimit=1.0, memorylimit=64 * 2**20, show_limits=True),
    dict(id=2, name="Problem two", content="<p>TWO</p>", description="<i>desc</i>", sample_tests_html="<pre>x</pre>",
         timelimit=2.0, memorylimit=128 * 2**20, show_limits=False),
    dict(id=3, name="Problem three", content="<p>THREE</p>", description=None, sample_tests_html=None,
         timelimit=1.5, memorylimit=None, show_limits=True),
    dict(id=4, name="Problem four", content="<p>FOUR</p>", description=None, sample_tests_html="",
         timelimit=1.0, memorylimit=1 << 26, show_limits=False),
]


@pytest.fixture()
def env():
    engine = make_engine()
    tables = build_tables("moodle")
    tables.metadata.create_all(engine)
    with engine.connect() as conn:
        conn.execute(insert(tables.sources), SOURCES)
        conn.execute(insert(tables.problems), PROBLEMS)
    app = create_app({"TREE_TTL_SECONDS": 60}, engine=engine)
    return app, engine, tables


@pytest.fixture()
def client(env):
    return env[0].test_client()


def text(resp):
    return resp.get_data(as_text=True)


# --- basics -----------------------------------------------------------------------------------------------

def test_healthz_does_not_need_db():
    app = create_app({"DB_URL": "sqlite:////nonexistent-dir/x.db"}, engine=create_engine("sqlite:////nonexistent-dir/x.db"))
    assert app.test_client().get("/py-source/healthz").status_code == 200


def test_db_down_gives_503():
    app = create_app({}, engine=create_engine("sqlite:////nonexistent-dir/x.db"))
    resp = app.test_client().get("/py-source/source/get/10")
    assert resp.status_code == 503


def test_static_assets_served(client):
    assert client.get("/py-source/css/source_dir/main.css").status_code == 200
    assert client.get("/py-source/js/jsrender.js").status_code == 200
    assert client.get("/py-source/js/source/dir/contest.js").status_code == 200


def test_dir_home_redirects_to_subject_root(client):
    resp = client.get("/py-source/source/dir")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/py-source/source/dir/2")


# --- the directory page -------------------------------------------------------------------------------------

def test_dir_subject_only(client):
    # source side is the top node -> problems are those of Graphs: {1, 2}
    resp = client.get("/py-source/source/dir/11")
    html = text(resp)
    assert resp.status_code == 200
    assert "2 задач" in html                                   # problems-cnt block
    assert "Problem one" in html and "Problem two" in html
    assert "Problem three" not in html
    assert "<p>ONE</p>" in html                                # statement HTML is output raw
    assert "<i>desc</i>" in html
    assert "64 megabytes" in html
    assert 'href="/py-source/source/dir/20"' in html           # source path link for problem 1 (Olymp 2020)
    assert "[<a class=\"subject-link\" href=\"/py-source/source/dir/11\">Graphs</a>]" in html
    # the unverified leaf (problem 4) must not be counted in the directory list on the right
    assert 'class="child-link">Olymp 2020</a>(2 задач)' in html
    assert resp.headers["Cache-Control"] == "public, max-age=300"


def test_dir_math_counts_subtree_and_direct_problems(client):
    html = text(client.get("/py-source/source/dir/10"))
    assert "3 задач" in html                                   # {1,2} via Graphs + {3} direct
    assert "Problem three" in html
    assert "(2 задач)" in html                                 # sources_cnt for the Graphs child
    assert "0 megabytes" in html                               # memorylimit None does not crash


def test_dir_intersection(client):
    # Math {1,2,3} & Round1 {1,2} (problem 4 is unverified) -> 2
    html = text(client.get("/py-source/source/dir/10-21"))
    assert "2 задач</b>" in html
    assert "Problem four" not in html and "Problem three" not in html
    # ids may come in either order
    assert "2 задач</b>" in text(client.get("/py-source/source/dir/21-10"))


def test_dir_source_only(client):
    html = text(client.get("/py-source/source/dir/21"))
    assert "2 задач</b>" in html
    assert "Problem four" not in html


def test_dir_top_node_means_everything(client):
    # id 2 is the _subject top node: legacy treats it as "no filter" on that side
    html = text(client.get("/py-source/source/dir/2-3"))
    assert "3 задач</b>" in html                               # all subject problems {1,2,3}


def test_paging(client):
    html = text(client.get("/py-source/source/dir/10?cnt=1&page=2"))
    assert "Problem two" in html and "Problem one" not in html and "Problem three" not in html
    assert "<b>2</b>" in html
    assert "page=3&amp;cnt=1" in html                          # next link
    assert "page=1&amp;cnt=1" in html                          # previous link
    assert "Problem one" not in text(client.get("/py-source/source/dir/10?cnt=1&page=9"))  # beyond the end: empty page


def test_page_size_options_follow_the_limit(client):
    html = text(client.get("/py-source/source/dir/10"))
    assert 'value="20"' in html and 'value="50"' not in html and 'value="100"' not in html


@pytest.mark.parametrize("cnt", ["21", "100", "846303063"])
def test_dir_caps_page_size(client, cnt):
    response = client.get("/py-source/source/dir/10?cnt=" + cnt)
    assert response.status_code == 200
    assert response.get_data() == client.get("/py-source/source/dir/10?cnt=20").get_data()


@pytest.mark.parametrize("path,code", [
    ("/py-source/source/dir/10?cnt=0", 400),
    ("/py-source/source/dir/10?cnt=abc", 400),
    ("/py-source/source/dir/10?page=0", 400),
    ("/py-source/source/dir/10?page=x", 400),
    ("/py-source/source/dir/1", 400),            # real root is not allowed
    ("/py-source/source/dir/999", 404),
    ("/py-source/source/dir/abc", 404),
    ("/py-source/source/dir/1-2-3", 404),
    ("/py-source/source/dir/contest/current", 404),   # basket endpoints are not served here
])
def test_dir_bad_requests(client, path, code):
    assert client.get(path).status_code == code


def test_dir_page_is_cookie_independent_and_basket_is_client_side(client):
    a = text(client.get("/py-source/source/dir/10"))
    b = text(client.get("/py-source/source/dir/10", headers={"Cookie": "session=whatever"}))
    assert a == b
    assert 'class="add-problem-button" style="display: none;"' in a
    assert "/py-source/source/dir/contest/current" in a
    assert "{{>ind}}" in a                                       # jsrender template survived Jinja


def test_missing_problem_is_counted_but_pages_are_cut_from_existing_ones(env):
    # Legacy: "N задач" counts every id in the set, the page is sliced from problems that exist.
    app, engine, tables = env
    with engine.connect() as conn:
        conn.execute(delete(tables.problems).where(tables.problems.c.id == 1))
    client = app.test_client()
    page1 = text(client.get("/py-source/source/dir/11?cnt=1&page=1"))
    assert "2 задач</b>" in page1                       # still counted
    assert "Problem two" in page1                       # shifted up onto the first page
    page2 = text(client.get("/py-source/source/dir/11?cnt=1&page=2"))
    assert "Problem two" not in page2 and "Problem one" not in page2


def test_names_are_escaped(env):
    app, engine, tables = env
    with engine.connect() as conn:
        conn.execute(insert(tables.sources), [src(12, "<script>alert(1)</script>", 10, 5)])
    html = text(app.test_client().get("/py-source/source/dir/10"))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# --- JSON getters ------------------------------------------------------------------------------------------

def test_source_get(client):
    data = client.get("/py-source/source/get/11").get_json()
    assert data["name"] == "Graphs" and data["parent_id"] == 10 and data["is_leaf"] is False
    assert data["time"] == "2020-01-02 03:04:05" and data["verified"] is True
    assert client.get("/py-source/source/get/100").get_json()["is_leaf"] is True
    assert client.get("/py-source/source/get/9999").status_code == 404


def test_source_get_children_dirs_before_problems(client):
    data = client.get("/py-source/source/get/10/children").get_json()
    assert [c["id"] for c in data["children"]] == [11, 102]


def test_source_get_all(client):
    assert [n["id"] for n in client.get("/py-source/source/get/all/subject").get_json()] == [10, 11]
    assert [n["id"] for n in client.get("/py-source/source/get/all/source").get_json()] == [20, 21]
    assert client.get("/py-source/source/get/all/nothing").status_code == 404


def test_problem_get_source(client):
    data = client.get("/py-source/problem/get/1/subject").get_json()
    assert len(data) == 1
    assert data[0]["path"] == "Math, Graphs, P1"
    assert data[0]["parent"]["name"] == "Graphs" and data[0]["source"]["id"] == 100
    data = client.get("/py-source/problem/get/1/source").get_json()
    assert [d["path"] for d in data] == ["Olymp 2020, Round1, P1"]
    assert client.get("/py-source/problem/get/4/source").get_json() == []   # unverified leaf is hidden


def test_problem_get_source_html(client):
    html = text(client.get("/py-source/problem/get/1/subject/html"))
    assert '<a href="/py-source/source/dir/11">Graphs</a>' in html
    html = text(client.get("/py-source/problem/get/1/source/html"))
    assert '<a href="/py-source/source/dir/20">Olymp 2020</a>,' in html
    assert '<a href="/py-source/source/dir/21">Round1</a>,' in html and "P1" in html


def test_to_verify_endpoints_are_not_served(client):
    assert client.get("/py-source/source/get/all/subject/to_verify").status_code == 404
    assert client.get("/py-source/problem/get/1/subject/to_verify").status_code == 404


# --- legacy model rules --------------------------------------------------------------------------------------

def test_node_rules(env):
    app, _, _ = env
    snap = app.extensions["pysource"]["cache"].get()
    assert snap.get(1).type() == "_none"
    assert snap.get(2).type() == "_subject" and snap.get(11).type() == "_subject" and snap.get(104).type() == "_source"
    assert snap.get(2).is_top() and not snap.get(10).is_top()
    assert snap.get(11).source_path() == ["root", "_subject", "Math", "Graphs"]
    assert snap.problems_under(snap.get(10)) == frozenset({1, 2, 3})
    assert snap.problems_under(snap.get(21)) == frozenset({1, 2})           # unverified 4 excluded


def test_cycles_do_not_hang():
    rows = [type("R", (), r) for r in [
        dict(id=1, name="root", parent_id=0, order=0, problem_id=0, verified=True, author=0, time=None),
        dict(id=5, name="a", parent_id=6, order=0, problem_id=0, verified=True, author=0, time=None),
        dict(id=6, name="b", parent_id=5, order=0, problem_id=0, verified=True, author=0, time=None),
    ]]
    snap = Snapshot(rows)
    assert snap.get(5).type() in ("a", "b", "_none")
    assert len(snap.get(5).path()) >= 1
    assert snap.problems_under(snap.get(5)) == frozenset()
    snap.all_dirs(snap.get(5))


# --- cache behaviour -----------------------------------------------------------------------------------------

def test_tree_cache_keeps_stale_snapshot_when_refresh_fails():
    calls = {"n": 0}

    def loader():
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("db down")
        return Snapshot([])

    cache = TreeCache(loader, ttl=0.0)
    first = cache.get()
    time.sleep(0.01)
    second = cache.get()                       # starts a refresh that fails, old snapshot is returned
    cache.wait()
    assert second is first and calls["n"] == 2
    cache.get()                                # retry is delayed, so no new load right away
    assert calls["n"] == 2


def test_refresh_does_not_make_the_request_wait():
    release, calls = threading.Event(), {"n": 0}

    def loader():
        calls["n"] += 1
        if calls["n"] > 1:
            assert release.wait(5)             # a slow reload
        return Snapshot([])

    cache = TreeCache(loader, ttl=0.0)
    first = cache.get()
    time.sleep(0.01)
    started = time.monotonic()
    assert cache.get() is first and cache.get() is first       # both return while the reload is blocked
    assert time.monotonic() - started < 1
    release.set()
    cache.wait()
    assert calls["n"] == 2 and cache._snap is not first        # one reload, then the new snapshot


def test_first_load_failure_propagates():
    def loader():
        raise RuntimeError("db down")
    with pytest.raises(RuntimeError):
        TreeCache(loader, ttl=60).get()


def test_ttl_refresh_sees_new_rows(env):
    app, engine, tables = env
    app.extensions["pysource"]["cache"]._ttl = 0.0
    client = app.test_client()
    assert client.get("/py-source/source/get/777").status_code == 404
    with engine.connect() as conn:
        conn.execute(insert(tables.sources), [src(777, "New", 10, 9)])
    time.sleep(0.01)
    client.get("/py-source/source/get/10")      # triggers the refresh
    app.extensions["pysource"]["cache"].wait()
    assert client.get("/py-source/source/get/777").status_code == 200


def test_pool_fits_under_the_account_connection_limit():
    import re
    from pathlib import Path
    from pysource_ro.db import make_engine
    root = Path(__file__).resolve().parents[1]
    workers = int(re.search(r'"--workers", "(\d+)"', (root / "Dockerfile").read_text()).group(1))
    limit = int(re.search(r"MAX_USER_CONNECTIONS (\d+);", (root / "sql" / "pysource_ro.sql").read_text()).group(1))
    pool = make_engine("mysql+pymysql://u:p@127.0.0.1/x").pool
    assert workers * (pool.size() + pool._max_overflow) < limit
