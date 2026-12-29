#!/usr/bin/env bash
# Rewrite requirements.lock from requirements.txt, in a clean Python 3.12 image
# (the version of the Dockerfile and of the live server).
#
#   bash clubcms/scripts/lock.sh                 adds the new packages, drops the removed ones
#   bash clubcms/scripts/lock.sh wagtail pillow  also updates these packages
#   bash clubcms/scripts/lock.sh --all           updates every package
#
# Every other version stays as it is. When pip reports a conflict, name the
# package it complains about too. Afterwards rebuild the image and run the CI.
set -euo pipefail

pins() { # the current versions, without the packages named as arguments
    [ "${1:-}" != --all ] || return 0
    local names="$*"
    names="${names// /|}"
    # "a-b" and "A_b" are the same package.
    grep -v '^#' requirements.lock | grep -ivE "^(${names//[-_.]/[-_.]})==" || true
}

case "${1:-}" in
    --all) ;;
    -*) sed -n '2,/^set/s/^# \{0,1\}//p' "$0"; exit 0 ;;
esac

cd "$(dirname "$0")/.."

ENGINE=docker
docker info >/dev/null 2>&1 || ENGINE=container

frozen="$(pins "$@" | "$ENGINE" run --rm -i -v "$PWD:/app:ro" -w /app \
    docker.io/library/python:3.12-slim sh -c '
        set -e
        cat > /tmp/pins
        python -m venv /tmp/env
        /tmp/env/bin/pip install -q --upgrade pip >&2
        /tmp/env/bin/pip install -q -r requirements.txt -c /tmp/pins >&2
        /tmp/env/bin/pip freeze | sort -f
    ')"
{
    echo "# Exact versions of the packages in requirements.txt and of the ones they need."
    echo "# Written by scripts/lock.sh: do not edit."
    echo "$frozen"
} > requirements.lock
echo "requirements.lock: $(grep -vc '^#' requirements.lock) packages"
