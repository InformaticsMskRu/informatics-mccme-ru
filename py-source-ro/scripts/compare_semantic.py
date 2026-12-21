#!/usr/bin/env python3
"""Compare the legacy /py-source with pysource_ro by extracted facts, not by bytes.

The HTML differs on purpose (button markup, relative links, whitespace), so for each path both answers are
reduced to facts and the facts are compared:
  directory page   problem count, both breadcrumb paths, every directory entry (link, name, "(K задач)"),
                   every problem on the page (id, name, subject links, source text and links, a hash of the
                   statement text), paging (links, current page, prev/next, selected page size)
  JSON getters     parsed JSON
  .../html         anchors and text
Verdicts: SAME, ORDER (same facts, different order), ACCEPTED (a documented difference), DIFF, ERROR.
Exit code 0 only if there is no DIFF and no ERROR.

usage: compare_semantic.py --legacy https://informatics.msk.ru --new http://127.0.0.1:8082 --paths urls.txt
                           [--delay 1.0] [--timeout 60] [--retry-wait 5] [--report diffs.jsonl] [--verbose]
Only plain GETs without cookies. --delay is the pause before every request to the legacy side (it is the
slow one); the new side is not throttled.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Dict, List, Optional, Sequence, Tuple

Response = Tuple[int, str]            # (status, body)
Fetcher = Callable[[str], Response]   # path -> response

_TAG = re.compile(r"<[^>]+>")
_DIR_ENTRY = re.compile(
    r'<a href="(/py-source/source/dir/[0-9]+-[0-9]+)" class="child-link">(.*?)</a>\s*\((\d+) задач\)', re.S)
_PROBLEM_LINK = re.compile(r'<a target="_top" href="[^"]*chapterid=(\d+)"><b>(.*?)</b></a>', re.S)
_SUBJECT_LINK = re.compile(r'<a class="subject-link" href="([^"]+)">(.*?)</a>', re.S)
_SOURCE_LINK = re.compile(r'<a href="(/py-source/source/dir/[0-9]+)">(.*?)</a>', re.S)


def text_of(fragment: str) -> str:
    """Tags removed, entities decoded, whitespace collapsed, spaces around commas ignored."""
    s = html.unescape(_TAG.sub(" ", fragment))
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"\s*,\s*", ",", s)


def _first(pattern: str, body: str, flags: int = re.S) -> Optional[re.Match]:
    return re.search(pattern, body, flags)


# --- extraction -----------------------------------------------------------------------------------------------

def dir_facts(body: str) -> dict:
    facts: dict = {}
    m = _first(r'id="problems-cnt".*?<b>\s*(\d+)\s+задач', body)
    facts["count"] = int(m.group(1)) if m else None
    facts["paths"] = [text_of(x) for x in re.findall(r'<div class="path">(.*?)</div>', body, re.S)]
    facts["dirs"] = [[href, text_of(name), int(k)] for href, name, k in _DIR_ENTRY.findall(body)]
    # names that carry raw markup (an unescaped '<' inside the anchor text)
    facts["raw_markup_names"] = sorted(name for _, name, _ in _DIR_ENTRY.findall(body) if "<" in name)

    problems = []
    chunks = body.split('<div class="problem-window">')[1:]
    for i, chunk in enumerate(chunks):
        if i == len(chunks) - 1:
            chunk = chunk.rsplit('<div class="pages">', 1)[0]
        pid = _first(r'<div class="id">\s*#(\d+)', chunk)
        link = _PROBLEM_LINK.search(chunk)
        sources = _first(r'<div class="sources">(.*?)</div>', chunk)
        content = chunk.split('<div class="content">', 1)
        statement = text_of(content[1]) if len(content) > 1 else ""
        problems.append({
            "id": int(pid.group(1)) if pid else None,
            "link_id": int(link.group(1)) if link else None,
            "name": text_of(link.group(2)) if link else None,
            "subjects": [[h, text_of(t)] for h, t in _SUBJECT_LINK.findall(chunk)],
            "sources_text": text_of(sources.group(1)) if sources else "",
            "sources_links": [h for h, _ in _SOURCE_LINK.findall(sources.group(1))] if sources else [],
            "statement_sha1": hashlib.sha1(statement.encode("utf-8")).hexdigest(),
            "statement_len": len(statement),
        })
    facts["problems"] = problems

    pages = _first(r'<div class="pages">(.*?)</div>', body)
    block = pages.group(1) if pages else ""
    current = _first(r"<b>(\d+)</b>", block)
    selected = _first(r'<option\s+selected\s+value="(\d+)"', block)
    facts["paging"] = {
        "links": sorted(int(n) for n in re.findall(r">(\d+)</a>", block)),
        "current": int(current.group(1)) if current else None,
        "prev": "&lt;&lt;</a>" in block,
        "next": "&gt;&gt;</a>" in block,
        "cnt": int(selected.group(1)) if selected else None,
    }
    return facts


def fragment_facts(body: str) -> dict:
    return {"links": [[h, text_of(t)] for h, t in re.findall(r'<a href="([^"]+)">(.*?)</a>', body, re.S)],
            "text": text_of(body)}


def kind_of(path: str) -> str:
    p = urllib.parse.urlsplit(path).path
    if re.match(r"^/py-source/source/dir(/[0-9]+(-[0-9]+)?)?$", p):
        return "dir"
    if p.endswith("/html"):
        return "fragment"
    if p.startswith("/py-source/source/get") or p.startswith("/py-source/problem/get"):
        return "json"
    return "raw"


def facts_for(kind: str, body: str):
    if kind == "dir":
        return dir_facts(body)
    if kind == "fragment":
        return fragment_facts(body)
    if kind == "json":
        return json.loads(body)
    return text_of(body)


# --- comparison -----------------------------------------------------------------------------------------------

def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def diff_facts(a, b, prefix: str = "") -> List[Tuple[str, str]]:
    """List of (where, 'order'|'value') differences between two fact trees."""
    if a == b:
        return []
    if isinstance(a, dict) and isinstance(b, dict):
        out: List[Tuple[str, str]] = []
        for k in sorted(set(a) | set(b)):
            out += diff_facts(a.get(k), b.get(k), "%s.%s" % (prefix, k) if prefix else str(k))
        return out
    if isinstance(a, list) and isinstance(b, list):
        if sorted(map(_canon, a)) == sorted(map(_canon, b)):
            return [(prefix, "order")]
        if len(a) == len(b):
            out = []
            for i, (x, y) in enumerate(zip(a, b)):
                out += diff_facts(x, y, "%s[%d]" % (prefix, i))
            return out or [(prefix, "value")]
    return [(prefix, "value")]


def accepted_reason(path: str, legacy: Response, new: Response) -> Optional[str]:
    """Differences that are on purpose (see README.md, "Deliberate differences")."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
    if new[0] == 400 and legacy[0] == 200:
        cnt = q.get("cnt", ["5"])[0]
        page = q.get("page", ["1"])[0]
        if cnt.isdigit() and int(cnt) > 20:
            return "cnt above 20 is refused"
        if page.lstrip("-").isdigit() and int(page) < 1:
            return "page below 1 is refused"
    if legacy[0] == 200 and legacy[1].startswith("Error:") and new[0] in (400, 404):
        return "legacy returned an error text with status 200"
    return None


def classify(path: str, legacy: Response, new: Response) -> Tuple[str, List[str]]:
    reason = accepted_reason(path, legacy, new)
    if reason:
        return "ACCEPTED", [reason]
    if legacy[0] != new[0]:
        return "DIFF", ["status legacy=%d new=%d" % (legacy[0], new[0])]
    if legacy[0] != 200:
        return "SAME", ["both %d" % legacy[0]]
    kind = kind_of(path)
    try:
        a, b = facts_for(kind, legacy[1]), facts_for(kind, new[1])
    except ValueError as exc:  # bad JSON
        return "ERROR", ["cannot parse: %s" % exc]
    diffs = diff_facts(a, b)
    if not diffs:
        return "SAME", []
    if all(kind_ == "order" for _, kind_ in diffs):
        return "ORDER", [w for w, _ in diffs]
    return "DIFF", ["%s (%s)" % (w, k) for w, k in diffs]


def compare_paths(paths: Sequence[str], fetch_legacy: Fetcher, fetch_new: Fetcher,
                  progress: Optional[Callable[[str, str, List[str]], None]] = None) -> List[dict]:
    results = []
    for path in paths:
        try:
            legacy = fetch_legacy(path)
            new = fetch_new(path)
        except FetchError as exc:
            verdict, notes = "ERROR", [str(exc)]
        else:
            verdict, notes = classify(path, legacy, new)
        results.append({"path": path, "verdict": verdict, "notes": notes})
        if progress:
            progress(path, verdict, notes)
    return results


# --- fetching -------------------------------------------------------------------------------------------------

class FetchError(Exception):
    pass


def http_fetcher(base: str, timeout: float, delay: float = 0.0, retries: int = 1, retry_wait: float = 5.0) -> Fetcher:
    base = base.rstrip("/")
    state = {"last": 0.0}

    def fetch(path: str) -> Response:
        for attempt in range(retries + 1):
            wait = delay - (time.monotonic() - state["last"])
            if wait > 0:
                time.sleep(wait)
            state["last"] = time.monotonic()
            req = urllib.request.Request(base + path, headers={"User-Agent": "pysource-compare/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return resp.status, resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                if exc.code >= 500 and attempt < retries:
                    time.sleep(retry_wait)
                    continue
                return exc.code, body
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < retries:
                    time.sleep(retry_wait)
                    continue
                raise FetchError("%s %s: %s" % (base, path, exc))
        raise FetchError("unreachable")

    return fetch


def read_paths(fh) -> List[str]:
    out = []
    for line in fh:
        line = line.strip()
        if line and not line.startswith("#"):
            if not line.startswith("/"):
                raise SystemExit("path must start with '/': %r" % line)
            out.append(line)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--legacy", required=True, help="base URL of the legacy site, e.g. https://informatics.msk.ru")
    ap.add_argument("--new", required=True, help="base URL of pysource_ro, e.g. http://127.0.0.1:8082")
    ap.add_argument("--paths", required=True, help="file with one path per line (starting with /)")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests to the legacy side")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--retry-wait", type=float, default=5.0, help="seconds before the single retry of a failed request")
    ap.add_argument("--report", help="write every non-SAME result as JSON lines to this file")
    ap.add_argument("--verbose", action="store_true", help="print SAME results too")
    args = ap.parse_args(argv)

    with open(args.paths, encoding="utf-8") as fh:
        paths = read_paths(fh)

    counts: Dict[str, int] = {}

    def progress(path: str, verdict: str, notes: List[str]) -> None:
        counts[verdict] = counts.get(verdict, 0) + 1
        if verdict != "SAME" or args.verbose:
            print("%-8s %s  %s" % (verdict, path, "; ".join(notes)[:300]))
        n = sum(counts.values())
        if n % 25 == 0:
            print("... %d/%d" % (n, len(paths)), file=sys.stderr)

    results = compare_paths(paths, http_fetcher(args.legacy, args.timeout, args.delay, retry_wait=args.retry_wait),
                            http_fetcher(args.new, args.timeout, 0.0, retry_wait=args.retry_wait), progress)
    print("\n%d paths: %s" % (len(paths), ", ".join("%s=%d" % kv for kv in sorted(counts.items()))))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as out:
            for r in results:
                if r["verdict"] != "SAME":
                    out.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 1 if counts.get("DIFF") or counts.get("ERROR") else 0


if __name__ == "__main__":
    sys.exit(main())
