"""Read-only endpoints of the old /py-source app.

Not here on purpose: every write, the contest basket (cookie session) and the *.to_verify endpoints.
They stay in the legacy app (see README.md).
"""
from __future__ import annotations

import re
from typing import Dict, List

from flask import Blueprint, abort, current_app, jsonify, make_response, redirect, render_template, request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

bp = Blueprint("py_source", __name__, url_prefix="/py-source", static_folder="static", static_url_path="")

_IDS_RE = re.compile(r"^[0-9]+(-[0-9]+)?$")


def _ctx() -> dict:
    return current_app.extensions["pysource"]


def _snapshot():
    return _ctx()["cache"].get()


def _cached(resp, max_age: int):
    resp.cache_control.public = True
    resp.cache_control.max_age = max_age
    return resp


def _json(payload):
    return _cached(jsonify(payload), _ctx()["config"]["JSON_MAX_AGE"])


def _int_arg(name: str, default: int) -> int:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        abort(400, "Bad params")


@bp.get("/healthz")
def healthz():
    return "ok", 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"}


@bp.get("/readyz")
def readyz():
    snap = _snapshot()
    return jsonify({"nodes": len(snap), "age_seconds": round(_ctx()["cache"].age() or 0, 1)})


# --- JSON getters --------------------------------------------------------------------------------------

@bp.get("/source/get/<int:source_id>")
def source_get(source_id: int):
    node = _snapshot().get(source_id)
    if node is None:
        abort(404)
    return _json(node.to_json())


@bp.get("/source/get/<int:source_id>/children")
def source_get_children(source_id: int):
    node = _snapshot().get(source_id)
    if node is None:
        abort(404)
    dirs = [c.to_json() for c in node.children if not c.problem_id]
    problems = [c.to_json() for c in node.children if c.problem_id]
    return _json({"children": dirs + problems})


@bp.get("/source/get/all/<source_type>")
def source_get_all(source_type: str):
    result = _snapshot().json_all(source_type)
    if result is None:
        abort(404)
    return _json(result)


@bp.get("/problem/get/<int:problem_id>/<source_type>")
def problem_get_source(problem_id: int, source_type: str):
    wanted = "_" + source_type
    out = []
    for node in _snapshot().by_problem.get(problem_id, []):
        if node.verified and node.type() == wanted:
            out.append({
                "parent": node.parent.to_json() if node.parent is not None else None,
                "source": node.to_json(),
                "path": ", ".join(node.source_path()[2:]),
            })
    return _json(out)


@bp.get("/problem/get/<int:problem_id>/<source_type>/html")
def problem_get_source_html(problem_id: int, source_type: str):
    wanted = "_" + source_type
    paths = [node.path() for node in _snapshot().by_problem.get(problem_id, [])
             if node.verified and node.type() == wanted]
    html = render_template("get_name_html.html", source_list=paths, source_type=source_type)
    return _cached(make_response(html), _ctx()["config"]["JSON_MAX_AGE"])


# --- the directory page ----------------------------------------------------------------------------------

@bp.get("/source/dir")
def source_dir_home():
    node = _snapshot().top("_subject")
    if node is None:
        abort(404)
    return redirect("/py-source/source/dir/%d" % node.id, code=302)


@bp.get("/source/dir/<ids>")
def source_dir(ids: str):
    cfg = _ctx()["config"]
    if not _IDS_RE.match(ids):
        abort(404)
    query_ids = [int(x) for x in ids.split("-")]
    cur_page = _int_arg("page", 1)
    page_size = _int_arg("cnt", cfg["DEFAULT_PAGE_SIZE"])
    if cur_page < 1 or page_size < 1:
        abort(400, "Bad params")
    # Legacy links ask for up to 100: serve the largest size allowed instead of refusing.
    page_size = min(page_size, cfg["MAX_PAGE_SIZE"])

    snap = _snapshot()
    source, subject = snap.top("_source"), snap.top("_subject")
    if source is None or subject is None:
        abort(404)
    for node_id in query_ids:
        node = snap.get(node_id)
        if node is None:
            abort(404)
        if node.id == 1:
            abort(400, "Bad params")
        if node.is_top():
            continue
        node_type = node.type()
        if node_type == "_subject":
            subject = node
        elif node_type == "_source":
            source = node

    # Problem ids reachable from each side, and how many problems each child directory holds.
    sources_cnt: Dict[int, int] = {}
    side_sets = []
    for side in (source, subject):
        ids_set = set()
        for child in side.children:
            if child.problem_id and child.verified:
                ids_set.add(child.problem_id)
            else:
                under = snap.problems_under(child)
                sources_cnt[child.id] = len(under)
                ids_set |= under
        side_sets.append(ids_set)
    set_source, set_subject = side_sets
    if not source.is_top() and not subject.is_top():
        problem_ids = set_source & set_subject
    elif not source.is_top():
        problem_ids = set_source
    else:
        problem_ids = set_subject

    # Legacy: the total counts every id in the set, but the page is sliced from the problems that exist.
    problems_cnt = len(problem_ids)
    existing_ids = sorted(i for i in problem_ids if snap.problem_exists(i))
    page_ids = existing_ids[(cur_page - 1) * page_size: cur_page * page_size]
    problems: List = []
    if page_ids:
        t = _ctx()["tables"].problems
        stmt = select(t.c.id, t.c.name, t.c.content, t.c.description, t.c.sample_tests_html,
                      t.c.timelimit, t.c.memorylimit, t.c.show_limits).where(t.c.id.in_(page_ids)).order_by(t.c.id)
        with _ctx()["engine"].connect() as conn:
            problems = conn.execute(stmt).all()

    problems_subjects: Dict[int, list] = {}
    problems_sources: Dict[int, list] = {}
    for problem in problems:
        nodes = [n for n in snap.by_problem.get(problem.id, []) if n.verified]
        problems_subjects[problem.id] = [n for n in nodes if n.type() == "_subject"]
        problems_sources[problem.id] = [n for n in nodes if n.type() == "_source"]

    page_cnt = (problems_cnt + page_size - 1) // page_size
    center_page = min(max(cur_page - 1, 3), max(page_cnt - 4, 0))
    page_list = list(range(max(center_page - 3, 0), min(center_page + 4, page_cnt))) if page_cnt else [0]

    html = render_template(
        "source_dir.html",
        source=source, source_path=source.path()[1:], source_children=snap.dir_children(source),
        subject=subject, subject_path=subject.path()[1:], subject_children=snap.dir_children(subject),
        sources_cnt=sources_cnt, problems=problems, problems_cnt=problems_cnt,
        problems_subjects=problems_subjects, problems_sources=problems_sources,
        cur_page=cur_page, page_size=page_size, page_list=page_list,
        page_size_options=[n for n in (1, 2, 5, 10, 20, 50, 100) if n <= cfg["MAX_PAGE_SIZE"]],
    )
    return _cached(make_response(html), cfg["DIR_MAX_AGE"])


@bp.errorhandler(SQLAlchemyError)
def db_error(exc):
    current_app.logger.exception("database error")
    return "database unavailable", 503, {"Content-Type": "text/plain", "Cache-Control": "no-store"}
