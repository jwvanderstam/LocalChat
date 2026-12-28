#!/usr/bin/env bash
# Temporary: the README's quick start, followed literally on a clean runner and timed.
set -uo pipefail
MODEL=$1
HARNESS=$(cd "$(dirname "$0")" && pwd)

say()  { echo "::notice title=$MODEL $1::$2"; }
step() { local name=$1 t0; shift; t0=$(date +%s); "$@" 2>&1 | tee "/tmp/$name.log" | tail -25; local rc=${PIPESTATUS[0]}; say "$name" "$(($(date +%s) - t0))s exit=$rc"; return "$rc"; }
oneline() { grep -iE "error|cpus|nvidia|driver" "$1" | tail -3 | tr '\n' ' '; }

say machine "$(nproc) CPUs, $(free -g | awk '/Mem/{print $2}') GB, $(df -h --output=avail / | tail -1 | tr -d ' ') free, $(docker compose version --short)"

cd /tmp/clean
step clone git clone -b claude/project-thread-m8dzkp https://github.com/jwvanderstam/LocalChat
cd LocalChat
cp .env.example .env
# The README's own command for the six values, taken from the file so that it is what gets tested.
awk '/^docker run --rm --entrypoint python/,/^"$/' README.md > /tmp/secrets.sh
secrets() { bash /tmp/secrets.sh > /tmp/six.env; }
step secrets secrets
while IFS='=' read -r name value; do sed -i "s|^$name=.*|$name=$value|" .env; done < /tmp/six.env
ADMIN_PASSWORD=$(sed -n 's/^ADMIN_PASSWORD=//p' .env)
export ADMIN_PASSWORD

step pull-app docker compose pull app

# Still needed: no NVIDIA runtime here (the choice is open).
printf 'services:\n  app:\n    deploy:\n      resources:\n        reservations:\n          devices: !reset []\n  ollama:\n    deploy:\n      resources:\n        reservations:\n          devices: !reset []\n' > docker-compose.override.yml
step up docker compose up -d --no-build

healthy() { for _ in $(seq 1 200); do curl -sf localhost:5000/api/health >/dev/null && return 0; sleep 3; done; return 1; }
step first-start healthy || docker compose logs app | tail -60

step pull-chat-model docker compose exec -T ollama ollama pull "$MODEL"
step pull-embed-model docker compose exec -T ollama ollama pull qwen3-embedding:0.6b

browser() { /tmp/pw/bin/python "$HARNESS/browser.py" "$MODEL" /tmp/clean/LocalChat/docs/OPERATIONS.md; }
diagnose() {
  say "$1-ollama" "$(docker compose exec -T ollama ollama ps | tr -s ' ' | tr '\n' ';')"
  say "$1-errors" "$(docker compose logs app ollama 2>&1 | grep -iE 'out of memory|oom|killed|requires more system memory|\"ERROR\"|level=ERROR' | tail -4 | cut -c1-400 | tr '\n' ' ')"
  say "$1-oom" "$(docker inspect -f '{{.State.OOMKilled}} restarts={{.RestartCount}}' "$(docker compose ps -q ollama)")"
}
browser
docker compose logs app ollama > /tmp/clean/stack.log 2>&1
say answer-log "$(grep -iE 'did not respond|timeout|out of memory|killed|GenerationError|planner|"level": ?"ERROR"' /tmp/clean/stack.log | tail -8 | cut -c1-300 | tr '\n' ' ')"
diagnose end

for image in $(docker compose config --images | sort -u); do
  platform=$(docker buildx imagetools inspect "$image" --raw | jq -r '[.manifests[]? | select(.platform.architecture=="amd64" and .platform.os=="linux")][0].digest // empty')
  ref=$image; [ -n "$platform" ] && ref="${image%:*}@$platform"
  bytes=$(docker buildx imagetools inspect "$ref" --raw | jq '[.layers[].size] | add')
  say "size ${image##*/}" "download $((bytes / 1000000)) MB, on disk $(docker image inspect -f '{{.Size}}' "$image" | awk '{printf "%d", $1/1000000}') MB"
done
say models "$(docker compose exec -T ollama ollama list | tr -s ' ' | tr '\n' ';')"
