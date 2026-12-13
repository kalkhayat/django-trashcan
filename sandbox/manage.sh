#!/usr/bin/env bash
# Runs sandbox/manage.py with the repository's django-trashcan and the extras it needs.
#   sandbox/manage.sh runserver        DB=postgres sandbox/manage.sh shell
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
extras=(--with pillow)
case "${DB:-sqlite}" in
  postgres) extras+=(--with "psycopg[binary]") ;;
  mysql) extras+=(--with mysqlclient) ;;
esac
cd "$here/.."
exec uv run --quiet "${extras[@]}" python "$here/manage.py" "$@"
