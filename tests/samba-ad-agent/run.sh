#!/usr/bin/env bash
# AD discovery through the agent against a real directory (#610): a Samba AD DC (domain EXAMPLE.TEST, COMPUTERS
# computer objects, machine accounts WS-A$ and WS-B$), TimescaleDB and the backend of this checkout, and the agent's
# own AD code (tests/samba-ad-agent/agent) bound with Kerberos as WS-A$ from its keytab, sealed. Checks: full and delta
# scans end to end, DC change and invocationId change -> full scan, removal on a full scan, failover to WS-B, no
# ticket -> readable error, a missing base DN, and a packet capture proving the agent's LDAP traffic is sealed
# (with an unsealed control query that shows the same capture would see the data).
# usage: tests/samba-ad-agent/run.sh [test|measure]   (from the repository root; needs Docker)
#   COMPUTERS=n (default 25) computer objects; `measure` prints the scan and ingest timings as JSON.
# Everything this run creates is removed at the end, also on failure.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
MODE=${1:-test}
COMPUTERS=${COMPUTERS:-25}
ID=octo-adagent-$$-$RANDOM
SHARED=$ID-shared  # volumes, not host folders: in local CI this script runs in a container on the host's Docker
SRC=$ID-src
NUGET=${SAMBA_AD_NUGET_VOLUME:-$ID-nuget}
API_KEY=samba-ad-test-agent-key
cleanup() {
  docker rm -f "$ID-dc" "$ID-db" "$ID-backend" "$ID-agent" >/dev/null 2>&1 || true
  docker network rm "$ID" >/dev/null 2>&1 || true
  docker rmi -f "$ID-backend:test" >/dev/null 2>&1 || true
  docker volume rm "$SHARED" "$SRC" >/dev/null 2>&1 || true
  [ "$NUGET" = "$ID-nuget" ] && docker volume rm "$NUGET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
start=$(date +%s)
since() { echo "$(( $(date +%s) - start )) s"; }
# images tagged by content, so an unchanged image is reused from Docker's cache
SAMBA_IMAGE=octo-samba-ad:$(cat "$ROOT/tests/samba-ad-agent/Dockerfile" "$ROOT/tests/samba-ad-agent/provision.sh" | sha256sum | cut -c1-12)
AGENT_IMAGE=octo-samba-ad-agent:$(sha256sum < "$ROOT/tests/samba-ad-agent/agent/Dockerfile" | cut -c1-12)
docker image inspect "$SAMBA_IMAGE" >/dev/null 2>&1 || docker build -q -t "$SAMBA_IMAGE" "$ROOT/tests/samba-ad-agent" >/dev/null
docker image inspect "$AGENT_IMAGE" >/dev/null 2>&1 || docker build -q -t "$AGENT_IMAGE" - < "$ROOT/tests/samba-ad-agent/agent/Dockerfile" >/dev/null
docker build -q -t "$ID-backend:test" "$ROOT/backend" >/dev/null
echo "images ready after $(since)"
docker network create "$ID" >/dev/null
docker volume create "$SHARED" >/dev/null
docker volume create "$SRC" >/dev/null
# the agent sources the test compiles, into a volume
(cd "$ROOT" && tar -c src/OctofleetAgent.Service/AgentHttp.cs src/OctofleetAgent.Service/AdDiscovery tests/samba-ad-agent/agent) |
  docker run --rm -i -v "$SRC:/src" "$AGENT_IMAGE" tar -x -C /src
# built before the test container, whose DNS is the DC's (it resolves only the test domain)
docker run --rm -v "$SRC:/src" -v "$NUGET:/root/.nuget" "$AGENT_IMAGE" \
  dotnet build -c Release -o /src/out /src/tests/samba-ad-agent/agent/SambaAgentTest.csproj > "/tmp/$ID-build.log" 2>&1 ||
  { tail -30 "/tmp/$ID-build.log"; rm -f "/tmp/$ID-build.log"; exit 1; }
rm -f "/tmp/$ID-build.log"
echo "agent test built after $(since)"
docker run -d --name "$ID-dc" --hostname dc1 --network "$ID" --network-alias dc1.example.test \
  -e COMPUTERS="$COMPUTERS" --cap-add SYS_ADMIN -v "$SHARED:/shared" "$SAMBA_IMAGE" >/dev/null
docker run -d --name "$ID-db" --network "$ID" --network-alias db -e POSTGRES_PASSWORD=samba-ad-test-only \
  -e POSTGRES_DB=inventory -e TIMESCALEDB_TELEMETRY=off --shm-size 512m \
  timescale/timescaledb:2.31.0-pg16@sha256:322ae364eca3321cf2a48f1ef31213b87843413b3cf8feeebf54e999a26bb731 >/dev/null
for _ in $(seq 1 60); do docker exec "$ID-db" pg_isready -U postgres -d inventory -h 127.0.0.1 >/dev/null 2>&1 && break; sleep 1; done
sleep 2
cat "$ROOT/backend/schema-full.sql" "$ROOT/backend/schema/e33-content-lifecycle.sql" |
  docker exec -i "$ID-db" psql -q -v ON_ERROR_STOP=1 -U postgres -d inventory >/dev/null
DB_URL="postgresql://postgres:samba-ad-test-only@db:5432/inventory"
docker run -d --name "$ID-backend" --network "$ID" --network-alias backend -e DATABASE_URL="$DB_URL" \
  -e JWT_SECRET=samba-ad-test-only-jwt -e ADMIN_PASSWORD="Samba-Test-Admin-2026!" -e API_KEY="$API_KEY" -e MSRC_SYNC=off -e AGENT_RELEASE_MIRROR=off \
  -e VULNERABILITY_SCHEDULE_DEFAULT=off -e VULNERABILITY_AUTOSCAN_DELAY=86400 -e NVD_API_URL=http://127.0.0.1:9 \
  -e NVD_FEED_URL=http://127.0.0.1:9 -e CVE_ORG_URL=http://127.0.0.1:9 -e CVE_ORG_RELEASES=http://127.0.0.1:9 \
  -e OSV_BUCKET_URL=http://127.0.0.1:9 -e OSV_API_URL=http://127.0.0.1:9 -e KEV_URL=http://127.0.0.1:9 \
  "$ID-backend:test" >/dev/null
for _ in $(seq 1 90); do
  docker exec "$ID-backend" curl -sf http://localhost:8080/health >/dev/null 2>&1 && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$ID-backend")" != true ]; then docker logs "$ID-backend" | tail -30; exit 1; fi
  sleep 1
done
# the discovery nodes as the inventory reports them: domain-joined Windows nodes, online
docker exec -i "$ID-db" psql -q -v ON_ERROR_STOP=1 -U postgres -d inventory >/dev/null <<'SQL'
INSERT INTO nodes (node_id, hostname, os_name, last_seen) VALUES ('WS-A', 'ws-a', 'Windows 11 Enterprise', now()),
                                                              ('WS-B', 'ws-b', 'Windows 11 Enterprise', now());
INSERT INTO system_current (node_id, domain, is_domain_joined)
  SELECT id, 'example.test', true FROM nodes WHERE node_id IN ('WS-A', 'WS-B');
SQL
echo "backend ready after $(since)"
for _ in $(seq 1 900); do
  docker exec "$ID-dc" test -f /ready 2>/dev/null && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$ID-dc")" != true ]; then docker logs "$ID-dc" | tail -30; exit 1; fi
  sleep 1
done
docker exec "$ID-dc" test -f /ready || { echo "the DC did not come up"; docker logs "$ID-dc" | tail -30; exit 1; }
DC_IP=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$ID\").IPAddress}}" "$ID-dc")
docker logs "$ID-dc" | grep provisioned || true
echo "DC ready after $(since)"
# the agent: Kerberos as the machine accounts (keytabs from the DC), the test, the capture of its LDAP traffic
docker run --name "$ID-agent" --network "$ID" --dns "$DC_IP" --cap-add NET_RAW --cap-add NET_ADMIN \
  -v "$SHARED:/shared:ro" -v "$SRC:/src" -e MODE="$MODE" -e COMPUTERS="$COMPUTERS" \
  -e SAMBA_DC=dc1.example.test -e SAMBA_ADMIN_PASS='Adm1n-Test-Only-2026!' -e BACKEND_URL=http://backend:8080 \
  -e API_KEY="$API_KEY" -e DB_URL="Host=db;Username=postgres;Password=samba-ad-test-only;Database=inventory" \
  "$AGENT_IMAGE" bash -c '
set -euo pipefail
cat > /etc/krb5.conf <<KRB
[libdefaults]
  default_realm = EXAMPLE.TEST
  dns_lookup_kdc = false
  rdns = false
  dns_canonicalize_hostname = false
[realms]
  EXAMPLE.TEST = {
    kdc = dc1.example.test
  }
KRB
kinit -k -t /shared/ws-a.keytab "WS-A\$@EXAMPLE.TEST"
kinit -k -t /shared/ws-b.keytab -c /tmp/ws-b.ccache "WS-B\$@EXAMPLE.TEST"
export LDAPSASL_NOCANON=on LDAPTLS_REQCERT=never
if [ "$MODE" = measure ]; then LDAPSASL_SECPROPS=minssf=56 dotnet /src/out/SambaAgentTest.dll measure; exit; fi
tcpdump -i any -U -s 0 -w /tmp/agent.pcap tcp port 389 2>/dev/null & capture=$!
sleep 1
rc=0; LDAPSASL_SECPROPS=minssf=56 dotnet /src/out/SambaAgentTest.dll test || rc=$?
sleep 1; kill $capture; wait $capture 2>/dev/null || true
# sealing: the operatingSystem of PC-00002 must not appear in the agent'"'"'s traffic ...
sealed=$(grep -c -a MARKER-OS-7F3A9C /tmp/agent.pcap || true)
# ... while a query signed only (GSSAPI integrity, maxssf=1) shows it in the same kind of capture
tcpdump -i any -U -s 0 -w /tmp/control.pcap tcp port 389 2>/dev/null & capture=$!
sleep 1
ldapsearch -Q -Y GSSAPI -O minssf=1,maxssf=1 -H ldap://dc1.example.test -b "OU=Workstations,DC=example,DC=test" \
  "(cn=PC-00002)" operatingSystem > /tmp/control.txt
sleep 1; kill $capture; wait $capture 2>/dev/null || true
control=$(grep -c -a MARKER-OS-7F3A9C /tmp/control.pcap || true)
packets=$(tcpdump -r /tmp/agent.pcap 2>/dev/null | wc -l)
if [ "$sealed" = 0 ] && [ "$control" != 0 ] && grep -q MARKER-OS-7F3A9C /tmp/control.txt && [ "$packets" -gt 20 ]; then
  echo "PASS  sealed: the agent'"'"'s LDAP traffic ($packets packets) never shows an attribute value; a signed-only query shows it ($control)"
else
  echo "FAIL  sealing: marker in the agent'"'"'s traffic $sealed times, in the signed-only control $control times, $packets packets"; rc=1
fi
exit $rc'
echo "done after $(since)"
