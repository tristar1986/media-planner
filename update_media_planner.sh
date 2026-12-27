#!/bin/bash
set -e
git pull --ff-only

MEDIA_PLANNER_HOME=/opt/media-planner
sudo mkdir -p ${MEDIA_PLANNER_HOME}/data
# The container runs as uid 1003 (pi-bot).
sudo chown -R pi-bot: ${MEDIA_PLANNER_HOME}/data
sudo chmod 700 ${MEDIA_PLANNER_HOME}/data

docker compose up -d --build

sudo cp media-planner-nginx.conf ${MEDIA_PLANNER_HOME}/
if [ ! -f "/etc/nginx/sites-enabled/media-planner-nginx.conf" ]; then
    sudo ln -s ${MEDIA_PLANNER_HOME}/media-planner-nginx.conf /etc/nginx/sites-enabled/
fi
sudo nginx -t
sudo service nginx reload
