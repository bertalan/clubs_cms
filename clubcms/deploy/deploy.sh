#!/bin/bash
# ClubCMS — Production deploy script
# Usage: ./deploy/deploy.sh
set -euo pipefail

COMPOSE="docker compose -f docker-compose.prod.yml"
# The image of web and qcluster in docker-compose.prod.yml.
IMAGE="clubcms-app"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

go_back() {
    trap - ERR
    echo ""
    echo "  ERROR: the deploy failed. Last lines of the log:"
    $COMPOSE logs --tail 50 web qcluster || true
    if [ -z "$PREVIOUS" ]; then
        echo "  There is no earlier version to go back to."
        exit 1
    fi
    echo "  Going back to the earlier version..."
    # collectstatic: the earlier version needs its own list of static files.
    if docker tag "$IMAGE:previous" "$IMAGE" \
        && $COMPOSE run --rm web python manage.py collectstatic --noinput \
        && $COMPOSE up -d --wait --wait-timeout 300; then
        echo "  The earlier version is running, with the code of the new one in this folder."
    else
        echo "  The site is down: the earlier version did not start either."
        echo "  Look at: $COMPOSE logs"
    fi
    echo "  The database keeps any new migration. If the earlier version does not work"
    echo "  with it, restore the copy made by this deploy, the newest in backups/."
    exit 1
}

echo "=== ClubCMS Deploy — $TIMESTAMP ==="

# 1. Backup database
echo "[1/7] Backing up database..."
# Stops here, before any change, when the backup is not valid.
bash "$(dirname "$0")/backup.sh"

# 2. Pull latest code
echo "[2/7] Pulling latest code..."
git pull --ff-only

# 3. Build new image, and keep the one of the running site
echo "[3/7] Building Docker image..."
PREVIOUS=$(docker inspect --format '{{.Image}}' "$($COMPOSE ps -q web)" 2>/dev/null) || PREVIOUS=""
if [ -n "$PREVIOUS" ]; then
    docker tag "$PREVIOUS" "$IMAGE:previous"
fi
$COMPOSE build web

# From here on, any command that fails puts the earlier version back.
trap go_back ERR

# 4. Run migrations
echo "[4/7] Running migrations..."
$COMPOSE run --rm web python manage.py migrate --noinput

# 5. Collect static files
echo "[5/7] Collecting static files..."
$COMPOSE run --rm web python manage.py collectstatic --noinput

# 6. Compile translations
echo "[6/7] Compiling translations..."
$COMPOSE run --rm web python manage.py compilemessages

# 7. Restart services. --wait fails unless web passes its health check, the one
# in docker-compose.prod.yml, and the other services run.
echo "[7/7] Restarting services and waiting for the health check..."
$COMPOSE up -d --wait --wait-timeout 300 --remove-orphans

trap - ERR
echo "=== Deploy complete ==="
