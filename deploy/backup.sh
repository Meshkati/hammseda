#!/usr/bin/env bash
# Consistent snapshot of the database + audio from the running container.
# Usage: deploy/backup.sh /path/to/backups
set -euo pipefail
dest="${1:?usage: backup.sh DEST_DIR}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$dest"
docker compose exec -T app python -c "import sqlite3; s=sqlite3.connect('/data/hamseda.sqlite3'); d=sqlite3.connect('/data/backup.sqlite3'); s.backup(d); d.close()"
docker compose exec -T app tar -C /data -cf - backup.sqlite3 audio > "$dest/hamseda-$stamp.tar"
docker compose exec -T app rm /data/backup.sqlite3
echo "wrote $dest/hamseda-$stamp.tar"
