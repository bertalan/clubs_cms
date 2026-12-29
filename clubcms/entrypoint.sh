#!/bin/bash
set -e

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
