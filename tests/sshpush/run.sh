#!/usr/bin/env bash
# The client push integration test against a real OpenSSH server (tests/sshpush/Dockerfile) with the backend's own
# code (backend/tests/test_push_keys_live.py) in the backend image, both on a network of their own. Everything this
# run creates is removed at the end, also on failure.
# usage: tests/sshpush/run.sh   (from the repository root; needs Docker)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
ID=octo-sshpush-$$-$RANDOM
cleanup() {
  docker rm -f "$ID-target" >/dev/null 2>&1 || true
  docker network rm "$ID" >/dev/null 2>&1 || true
}
trap cleanup EXIT
start=$(date +%s)
TARGET_IMAGE=octo-sshpush-target:$(cat "$ROOT"/tests/sshpush/{Dockerfile,start.sh} | sha256sum | cut -c1-12)
docker image inspect "$TARGET_IMAGE" >/dev/null 2>&1 || docker build -q -t "$TARGET_IMAGE" "$ROOT/tests/sshpush" >/dev/null
docker build -q -t octo-sshpush-backend:base "$ROOT/backend" >/dev/null
printf 'FROM octo-sshpush-backend:base\nUSER root\nRUN pip install --no-cache-dir -q pytest\n' |
  docker build -q -t octo-sshpush-backend:test - >/dev/null
echo "images ready after $(( $(date +%s) - start )) s"
docker network create "$ID" >/dev/null
# the target also by a host name (Docker's DNS on this network): the scope check resolves it
docker run -d --name "$ID-target" --network "$ID" --network-alias srv-push-01.example.com "$TARGET_IMAGE" >/dev/null
for i in $(seq 1 60); do
  docker exec "$ID-target" test -f /ready 2>/dev/null && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$ID-target")" != true ]; then docker logs "$ID-target" | tail -30; exit 1; fi
  sleep 0.5
done
docker exec "$ID-target" test -f /ready || { echo "sshd did not come up"; docker logs "$ID-target" | tail -30; exit 1; }
IP=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$ID\").IPAddress}}" "$ID-target")
echo "sshd ready after $(( $(date +%s) - start )) s"
docker run --rm -u root --network "$ID" -v "$ROOT/linux-agent:/linux-agent:ro" -e SSH_TARGET="$IP" -e SSH_TARGET_NAME=srv-push-01.example.com -e JWT_SECRET=sshpush-test-only octo-sshpush-backend:test \
  python -m pytest tests/test_push_keys_live.py -q -p no:cacheprovider -rs
echo "done after $(( $(date +%s) - start )) s"
