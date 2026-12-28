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
step clone git clone https://github.com/jwvanderstam/LocalChat
cd LocalChat
cp .env.example .env
if python3 -c "import cryptography" 2>/dev/null; then say python-cryptography "present on the runner"; else say python-cryptography "missing"; fi
KEY=$(python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
ADMIN_PASSWORD=$(openssl rand -hex 12)
export ADMIN_PASSWORD
for pair in "PG_PASSWORD=$(openssl rand -hex 16)" "PG_APP_PASSWORD=$(openssl rand -hex 16)" \
            "SECRET_KEY=$(openssl rand -hex 32)" "JWT_SECRET_KEY=$(openssl rand -hex 32)" \
            "ADMIN_PASSWORD=$ADMIN_PASSWORD" "ENCRYPTION_KEY=$KEY"; do
  sed -i "s|^${pair%%=*}=.*|$pair|" .env
done

step pull-app docker compose pull app

if ! step up-as-written docker compose up -d --no-build; then
  say up-error-1 "$(oneline /tmp/up-as-written.log)"
  # Workaround 1: the shipped CPU limits exceed this machine.
  printf 'OLLAMA_CPU_LIMIT=%s\nAPP_CPU_LIMIT=%s\nDB_CPU_LIMIT=%s\nREDIS_CPU_LIMIT=%s\n' "$(nproc)" "$(nproc)" "$(nproc)" 2 >> .env
  if ! step up-fewer-cpus docker compose up -d --no-build; then
    say up-error-2 "$(oneline /tmp/up-fewer-cpus.log)"
    # Workaround 2: no NVIDIA runtime.
    printf 'services:\n  app:\n    deploy:\n      resources:\n        reservations:\n          devices: !reset []\n  ollama:\n    deploy:\n      resources:\n        reservations:\n          devices: !reset []\n' > docker-compose.override.yml
    step up-no-gpu docker compose up -d --no-build || say up-error-3 "$(oneline /tmp/up-no-gpu.log)"
  fi
fi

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
if ! browser; then
  diagnose failed
  # Retry with more memory for Ollama, in case the 8 GB limit is what stopped it.
  echo 'OLLAMA_MEM_LIMIT=13g' >> .env
  docker compose up -d --no-build && healthy && browser
fi
diagnose end

for image in $(docker compose config --images | sort -u); do
  platform=$(docker buildx imagetools inspect "$image" --raw | jq -r '[.manifests[]? | select(.platform.architecture=="amd64" and .platform.os=="linux")][0].digest // empty')
  ref=$image; [ -n "$platform" ] && ref="${image%:*}@$platform"
  bytes=$(docker buildx imagetools inspect "$ref" --raw | jq '[.layers[].size] | add')
  say "size ${image##*/}" "download $((bytes / 1000000)) MB, on disk $(docker image inspect -f '{{.Size}}' "$image" | awk '{printf "%d", $1/1000000}') MB"
done
say models "$(docker compose exec -T ollama ollama list | tr -s ' ' | tr '\n' ';')"
