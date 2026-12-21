"""In-memory copy of mdl_sources.

The legacy app ran one or two SQL queries per tree node for every request. The whole table is a few thousand
rows, so it is loaded once and kept for TREE_TTL_SECONDS. All tree questions (children, paths, type, problem
sets and counts) are answered from memory. The semantics follow source_tree/model/source.py and
source_tree/utils/source.py, including these legacy quirks:

* "top" (legacy is_root()) means parent_id == 1; the real root has id 1.
* a node's type is the name of its top-level ancestor ("_subject" or "_source"), "_none" for the root.
* a problem counts for a directory only if its leaf row is verified.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Set

from sqlalchemy import select

log = logging.getLogger("pysource_ro.tree")

_MAX_DEPTH = 200  # guard against cycles in bad data


class Node:
    __slots__ = ("id", "name", "parent_id", "order", "problem_id", "verified", "author", "time",
                 "parent", "children")

    def __init__(self, row) -> None:
        self.id = row.id
        self.name = row.name
        self.parent_id = row.parent_id
        self.order = row.order
        self.problem_id = row.problem_id or 0
        self.verified = row.verified
        self.author = row.author
        self.time = row.time
        self.parent: Optional[Node] = None
        self.children: List[Node] = []

    def __repr__(self) -> str:  # pragma: no cover
        return "<Node %s %r>" % (self.id, self.name)

    # --- legacy model methods -------------------------------------------------------------------------
    def is_top(self) -> bool:
        """Legacy Source.is_root(): a direct child of the real root (id 1)."""
        return self.parent_id == 1

    def type(self) -> str:
        """Legacy Source.get_type()."""
        if self.parent is None:
            return "_none"
        node = self
        for _ in range(_MAX_DEPTH):
            if node.parent is None or node.parent.parent is None:
                return node.name
            node = node.parent
        return "_none"

    def path(self) -> List["Node"]:
        """Legacy Source.get_path(): from the real root down to this node."""
        out: List[Node] = []
        node: Optional[Node] = self
        for _ in range(_MAX_DEPTH):
            if node is None:
                break
            out.append(node)
            node = node.parent
        out.reverse()
        return out

    def source_path(self) -> List[str]:
        """Legacy Source.get_source_path(): names from the real root down."""
        return [n.name for n in self.path()]

    def is_leaf(self) -> bool:
        return not self.children

    def to_json(self) -> dict:
        """Legacy Source.__json__()."""
        return {
            "id": self.id,
            "name": self.name,
            "parent_id": self.parent_id,
            "order": self.order,
            "problem_id": self.problem_id,
            "verified": self.verified,
            "author": self.author,
            "time": self.time.isoformat(sep=" ") if self.time is not None else None,
            "is_leaf": self.is_leaf(),
        }


class Snapshot:
    def __init__(self, rows: Iterable, existing_problems: Optional[Iterable[int]] = None) -> None:
        # Ids present in mdl_problems (None = unknown, do not filter). Some leaves point at deleted problems:
        # legacy counted them in "N задач" but the page query skipped them, shifting later problems up.
        self.existing_problems: Optional[frozenset] = (
            None if existing_problems is None else frozenset(existing_problems))
        self.nodes: Dict[int, Node] = {}
        ordered: List[Node] = []
        for row in rows:  # rows arrive ordered by (order, name, id)
            node = Node(row)
            self.nodes[node.id] = node
            ordered.append(node)
        self.by_problem: Dict[int, List[Node]] = {}
        for node in ordered:
            parent = self.nodes.get(node.parent_id)
            if parent is not None and parent is not node:
                node.parent = parent
                parent.children.append(node)
            if node.problem_id > 0:
                self.by_problem.setdefault(node.problem_id, []).append(node)
        # Legacy listed a problem's subjects and sources in primary key order (a table scan, there is no index on
        # problem_id); matched against production on problems 691 and 2839 (order values 1000/0 did not decide it).
        for nodes in self.by_problem.values():
            nodes.sort(key=lambda n: n.id)
        self._problems_memo: Dict[int, frozenset] = {}
        self._json_all_memo: Dict[str, list] = {}

    def __len__(self) -> int:
        return len(self.nodes)

    def get(self, node_id: int) -> Optional[Node]:
        return self.nodes.get(node_id)

    def problem_exists(self, problem_id: int) -> bool:
        return self.existing_problems is None or problem_id in self.existing_problems

    def top(self, name: str) -> Optional[Node]:
        """Legacy source_get_root(): the child of the real root with this name ("_subject", "_source")."""
        for node in self.nodes.values():
            if node.parent_id == 1 and node.name == name:
                return node
        return None

    @staticmethod
    def dir_children(node: Node) -> List[Node]:
        return [c for c in node.children if c.problem_id == 0]

    @staticmethod
    def problem_children(node: Node) -> List[Node]:
        return [c for c in node.children if c.problem_id > 0]

    def all_dirs(self, node: Node) -> List[Node]:
        """Legacy source_get_all_by_node(): all descendant directories, depth first, in order."""
        out: List[Node] = []
        seen = {node.id}
        stack = [iter(self.dir_children(node))]
        while stack:
            for child in stack[-1]:
                if child.id in seen:
                    continue
                seen.add(child.id)
                out.append(child)
                stack.append(iter(self.dir_children(child)))
                break
            else:
                stack.pop()
        return out

    def problems_under(self, node: Node, _active: Optional[Set[int]] = None) -> frozenset:
        """Legacy source_get_problems_all(): ids of verified problem leaves in the node's whole subtree."""
        cached = self._problems_memo.get(node.id)
        if cached is not None:
            return cached
        active = _active if _active is not None else set()
        if node.id in active:
            return frozenset()
        active.add(node.id)
        ids: Set[int] = set()
        for child in node.children:
            if child.problem_id > 0:
                if child.verified:
                    ids.add(child.problem_id)
            else:
                ids |= self.problems_under(child, active)
        active.discard(node.id)
        result = frozenset(ids)
        self._problems_memo[node.id] = result
        return result

    def json_all(self, type_name: str) -> Optional[list]:
        """Legacy source.get.all: all directories below the top node '_<type_name>', as JSON dicts."""
        cached = self._json_all_memo.get(type_name)
        if cached is not None:
            return cached
        root = self.top("_" + type_name)
        if root is None:
            return None
        result = [n.to_json() for n in self.all_dirs(root)]
        self._json_all_memo[type_name] = result
        return result


def load_snapshot(engine, sources, problems=None) -> Snapshot:
    stmt = select(
        sources.c.id, sources.c.name, sources.c.parent_id, sources.c.order, sources.c.problem_id,
        sources.c.verified, sources.c.author, sources.c.time,
    ).order_by(sources.c.order, sources.c.name, sources.c.id)
    with engine.connect() as conn:
        rows = conn.execute(stmt).all()
        existing = None
        if problems is not None:
            existing = [r[0] for r in conn.execute(select(problems.c.id))]
    return Snapshot(rows, existing)


class TreeCache:
    """Per-process cache. Only the first load makes a request wait. After the TTL, the request that notices
    starts one background thread and, like all the others, gets the previous snapshot at once. A failed
    refresh keeps the old snapshot and is retried after a few seconds. A process that has had no requests for a
    while therefore answers its next one from the old snapshot."""

    RETRY_SECONDS = 5

    def __init__(self, loader: Callable[[], Snapshot], ttl: float) -> None:
        self._loader = loader
        self._ttl = ttl
        self._lock = threading.Lock()  # held while a load is running
        self._snap: Optional[Snapshot] = None
        self._loaded_at = 0.0
        self._thread: Optional[threading.Thread] = None

    def get(self) -> Snapshot:
        snap = self._snap
        if snap is None:
            with self._lock:
                if self._snap is None:
                    self._snap = self._loader()  # raises if the DB is unavailable
                    self._loaded_at = time.monotonic()
                return self._snap
        if time.monotonic() - self._loaded_at >= self._ttl and self._lock.acquire(blocking=False):
            try:
                self._thread = threading.Thread(target=self._refresh, name="tree-refresh", daemon=True)
                self._thread.start()
            except Exception:
                self._lock.release()
                log.exception("could not start the tree refresh")
        return snap

    def _refresh(self) -> None:
        """Runs in its own thread with the lock already taken."""
        try:
            fresh = self._loader()
            self._snap = fresh
            self._loaded_at = time.monotonic()
            log.info("tree refreshed: %d nodes", len(fresh))
        except Exception:
            log.exception("tree refresh failed, keeping the old snapshot")
            self._loaded_at = time.monotonic() - self._ttl + self.RETRY_SECONDS
        finally:
            self._lock.release()

    def wait(self, timeout: float = 5.0) -> None:
        """Wait for a running background refresh (tests)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def age(self) -> Optional[float]:
        return None if self._snap is None else time.monotonic() - self._loaded_at
