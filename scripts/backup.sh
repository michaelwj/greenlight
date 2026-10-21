#!/usr/bin/env bash
# Back up everything needed to rebuild a Greenlight install except the videos:
# the Postgres database plus both .env files, as one timestamped tar.gz in
# ./backups (or $1). Run from the repo root while the stack is up.
#
#   ./scripts/backup.sh            # -> backups/greenlight-20261021-1830.tar.gz
#   ./scripts/backup.sh /mnt/nas   # somewhere else
#
# The media folder (MEDIA_ROOT) is deliberately not included: it is large and
# every video in it can be re-downloaded from the request history.
set -euo pipefail
cd "$(dirname "$0")/.."

dest="${1:-backups}"
stamp="$(date +%Y%m%d-%H%M)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

mkdir -p "$dest" "$work/greenlight-$stamp"
docker compose exec -T db pg_dump -U postgres --clean --if-exists greenlight \
  | gzip > "$work/greenlight-$stamp/db.sql.gz"
cp backend/.env "$work/greenlight-$stamp/backend.env"
[ -f .env ] && cp .env "$work/greenlight-$stamp/root.env"
docker compose exec -T api python -c 'import app; print(app.__version__)' \
  > "$work/greenlight-$stamp/VERSION" 2>/dev/null || true

tar -C "$work" -czf "$dest/greenlight-$stamp.tar.gz" "greenlight-$stamp"
chmod 600 "$dest/greenlight-$stamp.tar.gz"   # contains tokens and keys
echo "wrote $dest/greenlight-$stamp.tar.gz"

# Keep the newest 14 backups in the default location.
if [ "$dest" = "backups" ]; then
  ls -1t backups/greenlight-*.tar.gz 2>/dev/null | tail -n +15 | xargs -r rm -f
fi
