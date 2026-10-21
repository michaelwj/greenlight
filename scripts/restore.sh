#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh onto a fresh checkout:
#
#   git clone https://github.com/michaelwj/greenlight.git && cd greenlight
#   ./scripts/restore.sh /path/to/greenlight-20261021-1830.tar.gz
#
# Restores both .env files, starts the database, loads the dump, then starts
# everything. Point MEDIA_ROOT (root .env) at your media folder if it moved.
set -euo pipefail
cd "$(dirname "$0")/.."

archive="${1:?usage: restore.sh <backup.tar.gz>}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
tar -C "$work" -xzf "$archive"
src="$(find "$work" -mindepth 1 -maxdepth 1 -type d | head -1)"

if [ -f backend/.env ] || [ -f .env ]; then
  read -r -p "backend/.env or .env already exists here; overwrite? [y/N] " yn
  [ "${yn:-n}" = "y" ] || exit 1
fi
cp "$src/backend.env" backend/.env
[ -f "$src/root.env" ] && cp "$src/root.env" .env

docker compose up -d db
echo "waiting for postgres..."
until docker compose exec -T db pg_isready -U postgres >/dev/null 2>&1; do sleep 2; done
gunzip -c "$src/db.sql.gz" | docker compose exec -T db psql -q -U postgres greenlight
docker compose up -d
echo "restored. Parent tokens and kids are back; open the parent app to confirm."
