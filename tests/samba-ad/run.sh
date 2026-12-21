#!/usr/bin/env bash
# The discovery integration test against a real directory: a Samba AD DC (tests/samba-ad/Dockerfile, domain
# EXAMPLE.TEST provisioned at start, LDAPS with a certificate from a per-run test CA) and the backend's own code
# (backend/tests/test_samba_ad.py) in the backend image, both on a network of their own. The test resolves names
# through the DC's DNS (DNS SRV for the DC lookup). Everything this run creates is removed at the end, also on failure.
# usage: tests/samba-ad/run.sh   (from the repository root; needs Docker)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
ID=octo-samba-$$-$RANDOM
TLS=$ID-tls  # a volume, not a host folder: in local CI this script runs in a container on the host's Docker
cleanup() {
  docker rm -f "$ID-dc" >/dev/null 2>&1 || true
  docker network rm "$ID" >/dev/null 2>&1 || true
  docker volume rm "$TLS" >/dev/null 2>&1 || true
}
trap cleanup EXIT
start=$(date +%s)
# image tags by content, so an unchanged image is reused from Docker's cache
SAMBA_IMAGE=octo-samba-ad:$(cat "$ROOT/tests/samba-ad/Dockerfile" "$ROOT/tests/samba-ad/provision.sh" | sha256sum | cut -c1-12)
docker image inspect "$SAMBA_IMAGE" >/dev/null 2>&1 || docker build -q -t "$SAMBA_IMAGE" "$ROOT/tests/samba-ad" >/dev/null
docker build -q -t octo-samba-ad-backend:base "$ROOT/backend" >/dev/null
# the backend image with pytest (the test container's DNS is the DC's, which resolves only the test domain)
printf 'FROM octo-samba-ad-backend:base\nUSER root\nRUN pip install --no-cache-dir -q pytest\n' |
  docker build -q -t octo-samba-ad-backend:test - >/dev/null
echo "images ready after $(( $(date +%s) - start )) s"
docker volume create "$TLS" >/dev/null
docker run --rm -i -u root -v "$TLS:/tls" octo-samba-ad-backend:test python - /tls < "$ROOT/tests/samba-ad/make_tls.py"
docker network create "$ID" >/dev/null
docker run -d --name "$ID-dc" --hostname dc1 --network "$ID" --network-alias dc1.example.test \
  --cap-add SYS_ADMIN -v "$TLS:/tls:ro" "$SAMBA_IMAGE" >/dev/null
for i in $(seq 1 120); do
  docker exec "$ID-dc" test -f /ready 2>/dev/null && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$ID-dc")" != true ]; then docker logs "$ID-dc" | tail -30; exit 1; fi
  sleep 1
done
docker exec "$ID-dc" test -f /ready || { echo "the DC did not come up"; docker logs "$ID-dc" | tail -30; exit 1; }
IP=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$ID\").IPAddress}}" "$ID-dc")
echo "DC ready after $(( $(date +%s) - start )) s"
docker run --rm -u root --network "$ID" --dns "$IP" -e SAMBA_AD_IP="$IP" -e SAMBA_AD_CA=/tls/ca.pem \
  -e JWT_SECRET=samba-ad-test-only -v "$TLS:/tls:ro" octo-samba-ad-backend:test \
  python -m pytest tests/test_samba_ad.py -q -p no:cacheprovider -rs
echo "done after $(( $(date +%s) - start )) s"
