#!/usr/bin/env bash
#
# The development commands, the same with Docker and with Apple's `container`,
# whose command lines differ. Docker reads docker-compose.yml, Apple's engine
# goes through apple-container.sh. Production does not use this script.
#
# No command here deletes data. `manage` and `exec` run what they are given and
# add nothing: a command that needs --apply still needs it.

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPLE=(bash "$APP_DIR/scripts/apple-container.sh")
COMPOSE=(docker compose -f "$APP_DIR/docker-compose.yml")

usage() {
    cat <<EOF
Usage: $(basename "$0") <command>

  up             Start the site, building the image when needed
  stop           Stop the site, keeping all data
  status         Show the containers
  logs           Follow the log of the site
  manage <args>  Run manage.py, e.g. "manage migrate"
  exec <args>    Run a command in the container of the site, e.g. "exec ruff check apps/"
  test [args]    Run pytest in a temporary container, e.g. "test apps/events/ -q"

The engine is the one that runs, Docker or Apple container. If both do, it is the
one that has the ClubCMS containers, or the default: Docker on Linux, Apple
container on macOS. DEV_ENGINE=docker or DEV_ENGINE=container forces the choice.

Set CLUBCMS_PORT to use a port other than 8888.
EOF
}

die() { echo "Error: $*" >&2; exit 1; }

on_mac() { [ "$(uname -s)" = Darwin ]; }
installed() { command -v "$1" >/dev/null 2>&1; }

docker_answers() { docker info >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; }
apple_answers() { container system status >/dev/null 2>&1; }

docker_has_site() { [ -n "$("${COMPOSE[@]}" ps -aq 2>/dev/null)" ]; }
apple_has_site() { container ls -a 2>/dev/null | grep -E '^clubcms-(web|db) ' >/dev/null; }

no_engine() {
    {
        echo "Error: no container engine is ready."
        if ! installed docker; then
            echo "- Docker with Compose 2 is not installed: https://docs.docker.com/get-started/get-docker/"
        elif docker info >/dev/null 2>&1; then
            echo "- Docker has no Compose 2: https://docs.docker.com/compose/install/"
        else
            echo "- Docker is installed but does not answer. Start it, or see why with: docker info"
        fi
        if installed container; then
            echo "- Apple container is installed but stopped. Start it with: bash scripts/dev.sh up"
        elif on_mac; then
            echo "- Apple container is not installed: https://github.com/apple/container"
        fi
    } >&2
    exit 1
}

choose_engine() { # choose_engine <command>
    case "${DEV_ENGINE:-}" in
        docker | container)
            installed "$DEV_ENGINE" || die "DEV_ENGINE is $DEV_ENGINE, which is not installed"
            ENGINE="$DEV_ENGINE"
            return
            ;;
        "") ;;
        *) die "DEV_ENGINE must be docker or container, not \"$DEV_ENGINE\"" ;;
    esac

    local docker="" apple=""
    if docker_answers; then docker=1; fi
    if apple_answers; then apple=1; fi

    if [ -n "$docker" ] && [ -n "$apple" ]; then
        if docker_has_site; then docker=site; fi
        if apple_has_site; then apple=site; fi
        if [ "$docker" != "$apple" ]; then
            if [ "$docker" = site ]; then ENGINE=docker; else ENGINE=container; fi
        elif on_mac; then
            ENGINE=container
        else
            ENGINE=docker
        fi
    elif [ -n "$docker" ]; then
        ENGINE=docker
    elif [ -n "$apple" ]; then
        ENGINE=container
    elif [ "$1" = up ] && installed container; then
        ENGINE=container # apple-container.sh starts the service of the engine
    else
        no_engine
    fi
}

docker_up() {
    local _ address
    "${COMPOSE[@]}" up -d --build
    # The site listens after the migrations, which take a while the first time.
    for _ in $(seq 1 180); do
        if "${COMPOSE[@]}" exec -T web python -c \
            'import socket; socket.create_connection(("127.0.0.1", 8888))' </dev/null 2>/dev/null; then
            address="$("${COMPOSE[@]}" port web 8888)"
            # The links in the emails come from the database, which starts as example.com
            "${COMPOSE[@]}" exec -T web python manage.py configure_sites \
                --domain="localhost:${address##*:}" </dev/null >/dev/null
            echo "ClubCMS is running: http://localhost:${address##*:}/"
            return
        fi
        [ -n "$("${COMPOSE[@]}" ps -q --status running web)" ] || break
        sleep 1
    done
    "${COMPOSE[@]}" logs --tail 20 web >&2
    die "the site is not responding (last log lines above)"
}

docker_exec() {
    if [ -t 0 ] && [ -t 1 ]; then
        exec "${COMPOSE[@]}" exec web "$@"
    else
        exec "${COMPOSE[@]}" exec -T web "$@"
    fi
}

# A container for one run, with a test database of its own. The container of the
# site is not used: on Apple it has 1 GB, and its uploads are not for the tests.
run_tests() {
    local network image database project name="clubcms-test-$$" run
    if [ "$ENGINE" = container ]; then
        database="$("${APPLE[@]}" prepare)"
        read -r network image database <<<"$database"
    else
        project="${COMPOSE_PROJECT_NAME:-clubcms}"
        network="${project}_default" image="$project-web" database=db
        "${COMPOSE[@]}" up -d --wait db
        docker image inspect "$image" >/dev/null 2>&1 || "${COMPOSE[@]}" build web
    fi

    run=(--name "$name" --network "$network" --memory 2G
        -v "$APP_DIR:/app"
        --tmpfs /app/media --tmpfs /app/staticfiles --tmpfs /app/fixtures/demo
        -e DJANGO_SETTINGS_MODULE=clubcms.settings.dev
        -e DATABASE_URL="postgres://postgres:postgres@$database:5432/clubcms_$$"
        -e SECRET_KEY=django-insecure-dev-only-key-do-not-use-in-production
        --entrypoint pytest "$image" "$@")
    if [ -t 0 ] && [ -t 1 ]; then exec "$ENGINE" run --rm -it "${run[@]}"; fi

    # Without a terminal the engine does not tell pytest that it must stop, and the
    # container would go on alone. After SIGINT pytest can still remove its database.
    trap '"$ENGINE" stop --signal SIGINT -t 10 "$name" >/dev/null 2>&1 && wait; exit 130' INT TERM
    "$ENGINE" run --rm "${run[@]}" <&0 &
    wait $!
    exit
}

command="${1:-}"
case "$command" in
    up | stop | status | logs) [ $# -eq 1 ] || die "\"$command\" takes no arguments" ;;
    exec) [ $# -gt 1 ] || die "\"exec\" needs a command to run" ;;
    manage | test) ;;
    -h | --help | help) usage; exit ;;
    *) usage >&2; exit 1 ;;
esac
shift

choose_engine "$command"
case "$command" in
    up | status) echo "Engine: $ENGINE" ;;
    test) run_tests "$@" ;;
esac

if [ "$ENGINE" = container ]; then
    exec "${APPLE[@]}" "$command" "$@"
fi
case "$command" in
    up) docker_up ;;
    stop) exec "${COMPOSE[@]}" stop ;;
    status) exec "${COMPOSE[@]}" ps -a ;;
    logs) exec "${COMPOSE[@]}" logs -f web ;;
    manage) docker_exec python manage.py "$@" ;;
    exec) docker_exec "$@" ;;
esac
