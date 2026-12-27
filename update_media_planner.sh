#!/bin/bash
set -e
git pull --ff-only

MEDIA_PLANNER_HOME=/opt/media-planner
sudo mkdir -p ${MEDIA_PLANNER_HOME}/data
# The container runs as uid 1003 (pi-bot).
sudo chown -R pi-bot: ${MEDIA_PLANNER_HOME}/data
sudo chmod 700 ${MEDIA_PLANNER_HOME}/data

TOKEN_FILE=/opt/badashtan-auth/internal-tokens/media-planner.token
if ! sudo test -f "${TOKEN_FILE}"; then
    echo "ERROR: Missing ${TOKEN_FILE}. Deploy badashtan-auth first (run update_badashtan_auth.sh)." >&2
    exit 1
fi
docker network inspect badashtan-internal >/dev/null 2>&1 || docker network create --internal badashtan-internal

docker compose up -d --build

sudo cp media-planner-nginx.conf ${MEDIA_PLANNER_HOME}/
if [ ! -f "/etc/nginx/sites-enabled/media-planner-nginx.conf" ]; then
    sudo ln -s ${MEDIA_PLANNER_HOME}/media-planner-nginx.conf /etc/nginx/sites-enabled/
fi
sudo nginx -t
sudo service nginx reload
