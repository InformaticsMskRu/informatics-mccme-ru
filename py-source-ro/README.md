# pysource_ro: the read-only part of /py-source

A small Flask service that serves the public, read-only pages of the legacy `source_tree` app (the problem
rubricator), so that this traffic no longer goes through the legacy application. Python 3.13, Flask 3.1,
SQLAlchemy 2, PyMySQL, Jinja2, gunicorn.

## Why
The legacy directory page walks the tree with a query per node, runs a query per problem and shares one session
between threads. Here the whole tree (`mdl_sources`) is held in memory, reloaded in the background every 60 s, and a directory
page needs one SQL statement.

## What it serves

| Here | Stays in the legacy app |
|---|---|
| `GET source/dir`, `source/dir/<id>`, `source/dir/<id>-<id>` | tree editor, moderation, tagging |
| `source/get/<id>`, `.../children`, `source/get/all/<type>` | everything that writes |
| `problem/get/<id>/<type>`, `.../html` | contest basket (`source/dir/contest/*`) |
| the static files the page uses, `healthz`, `readyz` | `to_verify` endpoints, `file.php` |

All paths are under `/py-source/`. `course/*` is not ported (no live caller found).

## Differences from the legacy page
- Errors are 400/404/503, not "Error: ..." with status 200.
- `cnt` is capped at 20 and `page` must be at least 1.
- "Add to contest" buttons are hidden until a script gets the basket from the legacy app; the page reads no cookie.
- Problem links are relative. Names are HTML-escaped; statement fields are output raw, as before.
- Problem ids that no longer exist are counted, but pages are cut from the existing ones.

## Run and test
```
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
```
Tests use SQLite. The tests in `tests/test_scripts.py` that render the legacy `source_dir.mak` need the
`source_tree` folder next to this one.

Configuration is from the environment: `DB_URL` (required), `DB_SCHEMA` (default `moodle`, empty for none),
`TREE_TTL_SECONDS`, `MAX_PAGE_SIZE`, `DEFAULT_PAGE_SIZE`, `DIR_MAX_AGE`, `JSON_MAX_AGE`, `LOG_LEVEL`.

## Deploy
1. Create the database account with `sql/pysource_ro.sql` (SELECT on the tree and 8 columns of the problems).
2. Put `DB_URL` and `BIND_ADDR` in `.env`, then `docker compose up -d --build`.
3. Mirror traffic with `nginx/mirror.conf`, compare statuses and times.
4. Switch with `nginx/py-source-ro.conf`. Rollback is removing the include; the legacy app is untouched.

## Comparing with the legacy app
- `scripts/export_tables.sh` exports the two tables (read only), `scripts/load_sqlite.py` loads them into SQLite.
- `scripts/make_urls.py` builds a URL sample from that copy.
- `scripts/compare_semantic.py` requests each URL from both sides and compares the facts on the pages
  (counts, directories, problems, sources, statement hashes, paging), not the bytes.

## Checked so far
- On a copy of the real data with MariaDB, 665 sampled URLs matched the legacy pages or differed on purpose.
- The image builds and runs; pool size stays under the account's connection limit (there is a test).
- The service is receiving mirrored traffic. It does not yet answer public requests.
