#!/usr/bin/env bash
# The Linux agent's goodbye, end to end: the real agent.sh and uninstall.sh in a Debian container against a CI stack
# of this worktree (docker-compose.ci.yml, test-only credentials). The agent pushes its inventory (the node appears)
# and claims its goodbye secret; a neighbor row sees its MAC (Discovered: not listed, it has an agent); uninstall.sh
# runs: the node is "Agent removed on the device", not deleted, and Discovered lists the device again. A second
# goodbye (replay) is refused; the prerm hook on "upgrade" sends none.
# usage: tests/agentgoodbye/run.sh   (from the repository root; needs Docker; removes everything it created)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
P=octo-goodbye-$$
# the agent key of the CI stack (docker-compose.ci.yml), a throw-away test value
AGENT_KEY=${INVENTORY_API_KEY:-ci-test-api-key}
C="docker compose -p $P -f docker-compose.ci.yml -f $ROOT/tests/agentgoodbye/.override-$$.yml"
cleanup() {
  docker rm -f "$P-host" >/dev/null 2>&1 || true
  (cd "$ROOT" && $C down -v --remove-orphans >/dev/null 2>&1) || true
  rm -f "$ROOT/tests/agentgoodbye/.override-$$.yml"
}
trap cleanup EXIT
printf 'services:\n  backend:\n    ports: !reset []\n  frontend:\n    ports: !reset []\nnetworks:\n  default:\n    name: %s-net\n' "$P" \
  > "$ROOT/tests/agentgoodbye/.override-$$.yml"
cd "$ROOT"
$C up -d --build backend >/dev/null 2>&1
docker run -d --name "$P-host" --network "$P-net" -v "$ROOT/linux-agent:/src:ro" debian:12-slim sleep infinity >/dev/null
docker exec "$P-host" sh -c 'apt-get -qq update >/dev/null && apt-get -qq install -y curl jq bc iproute2 procps >/dev/null 2>&1
  printf "#!/bin/sh\nexit 0\n" > /usr/local/bin/systemctl && chmod 755 /usr/local/bin/systemctl'  # no systemd in the container
for i in $(seq 1 60); do docker exec "$P-host" curl -sf http://backend:8080/health >/dev/null && break; sleep 3; done
# installed as an admin does it: install.sh from the server, which takes the agent, its unit and the uninstaller from the
# server (checked against /linux/latest) - uninstall.sh must land next to the agent
docker exec -e AGENT_KEY="$AGENT_KEY" "$P-host" bash -c 'curl -fsS http://backend:8080/api/v1/agent/releases/linux/install.sh -o /root/install.sh &&
  bash /root/install.sh --api-url http://backend:8080 --api-key "$AGENT_KEY" --node-id srv-goodbye-01 --ascii > /root/install.log 2>&1' \
  || { docker exec "$P-host" tail -20 /root/install.log; echo "FAIL: install.sh from the server failed"; exit 1; }
docker exec "$P-host" test -x /opt/octofleet-agent/uninstall.sh || { echo "FAIL: install.sh did not install uninstall.sh"; exit 1; }
docker exec "$P-host" grep -q 'opt/octofleet-agent/uninstall.sh' /root/install.log || { echo "FAIL: install.sh does not name the uninstaller"; exit 1; }
docker exec "$P-host" install -m 755 /src/prerm.sh /opt/octofleet-agent/
sql() { $C exec -T db psql -qtA -U octofleet inventory -c "$1"; }
api() { docker exec "$P-host" curl -s -H "Authorization: Bearer $TOKEN" "http://backend:8080$1"; }
TOKEN=$(docker exec "$P-host" curl -s -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"ci-test-admin-password-2026"}' http://backend:8080/api/v1/auth/login | jq -r .access_token)
fail() { echo "FAIL: $*"; exit 1; }

docker exec "$P-host" /opt/octofleet-agent/agent.sh push > "/tmp/claude-1000/$P-push.log" 2>&1 || tail -5 "/tmp/claude-1000/$P-push.log"
[ "$(sql "SELECT count(*) FROM nodes WHERE node_id = 'srv-goodbye-01'")" = 1 ] || fail "the node did not appear"
docker exec "$P-host" test -s /opt/octofleet-agent/goodbye.secret || fail "no goodbye secret was claimed"
MAC=$(sql "SELECT regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') FROM network_current nc JOIN nodes n ON n.id = nc.node_id,
           jsonb_array_elements(nc.adapters) a WHERE n.node_id = 'srv-goodbye-01' AND a->>'macAddress' IS NOT NULL
           AND a->>'macAddress' !~ '^(00[:-]?){5}00$' LIMIT 1")
[ -n "$MAC" ] || fail "the inventory has no MAC"
sql "INSERT INTO discovery_hosts (identity_key, source, mac, ip, last_seen) VALUES ('neighbor:$MAC', 'neighbor', '$MAC', '192.0.2.71', now())"
[ "$(api /api/v1/discovered | jq '[.rows[] | select(.mac == "'"$MAC"'")] | length')" = 0 ] || fail "listed while it has an agent"

# an upgrade's prerm says nothing; uninstall.sh says goodbye
cp_secret=$(docker exec "$P-host" cat /opt/octofleet-agent/goodbye.secret)
docker exec "$P-host" /opt/octofleet-agent/prerm.sh upgrade
[ "$(sql "SELECT agent_removed_at IS NULL FROM nodes WHERE node_id = 'srv-goodbye-01'")" = t ] || fail "the upgrade said goodbye"
start=$(date +%s%N)
docker exec "$P-host" /opt/octofleet-agent/uninstall.sh >/dev/null
echo "uninstall.sh took $(( ($(date +%s%N) - start) / 1000000 )) ms"
docker exec "$P-host" test ! -e /opt/octofleet-agent || fail "uninstall.sh left the agent"
[ "$(sql "SELECT removal_state || ' ' || (agent_removed_at IS NOT NULL) FROM nodes WHERE node_id = 'srv-goodbye-01'")" = "uninstalled true" ] \
  || fail "the node is not marked"
[ "$(sql "SELECT count(*) FROM audit_log WHERE action = 'node.agent_removed'")" = 1 ] || fail "not audited"
[ "$(api /api/v1/discovered | jq -r '[.rows[] | select(.mac == "'"$MAC"'")][0].agent_removed.at // empty' | cut -c1-4)" != "" ] \
  || fail "the device is not listed again with the note"
code=$(docker exec "$P-host" curl -s -o /dev/null -w '%{http_code}' -X POST -H "X-API-Key: $AGENT_KEY" \
  -H "X-Octofleet-Goodbye: $cp_secret" http://backend:8080/api/v1/agent/removed/srv-goodbye-01)
[ "$code" = 403 ] || fail "a replayed goodbye answered $code"
echo "agent goodbye: 6 checks passed"
