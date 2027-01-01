#!/usr/bin/env bash
#
# Run the ClubCMS dev stack on Apple's `container` framework. Use dev.sh, whose
# commands work with Docker too and which calls this script.
#
# Mirrors docker-compose.yml, which `container` cannot read. Containers do not
# resolve each other by name here, so the web container gets the database IP;
# `up` looks it up every time and recreates the web container when it changed.
#
# Data lives in named volumes: no command in this script deletes them.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

DB=clubcms-db
WEB=clubcms-web
NETWORK=clubcms-net
PG_VOLUME=clubcms-pg16data
STATIC_VOLUME=clubcms-static
MEDIA_VOLUME=clubcms-media
DB_IMAGE=docker.io/library/postgres:16-alpine
PORT="${CLUBCMS_PORT:-8888}"
BUILD_FILES=(Dockerfile requirements{-dev,}.txt requirements{-dev,}.lock entrypoint.sh)
DEV="bash scripts/dev.sh" # for the messages

usage() {
    cat <<EOF
Usage: $(basename "$0") <command>

  up             Start everything (builds the image when needed)
  stop           Stop the containers, keeping all data
  status         Show the containers
  logs           Follow the web container logs
  manage <args>  Run manage.py, e.g. "manage migrate"
  exec <args>    Run a command in the web container
  prepare        Start only the database, and print what one more container needs
                 to use it: network, image and database address

Set CLUBCMS_PORT to use a port other than 8888.
EOF
}

die() { echo "Error: $*" >&2; exit 1; }

# Print a field of a container's inspect data, or nothing if it doesn't exist.
inspect() {
    { container inspect "$1" 2>/dev/null || true; } | jq -r ".[0] | $2 // empty"
}

state() { inspect "$1" .status.state; }

ensure() { # ensure <network|volume> <name>
    container "$1" inspect "$2" >/dev/null 2>&1 || container "$1" create "$2" >/dev/null
}

# The tag is a hash of the build inputs, so changing any of them triggers a build.
image_tag() {
    (cd "$PROJECT_DIR" && cat "${BUILD_FILES[@]}") | shasum -a 256 | cut -c1-12
}

build_image() {
    # Build from a minimal context: the code is bind-mounted anyway, and
    # `container build` scans all of .venv even though .dockerignore excludes it.
    # Not under /private/tmp, where `container build` sees an empty context.
    local context="$HOME/Library/Caches/clubcms-build" file
    mkdir -p "$context"
    for file in "${BUILD_FILES[@]}"; do cp "$PROJECT_DIR/$file" "$context/"; done
    container build --target dev -t "$1" "$context"
}

start_db() {
    case "$(state $DB)" in
        running) ;;
        "")
            echo "Creating database..."
            # PGDATA is a subfolder because the volume root contains lost+found.
            # A restore of the backups takes thousands of locks in one transaction.
            # Many test databases fill the 64 MB of shared memory of a container.
            # A database container made before these options keeps its own settings.
            container run -d --name $DB --network $NETWORK --shm-size 256M \
                -v $PG_VOLUME:/var/lib/postgresql/data \
                -e PGDATA=/var/lib/postgresql/data/pgdata \
                -e POSTGRES_DB=clubcms \
                -e POSTGRES_USER=postgres \
                -e POSTGRES_PASSWORD=postgres \
                $DB_IMAGE -c max_locks_per_transaction=256 >/dev/null
            ;;
        *)
            echo "Starting database..."
            container start $DB >/dev/null
            ;;
    esac

    # Check over TCP: during first-time setup Postgres only answers on the socket.
    local _
    for _ in $(seq 1 60); do
        container exec $DB pg_isready -q -h 127.0.0.1 -U postgres 2>/dev/null && return
        sleep 1
    done
    die "the database is not ready. See: container logs $DB"
}

start_web() {
    local database_url current port address="http://localhost:$PORT"
    database_url="postgres://postgres:postgres@$DB_IP:5432/clubcms"

    current="$(state $WEB)"
    port="$(inspect $WEB '.configuration.publishedPorts[0].hostPort')"
    if [ "$current" = running ] &&
        [ "$(inspect $WEB '.configuration.image.reference')" = "$IMAGE" ] &&
        [ "$port" = "$PORT" ] &&
        inspect $WEB '.configuration.initProcess.environment[]' | grep -qxF "DATABASE_URL=$database_url" &&
        inspect $WEB '.configuration.initProcess.environment[]' | grep -qxF "WAGTAILADMIN_BASE_URL=$address"; then
        return
    fi

    # Check the port before touching the current container, which may itself hold it.
    if ! { [ "$current" = running ] && [ "$port" = "$PORT" ]; } &&
        lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
        die "port $PORT is already in use. Try: CLUBCMS_PORT=8889 $DEV up"
    fi

    # Safe to recreate: code, static files and media are all mounted.
    if [ "$current" = running ]; then container stop $WEB >/dev/null; fi
    if [ -n "$current" ]; then container rm $WEB >/dev/null; fi

    echo "Starting web (database at $DB_IP)..."
    container run -d --name $WEB --network $NETWORK \
        -p "127.0.0.1:$PORT:8888" \
        -v "$PROJECT_DIR:/app" \
        -v $STATIC_VOLUME:/app/staticfiles \
        -v $MEDIA_VOLUME:/app/media \
        -e DJANGO_SETTINGS_MODULE=clubcms.settings.dev \
        -e DATABASE_URL="$database_url" \
        -e SECRET_KEY=django-insecure-dev-only-key-do-not-use-in-production \
        -e WAGTAILADMIN_BASE_URL="$address" \
        "$IMAGE" python manage.py runserver 0.0.0.0:8888 >/dev/null
}

wait_for_site() {
    local _
    for _ in $(seq 1 90); do
        curl -s -m 5 -o /dev/null "http://127.0.0.1:$PORT/" && return
        if [ "$(state $WEB)" != running ]; then break; fi
        sleep 1
    done
    container logs $WEB 2>&1 | tail -20 >&2
    die "the site is not responding (last log lines above)"
}

# What the site and the tests both need. Sets IMAGE, DB_IP and NEW_DATABASE.
prepare() {
    container system status >/dev/null 2>&1 || container system start

    NEW_DATABASE=
    container volume inspect $PG_VOLUME >/dev/null 2>&1 || NEW_DATABASE=1
    ensure network $NETWORK
    ensure volume $PG_VOLUME

    IMAGE="$WEB:$(image_tag)"
    container image inspect "$IMAGE" >/dev/null 2>&1 || build_image "$IMAGE"

    start_db
    DB_IP="$(inspect $DB '.status.networks[0].ipv4Address')"
    DB_IP="${DB_IP%%/*}"
    [ -n "$DB_IP" ] || die "could not find the IP address of $DB"
}

up() {
    prepare
    ensure volume $STATIC_VOLUME
    ensure volume $MEDIA_VOLUME
    start_web
    wait_for_site
    # The other links in the emails come from the database, which starts as example.com
    container exec $WEB python manage.py configure_sites --domain="localhost:$PORT" >/dev/null

    echo "ClubCMS is running: http://localhost:$PORT/"
    if [ -n "$NEW_DATABASE" ]; then
        echo "The database is empty. For demo content (downloads photos):"
        echo "  $DEV manage load_demo --lang it --primary --flush --apply"
        echo "  $DEV manage load_demo --lang en --apply"
    fi
}

stop() {
    local name
    for name in $WEB $DB; do
        if [ "$(state $name)" = running ]; then container stop $name; fi
    done
}

in_web() {
    [ "$(state $WEB)" = running ] || die "the site is not running. Start it with: $DEV up"
    if [ -t 0 ] && [ -t 1 ]; then
        container exec -it $WEB "$@"
    else
        container exec -i $WEB "$@"
    fi
}

command -v container >/dev/null || die "Apple container is not installed: https://github.com/apple/container"
command -v jq >/dev/null || die "jq is not installed (brew install jq)"

case "${1:-}" in
    up) up ;;
    stop) stop ;;
    status) container ls -a | grep -E "^(ID|$DB|$WEB) " || true ;;
    logs) container logs -f $WEB ;;
    manage) shift; in_web python manage.py "$@" ;;
    exec) shift; in_web "$@" ;;
    prepare) prepare >&2; echo "$NETWORK $IMAGE $DB_IP" ;;
    -h | --help | help) usage ;;
    *) usage >&2; exit 1 ;;
esac
