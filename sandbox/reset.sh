#!/usr/bin/env bash
# Starts the sandbox again from nothing: databases, uploaded files, migrations, seed.
#   sandbox/reset.sh                 SQLite
#   DB=postgres sandbox/reset.sh     PostgreSQL in Docker (sandbox/compose.yml)
#   DB=mysql sandbox/reset.sh        MySQL in Docker
#   sandbox/reset.sh --bulk 2000     extra arguments go to the seed command
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
db="${DB:-sqlite}"

rm -rf "$here/media" "$here"/*.sqlite3
find "$here/shop/migrations" -name '0*.py' -delete
mkdir -p "$here/media"

if [[ "$db" != sqlite ]]; then
  docker compose -f "$here/compose.yml" rm --force --stop --volumes "$db"
  docker compose -f "$here/compose.yml" up --detach --wait "$db"
fi

"$here/manage.sh" makemigrations shop
"$here/manage.sh" migrate
"$here/manage.sh" migrate --database archive
"$here/manage.sh" seed "$@"
echo "Now: ${DB:+DB=$DB }sandbox/manage.sh runserver"
