#!/bin/bash
# ClubCMS — Database backup (cron daily)
# Usage: crontab -e → 0 3 * * * /path/to/deploy/backup.sh
set -euo pipefail

COMPOSE="docker compose -f docker-compose.prod.yml"
BACKUP_DIR="./backups"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

mkdir -p "$BACKUP_DIR"

BACKUP="$BACKUP_DIR/db_${TIMESTAMP}.sql.gz"
# The dump holds personal data: umask makes the file readable by its owner only.
# pg_dump writes "dump complete" only at the end of a finished dump.
if (umask 077; $COMPOSE exec -T db pg_dump -U "${POSTGRES_USER:-postgres}" "${POSTGRES_DB:-clubcms}" | gzip > "$BACKUP") \
    && gzip -t "$BACKUP" \
    && gzip -dc "$BACKUP" | tail -n 10 | grep "PostgreSQL database dump complete" >/dev/null; then
    echo "Backup completed: $BACKUP"
else
    rm -f "$BACKUP"
    echo "ERROR: database backup failed, no file kept." >&2
    exit 1
fi

# Keep last 30 days
find "$BACKUP_DIR" -name "db_*.sql.gz" -mtime +30 -delete 2>/dev/null || true
