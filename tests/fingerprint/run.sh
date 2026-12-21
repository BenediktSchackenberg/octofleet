#!/usr/bin/env bash
# The fingerprinting integration test against real services: net-snmp's snmpd and stand-in TLS/HTTP/Redfish/RMCP
# services (tests/fingerprint/Dockerfile), and the backend's own code (backend/tests/test_fingerprint_live.py) in the
# backend image, both on a network of their own. Everything this run creates is removed at the end, also on failure.
# usage: tests/fingerprint/run.sh   (from the repository root; needs Docker)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
ID=octo-fp-$$-$RANDOM
cleanup() {
  docker rm -f "$ID-target" >/dev/null 2>&1 || true
  docker network rm "$ID" >/dev/null 2>&1 || true
}
trap cleanup EXIT
start=$(date +%s)
TARGET_IMAGE=octo-fp-target:$(cat "$ROOT"/tests/fingerprint/{Dockerfile,start.sh,services.py,snmpd.conf} | sha256sum | cut -c1-12)
docker image inspect "$TARGET_IMAGE" >/dev/null 2>&1 || docker build -q -t "$TARGET_IMAGE" "$ROOT/tests/fingerprint" >/dev/null
docker build -q -t octo-fp-backend:base "$ROOT/backend" >/dev/null
printf 'FROM octo-fp-backend:base\nUSER root\nRUN pip install --no-cache-dir -q pytest\n' |
  docker build -q -t octo-fp-backend:test - >/dev/null
echo "images ready after $(( $(date +%s) - start )) s"
docker network create "$ID" >/dev/null
docker run -d --name "$ID-target" --network "$ID" "$TARGET_IMAGE" >/dev/null
for i in $(seq 1 60); do
  docker exec "$ID-target" test -f /ready 2>/dev/null && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$ID-target")" != true ]; then docker logs "$ID-target" | tail -30; exit 1; fi
  sleep 0.5
done
docker exec "$ID-target" test -f /ready || { echo "the stand-in services did not come up"; docker logs "$ID-target" | tail -30; exit 1; }
IP=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$ID\").IPAddress}}" "$ID-target")
echo "services ready after $(( $(date +%s) - start )) s"
docker run --rm -u root --network "$ID" -e FP_TARGET="$IP" -e JWT_SECRET=fingerprint-test-only octo-fp-backend:test \
  python -m pytest tests/test_fingerprint_live.py -q -p no:cacheprovider -rs
echo "done after $(( $(date +%s) - start )) s"
