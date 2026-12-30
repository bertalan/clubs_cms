#!/bin/bash
set -e

# Only the production image has the user "app". The container starts as root,
# because the volumes of earlier versions belong to root, then the site runs
# without its rights.
if [ "$(id -u)" = 0 ] && id app >/dev/null 2>&1; then
    private="${PRIVATE_MEDIA_ROOT:-private_media}"
    mkdir -p "$private"
    find staticfiles media "$private" ! -user app -exec chown -h app:app {} +
    export HOME=/home/app
    exec setpriv --reuid=app --regid=app --init-groups --no-new-privs "$0" "$@"
fi

echo "Waiting for database..."
while ! python -c "
import os, psycopg
conn = psycopg.connect(os.environ['DATABASE_URL'])
conn.close()
" 2>/dev/null; do
    sleep 1
done
echo "Database ready."

echo "Running migrations..."
python manage.py migrate --noinput || echo "WARNING: migrate failed, app may need manual migration"

echo "Creating cache table..."
# The rate limits live there: without it the site must not start.
python manage.py createcachetable --database default

echo "Starting application..."
exec "$@"
