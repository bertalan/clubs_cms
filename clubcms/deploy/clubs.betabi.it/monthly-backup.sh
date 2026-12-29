#!/usr/bin/env bash
# Monthly copy of the database, started by clubcms-backup.timer.
#
# One file per month in backups/monthly. A new valid copy removes all but the
# last three; a failed one changes nothing. The names differ from those of
# deploy.sh (db_*), which deletes its own copies after 30 days.
#
# Install as root, outside the checkout: an untracked file there would stop the
# next "git pull".
#   install -m 755 monthly-backup.sh /usr/local/sbin/clubcms-monthly-backup
#   install -m 644 clubcms-backup.service clubcms-backup.timer /etc/systemd/system/
#   systemctl daemon-reload && systemctl enable --now clubcms-backup.timer
#   systemctl start clubcms-backup.service    # a copy now
# Restore: gzip -dc FILE | psql, into an empty database.
set -euo pipefail
# The copy holds personal data: only its owner reads it.
umask 077

BACKUP_DIR="${BACKUP_DIR:-/www/wwwroot/clubs.betabi.it/backups/monthly}"
KEEP=3

fail() {
    echo "ERROR: $1" >&2
    exit 1
}

[[ "${DATABASE_URL:-}" =~ ^postgres(ql)?://([^:@/]+):([^@/]+)@([^:/]+)(:([0-9]+))?/([^?/]+) ]] \
    || fail "DATABASE_URL is missing or is not a PostgreSQL address"
db_host="${BASH_REMATCH[4]}"
db_port="${BASH_REMATCH[6]:-5432}"
db_name="${BASH_REMATCH[7]}"
# pg_dump wants the plain values: in the address they may be encoded (%40 is @).
decode() { python3 -c 'import sys, urllib.parse as u; print(u.unquote(sys.stdin.read().rstrip("\n")))'; }
db_user="$(echo "${BASH_REMATCH[2]}" | decode)"
db_password="$(echo "${BASH_REMATCH[3]}" | decode)"

mkdir -p "$BACKUP_DIR"
backup="$BACKUP_DIR/monthly_$(date +%Y-%m).sql.gz"
partial="$backup.partial"
trap 'rm -f "$partial"' EXIT

# pg_dump writes "dump complete" only at the end of a finished dump.
PGPASSWORD="$db_password" pg_dump -w -U "$db_user" -h "$db_host" -p "$db_port" "$db_name" \
    | gzip > "$partial" \
    || fail "pg_dump failed, the earlier copies are unchanged"
gzip -dc "$partial" | tail -n 10 | grep "PostgreSQL database dump complete" >/dev/null \
    || fail "the dump is not complete, the earlier copies are unchanged"
mv "$partial" "$backup"
echo "Backup completed: $backup ($(du -h "$backup" | cut -f1))"

# The month in the name gives the order.
copies=("$BACKUP_DIR"/monthly_????-??.sql.gz)
for ((i = 0; i < ${#copies[@]} - KEEP; i++)); do
    rm -f "${copies[i]}"
    echo "Removed: ${copies[i]}"
done
