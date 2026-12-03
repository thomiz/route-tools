#!/bin/bash
# Builds the image and (re)starts the Route Tools container. Needs a .env file next to this script.
set -o xtrace

HOST_PORT=8006
NAME=route-tools

cd "$(dirname "$0")"
docker container stop "$NAME"
docker container rm "$NAME"
docker image rm "$NAME"

docker build -t "$NAME" -f DOCKERFILE .

docker run -d \
  --name="$NAME" \
  --env-file .env \
  --restart unless-stopped \
  -p "$HOST_PORT":8000 \
  "$NAME"
