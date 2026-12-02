#!/usr/bin/env bash
# Times GET /api/v1/patches/fleet against a running backend (median of RUNS requests per query).
#   API_URL=http://localhost:8080 ADMIN_PASSWORD=... tests/perf/bench_fleet_updates.sh [runs]
# Run it inside the backend's network (e.g. with `docker run --network container:<forwarder>`).
set -euo pipefail
RUNS="${1:-5}"
API="${API_URL:-http://localhost:8080}/api/v1"
TOKEN=$(curl -sf "$API/auth/login" -H 'Content-Type: application/json' \
  -d "{\"username\":\"${ADMIN_USER:-admin}\",\"password\":\"$ADMIN_PASSWORD\"}" | sed -E 's/.*"access_token":"([^"]+)".*/\1/')
for query in "limit=100" "limit=100&offset=9900" "limit=500&sort=hostname&dir=asc" "os=windows&security=1&limit=100" \
             "q=perf-00042&limit=100" "stale_days=7&limit=100"; do
  times=()
  for _ in $(seq "$RUNS"); do
    times+=("$(curl -s -o /dev/null -w '%{time_total}' -H "Authorization: Bearer $TOKEN" "$API/patches/fleet?$query")")
  done
  median=$(printf '%s\n' "${times[@]}" | sort -n | awk '{a[NR]=$1} END {print a[int((NR+1)/2)]}')
  echo "fleet?$query  median ${median}s  (${times[*]})"
done
