#!/usr/bin/env bash
# Run from agent-server after the matching database migrations. Use an immutable image ID.
set -euo pipefail
umask 077
image=${1:?expected verified image ID}
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
test "$(docker image inspect -f '{{.Id}}' "$image")" = "$image"
test -f docker-compose.prod.yml
exec 9>.deploy.lock
flock -n 9
compose=(docker compose --project-name agent-server -f docker-compose.prod.yml)
live=zhijian-agent-server
repo=agent-server-agent-server
"${compose[@]}" config -q
"${compose[@]}" config --images | grep -Eq "^$repo(:latest)?$"
check() {
  [[ "$(docker inspect -f '{{.Image}}' "$live")" = "$1" ]] &&
  [[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$live")" = agent-server ]] &&
  [[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$live")" = "$PWD/docker-compose.prod.yml" ]] &&
  [[ "$(docker inspect -f '{{.State.Health.Status}}' "$live")" = healthy ]] &&
  [[ "$(docker port "$live" 8000/tcp)" = '127.0.0.1:8000' ]] &&
  docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}' "$live" | grep -qx zhijian-net &&
  curl --max-time 8 -fsS -o /dev/null http://127.0.0.1:8000/ready
}
previous="$(docker inspect -f '{{.Image}}' "$live")"
check "$previous"
docker tag "$previous" "zhijian-rollback:${previous#sha256:}"
echo "Previous image $previous"
if [[ "$previous" = "$image" ]]; then exit 0; fi
start() {
  docker tag "$1" "$repo:latest" &&
  "${compose[@]}" up -d --no-build --no-deps --force-recreate --wait --wait-timeout 95 agent-server &&
  check "$1"
}
if start "$image"; then
  echo "Verified $image"
else
  echo 'Health check failed, restoring previous image' >&2
  start "$previous" || { echo 'Rollback failed' >&2; exit 2; }
  exit 1
fi
