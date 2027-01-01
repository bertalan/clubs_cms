#!/usr/bin/env bash
# The checks of ClubCMS: the same ones here (make ci, pre-push hook) and on GitHub
# Actions. They run in the development container `web`, and the tests in a container
# of their own, with Docker or with Apple `container`: scripts/dev.sh chooses the engine.
#
#   bash clubcms/scripts/ci.sh              everything, the tests in groups at the same time
#   bash clubcms/scripts/ci.sh checks       everything but the tests
#   bash clubcms/scripts/ci.sh tests 3/8    the third of eight groups of tests
#
# GitHub runs the parts at the same time, on different machines. Here the number of
# groups is half the processors, at most eight: CI_JOBS changes it.
# If the site is not running, the script starts it and stops it at the end.
set -euo pipefail

usage() {
    echo "Usage: $(basename "$0") [checks | tests <number>/<total>]" >&2
    exit 1
}

JOBS="${CI_JOBS:-$(($(getconf _NPROCESSORS_ONLN) / 2))}"
if [[ -n "${CI_JOBS:-}" && ! "$CI_JOBS" =~ ^[1-9][0-9]*$ ]]; then
    echo "CI_JOBS is the number of groups of tests, for example 4" >&2
    exit 1
fi
if [[ -z "${CI_JOBS:-}" ]]; then
    ((JOBS >= 1)) || JOBS=1
    ((JOBS <= 8)) || JOBS=8
fi

GROUP=()
case "$#:${1:-}" in
    0:) PART=all ;;
    1:checks) PART=checks ;;
    2:tests)
        [[ -n "$2" ]] || usage
        PART=tests GROUP=("--group=$2")
        ;;
    *) usage ;;
esac

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEV=(bash "$APP_DIR/scripts/dev.sh")
EXEC=("${DEV[@]}" exec)
LOCALES=(it en de fr es)

# Regole ruff bloccanti: errori di sintassi e Pyflakes, tranne quelle
# cosmetiche ancora da ripulire (vedi docs/BACKLOG.md, PK-03).
RUFF_SELECT="E9,F"
RUFF_IGNORE="F401,F841,F541"

# No terminal for the commands, so the output is the same here, in the hook and
# on GitHub.
exec </dev/null

STARTED_HERE=0
RUNNING=()
LOGS=
cleanup() {
    # A background command ignores Ctrl+C, and its container would go on alone.
    if [[ ${#RUNNING[@]} -gt 0 ]]; then
        kill "${RUNNING[@]}" 2>/dev/null || true
        wait "${RUNNING[@]}" 2>/dev/null || true
    fi
    [[ -z "$LOGS" ]] || rm -r "$LOGS"
    if [[ "$STARTED_HERE" == "1" ]]; then
        "${DEV[@]}" stop >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

step() { printf '\n== [%s] %s\n' "$1" "$2"; }

step 0 "Stack di sviluppo"
if ! "${EXEC[@]}" true 2>/dev/null; then
    STARTED_HERE=1
    "${DEV[@]}" up
fi
"${EXEC[@]}" python --version

if [[ "$PART" != tests ]]; then

step 1 "Sintassi script di deploy"
while IFS= read -r -d '' f; do
    bash -n "$f"
done < <(find "$APP_DIR/deploy" -name '*.sh' -print0)
echo "ok"

step 2 "Ruff ($RUFF_SELECT, ignora $RUFF_IGNORE)"
"${EXEC[@]}" ruff check apps/ clubcms/ \
    --select "$RUFF_SELECT" --ignore "$RUFF_IGNORE" \
    --exclude "**/migrations/**" --output-format concise

step 3 "Django system check (dev + prod --deploy)"
"${EXEC[@]}" python manage.py check --fail-level WARNING
"${EXEC[@]}" env \
    DJANGO_SETTINGS_MODULE=clubcms.settings.prod \
    SECRET_KEY="ci-only-$(date +%s)-not-a-real-secret-key-0123456789abcdef" \
    ALLOWED_HOSTS=example.com \
    CSRF_TRUSTED_ORIGINS=https://example.com \
    DEFAULT_FROM_EMAIL=noreply@example.com \
    python manage.py check --deploy --fail-level WARNING

step 4 "Migrazioni mancanti"
"${EXEC[@]}" python manage.py makemigrations --check --dry-run

step 5 "Cataloghi .po"
for l in "${LOCALES[@]}"; do
    "${EXEC[@]}" msgfmt --check -o /dev/null "locale/$l/LC_MESSAGES/django.po"
    printf '%s ' "$l"
done
echo "ok"

step 6 "Documentation: links and commands"
# The container mounts only clubcms/, so it gets the whole repository as a tar.
REPO_ROOT="$(git -C "$APP_DIR" rev-parse --show-toplevel)"
for check in check_links check_commands; do
    git -C "$REPO_ROOT" ls-files -z \
        | COPYFILE_DISABLE=1 tar -C "$REPO_ROOT" --null -T - -cf - \
        | "${EXEC[@]}" python "scripts/$check.py"
done
echo "ok"

step 7 "Known vulnerabilities of the packages"
# Both files by name: pip-audit skips without a word the one that a lock includes.
# The accepted findings are in a file, because the sites read them too.
IGNORED=()
while read -r id _; do
    [[ -z "$id" || "$id" == "#"* ]] || IGNORED+=(--ignore-vuln "$id")
done < "$APP_DIR/vulnerability-exceptions.txt"
"${EXEC[@]}" pip-audit -r requirements.lock -r requirements-dev.lock \
    --no-deps --disable-pip --progress-spinner off \
    ${IGNORED[@]+"${IGNORED[@]}"}

fi

if [[ "$PART" != checks ]]; then

TESTS=("${DEV[@]}" test apps/ -q -p no:cacheprovider --tb=short)

# Each group has a container and a database of its own. What it prints appears when
# it ends, so that the groups do not mix.
run_groups() {
    local number failed=0
    LOGS="$(mktemp -d)"
    for ((number = 1; number <= JOBS; number++)); do
        "${TESTS[@]}" "--group=$number/$JOBS" >"$LOGS/$number" 2>&1 &
        RUNNING+=($!)
    done
    for ((number = 1; number <= JOBS; number++)); do
        if wait "${RUNNING[number - 1]}"; then
            echo "Group $number/$JOBS: $(tail -n 1 "$LOGS/$number")"
        else
            failed=1
            cat "$LOGS/$number"
            echo "Group $number/$JOBS FAILED"
        fi
    done
    RUNNING=()
    return "$failed"
}

if [[ "$PART" == tests || "$JOBS" == 1 ]]; then
    step 8 "Test${GROUP:+ ($2)}"
    "${TESTS[@]}" ${GROUP[@]+"${GROUP[@]}"}
else
    step 8 "Test ($JOBS groups at the same time)"
    run_groups
fi

fi

printf '\nCI OK\n'
