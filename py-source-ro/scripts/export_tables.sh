#!/usr/bin/env bash
# read-only export of the two tables, only the columns the app reads.
# It reads the production database: run it only with permission.
#
# usage: export_tables.sh <ssh-target> <empty-output-dir>
#   e.g. export_tables.sh user@db-host /path/to/new-empty-dir
#
# Plain SELECTs, no locks on InnoDB (both tables are InnoDB), run with `nice`.
# Output: sources.tsv.gz and problems.tsv.gz in mysql batch format (tab separated, NULL as \N, no header).
# Column order is fixed and must match scripts/load_sqlite.py.
set -euo pipefail

target="${1:?usage: $0 <ssh-target> <output-dir>}"
out="${2:?usage: $0 <ssh-target> <output-dir>}"

mkdir -p "$out"
if [ -n "$(ls -A "$out")" ]; then
  echo "output dir $out is not empty" >&2
  exit 1
fi

run() { # $1 = SQL. Sent on stdin so the remote shell never parses it (the backticks would be run as commands).
  printf '%s\n' "$1" | ssh -o BatchMode=yes -o ConnectTimeout=15 "$target" \
    'nice mysql --default-character-set=utf8 -N -B | gzip -c'
}

run 'SELECT id, name, parent_id, `order`, problem_id, verified, author, `time` FROM moodle.mdl_sources ORDER BY id' \
  > "$out/sources.tsv.gz"
run 'SELECT id, name, content, description, sample_tests_html, timelimit, memorylimit, show_limits FROM moodle.mdl_problems ORDER BY id' \
  > "$out/problems.tsv.gz"

ls -l "$out"
echo "rows: sources=$(gzip -dc "$out/sources.tsv.gz" | wc -l) (lines; embedded newlines are escaped) problems=$(gzip -dc "$out/problems.tsv.gz" | wc -l)"
