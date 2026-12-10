#!/usr/bin/env bash
# One load run against a throwaway stack: the simulator (agent_sim.py) in a container on the stack's network,
# and every 5 s a sample of the backend and the database into samples.csv.
#
#   STACK=<compose project> CONFIRM_DISPOSABLE_STACK=<same project> OUT=<dir> AGENT_KEY=... \
#     ADMIN_PASSWORD=... tests/perf/run_load.sh [agent_sim.py args]
#
# Expects the containers <STACK>-backend-1 and <STACK>-db-1 on the network <STACK>-net (docker compose -p
# <STACK>), the database with pg_stat_statements loaded (else that part stays empty). SIM_CPUS (default 1.5)
# limits the simulator. LIVE_HEALTH_URL, if set, is timed once a minute (the load must not slow other servers
# on the same machine). Writes OUT/sim.json, sim.txt, samples.csv, top_statements.csv, backend_errors.txt.
set -u
: "${STACK:?}" "${OUT:?}" "${AGENT_KEY:?}"
HERE=$(cd "$(dirname "$0")" && pwd)
NET=$STACK-net BE=$STACK-backend-1 DB=$STACK-db-1 SIM=$STACK-sim
if [[ ! "$STACK" =~ ^[a-z0-9][a-z0-9_-]*$ || "${CONFIRM_DISPOSABLE_STACK:-}" != "$STACK" ]]; then
  echo "Set CONFIRM_DISPOSABLE_STACK to the exact disposable Compose project name ($STACK)" >&2
  exit 2
fi
for container in "$BE" "$DB"; do
  project=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$container" 2>/dev/null) || {
    echo "Missing Compose container: $container" >&2; exit 2;
  }
  if [[ "$project" != "$STACK" ]]; then
    echo "Refusing to use $container: Compose project is $project, expected $STACK" >&2
    exit 2
  fi
done
if docker container inspect "$SIM" >/dev/null 2>&1; then
  echo "Refusing to remove existing container $SIM; choose another project or remove it yourself" >&2
  exit 2
fi
mkdir -p "$OUT"
psql() { docker exec "$DB" psql -U octofleet -d inventory -AtqX -F, -c "$1" 2>/dev/null; }

docker image inspect octo-load-sim:1 >/dev/null 2>&1 || \
  printf 'FROM python:3.11-slim\nRUN pip install -q aiohttp==3.11.18\n' | docker build -q -t octo-load-sim:1 - >/dev/null

psql "SELECT pg_stat_statements_reset()" >/dev/null
LOGSINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)

sample() {
  echo "t,backend_cpu,backend_mem_mb,db_cpu,db_mem_mb,sim_cpu,sim_mem_mb,db_active,db_idle,db_idle_tx,db_total,db_lock_waits,backend_tcp_estab,backend_fds,health_ms,live_health_s,load1"
  local last_live=0 live=""
  while [ ! -e "$OUT/.stop" ]; do
    local t0=$(date +%s)
    local st
    st=$(docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' "$BE" "$DB" "$SIM" 2>/dev/null)
    cpu() { awk -v n="$1" '$1==n {gsub("%","",$2); print $2}' <<< "$st"; }
    mem() { awk -v n="$1" '$1==n {v=$3; u=v; gsub(/[0-9.]/,"",u); gsub(/[A-Za-z]/,"",v); if (u=="GiB") v*=1024; if (u=="KiB") v/=1024; printf "%.0f", v}' <<< "$st"; }
    local conns=$(psql "SELECT count(*) FILTER (WHERE state='active'), count(*) FILTER (WHERE state='idle'),
                        count(*) FILTER (WHERE state LIKE 'idle in transaction%'), count(*)
                        FROM pg_stat_activity WHERE datname='inventory' AND pid <> pg_backend_pid()")
    local locks=$(psql "SELECT count(*) FROM pg_locks WHERE NOT granted")
    local estab=$(docker exec "$BE" sh -c "cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk '\$4==\"01\"' | wc -l" 2>/dev/null)
    local fds=$(docker exec "$BE" sh -c 'ls /proc/1/fd | wc -l' 2>/dev/null)
    local h=$(docker exec "$STACK-probe" curl -s -o /dev/null -m 30 -w '%{time_total}' http://backend:8080/health 2>/dev/null)
    if [ -n "${LIVE_HEALTH_URL:-}" ] && (( t0 - last_live >= 60 )); then
      live=$(curl -s -o /dev/null -m 10 -w '%{time_total}' "$LIVE_HEALTH_URL"); last_live=$t0
      awk -v l="$live" 'BEGIN {exit !(l > 1)}' && echo "$(date -u +%T) live /health ${live}s" >> "$OUT/live_health_slow.txt"
    else live=""; fi
    echo "$t0,$(cpu $BE),$(mem $BE),$(cpu $DB),$(mem $DB),$(cpu $SIM),$(mem $SIM),$conns,$locks,$estab,$fds,$(awk -v h="$h" 'BEGIN{printf "%.0f", h*1000}'),$live,$(cut -d' ' -f1 /proc/loadavg)"
    local spent=$(( $(date +%s) - t0 )); (( spent < 5 )) && sleep $(( 5 - spent ))
  done
}
rm -f "$OUT/.stop"
sample > "$OUT/samples.csv" &
SAMPLER=$!

docker run --name "$SIM" --network "$NET" --cpus "${SIM_CPUS:-1.5}" --ulimit nofile=65536:65536 \
  -e AGENT_KEY -e ADMIN_PASSWORD -v "$HERE/agent_sim.py:/sim/agent_sim.py:ro" -v "$(cd "$OUT" && pwd):/out" \
  octo-load-sim:1 python -u /sim/agent_sim.py --api http://backend:8080 --out /out "$@" 2>&1 | tee "$OUT/sim.log"
RC=${PIPESTATUS[0]}
docker rm -f "$SIM" >/dev/null 2>&1
touch "$OUT/.stop"; wait "$SAMPLER"; rm -f "$OUT/.stop"

psql "SELECT calls, round(total_exec_time::numeric,0) AS total_ms, round(mean_exec_time::numeric,2) AS mean_ms, rows,
             regexp_replace(left(query, 300), '[\n\r,]+', ' ', 'g') FROM pg_stat_statements
      WHERE dbid = (SELECT oid FROM pg_database WHERE datname='inventory') ORDER BY total_exec_time DESC LIMIT 30" \
  > "$OUT/top_statements.csv"
# Error lines of the backend by kind (counts only, never the log itself)
docker logs --since "$LOGSINCE" "$BE" 2>&1 | grep -E 'ERROR|Traceback|Exception|WARNING' \
  | grep -oE '(ERROR|WARNING)|[A-Za-z]+(Error|Exception|Timeout)\b' | sort | uniq -c | sort -rn | head -30 > "$OUT/backend_errors.txt"
exit "$RC"
