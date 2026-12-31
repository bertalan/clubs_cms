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
problem=""
for attempt in {1..60}; do
    if message=$(python -m clubcms.database_check 2>&1); then
        break
    elif [ $? = 2 ]; then
        echo "$message"
        echo "ERROR: a setting is wrong, so the start stops here. The reason is above." >&2
        exit 1
    fi
    # Once, and not at every attempt.
    if [ "$message" != "$problem" ]; then
        echo "$message"
        problem="$message"
    fi
    if [ "$attempt" = 60 ]; then
        echo "ERROR: the database does not answer. The reason is above." >&2
        exit 1
    fi
    sleep 1
done
echo "Database ready."

echo "Running migrations..."
if ! python manage.py migrate --noinput; then
    # The site and the worker must not run on a database that does not match the code.
    # The other commands go on, because one of them may be the repair.
    if [ "$1 $2" != "python manage.py" ] || [ "$3" = qcluster ] || [ "$3" = runserver ]; then
        echo "ERROR: migrate failed, so the start stops here. The reason is above." >&2
        exit 1
    fi
    echo "WARNING: migrate failed, the database may not match the code." >&2
fi

echo "Creating cache table..."
# The rate limits live there: without it the site must not start.
python manage.py createcachetable --database default

echo "Starting application..."
exec "$@"
