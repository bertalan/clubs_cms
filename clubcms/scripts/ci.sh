#!/usr/bin/env bash
# ClubCMS — controlli CI. Stessi controlli in locale (make ci, hook pre-push)
# e su GitHub Actions. Tutto gira nel container `web` di sviluppo, con Docker o
# con Apple `container`: il motore lo sceglie scripts/dev.sh.
#
#   bash clubcms/scripts/ci.sh
#
# Se lo stack non è attivo lo avvia (e lo ferma alla fine).
set -euo pipefail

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
cleanup() {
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

step 8 "Test"
"${EXEC[@]}" pytest apps/ -q -p no:cacheprovider --tb=short

printf '\nCI OK\n'
