#!/usr/bin/env bash
# Live data pacing of linux-agent/agent.sh, as the Windows agent does it: the server's answer to a live
# data push says when to come back ({"watched": bool, "intervalSeconds": n}). Not watched: only the
# performance data, at the node's interval, no process list and no agent logs (not even collected).
# Opening the live view wakes the agent through the long-poll (kind "live"): it pushes at once and
# then every 5 s while the view is open. Servers that answer without the two fields keep the old pace.
# curl is a fake command; the main loop's live data block runs against a simulated server and clock.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

for fn in push_live_data live_apply_pacing live_after_push long_poll_kinds long_poll_once long_poll_loop; do
    # (push_live_data holds a here-document whose JSON ends with "}" in column 1: not its end)
    eval "$(awk -v f="$fn" '$0 ~ "^" f "\\(\\) \\{" { p = 1 } p { print } p && /<< *EOF$/ { h = 1 } p && /^EOF$/ { h = 0 } p && !h && /^}$/ { exit }' "$AGENT")"
    declare -F "$fn" >/dev/null || echo "NOTE  $fn not found in $AGENT"
done
BLOCK=$(awk '/^        # Push live data/ { p = 1 } /^        # Push inventory/ { p = 0 } p' "$AGENT")
[[ -n "$BLOCK" ]] || { echo "the live data block of the main loop was not found in $AGENT"; exit 2; }

debug() { :; }
info() { echo "INFO $*" >> "$WORK/log"; }
warn() { echo "WARN $*" >> "$WORK/log"; }
: > "$WORK/log"

LIVE_DATA_INTERVAL=5 LIVE_SERVER_PACES=0 LIVE_WATCHED=0 LIVE_PACE=5
# pace BODY: applies an answer, prints "<server paces> <watched> <seconds>"
pace() { live_apply_pacing "$1"; echo "$LIVE_SERVER_PACES $LIVE_WATCHED $LIVE_PACE"; }
reset_pace() { LIVE_SERVER_PACES=0 LIVE_WATCHED=0 LIVE_PACE=5; }

# 1. The answer's pacing
reset_pace
check "not watched: the server's interval (300 s), only performance data" [ "$(pace '{"status":"ok","watched":false,"intervalSeconds":300}')" = "1 0 300" ]
check "watched: 5 s, everything" [ "$(pace '{"watched":true,"intervalSeconds":5}')" = "1 1 5" ]
check "60.0 counts as 60" [ "$(pace '{"watched":false,"intervalSeconds":60.0}')" = "1 0 60" ]
check "below 5 s: 5 s" [ "$(pace '{"watched":true,"intervalSeconds":1}')" = "1 1 5" ]
check "0 and negative: 5 s" [ "$(pace '{"watched":false,"intervalSeconds":0}')" = "1 0 5" -a "$(pace '{"watched":false,"intervalSeconds":-30}')" = "1 0 5" ]
check "above an hour: 3600 s" [ "$(pace '{"watched":false,"intervalSeconds":86400}')" = "1 0 3600" ]
check "a huge number: 3600 s" [ "$(pace '{"watched":false,"intervalSeconds":1e300}')" = "1 0 3600" ]
LIVE_DATA_INTERVAL=7
for body in '{"status":"ok"}' '{"watched":false}' '{"intervalSeconds":300}' \
            '{"watched":"false","intervalSeconds":300}' '{"watched":false,"intervalSeconds":"300"}' \
            '{"watched":false,"intervalSeconds":30.5}' '{"watched":null,"intervalSeconds":300}' \
            '<html>proxy error</html>' '' '[1,2]' 'null' '{"watched":false,"intervalSeconds":300'; do
    reset_pace; LIVE_SERVER_PACES=1 LIVE_PACE=300
    check "no pacing in ${body:-an empty answer}: everything every LIVE_DATA_INTERVAL s" [ "$(pace "$body")" = "0 0 7" ]
done
LIVE_DATA_INTERVAL=5

: > "$WORK/log"; reset_pace
live_apply_pacing '{"watched":false,"intervalSeconds":300}'
live_apply_pacing '{"watched":false,"intervalSeconds":300}'
check "not watched from the start: nothing logged" [ ! -s "$WORK/log" ]
live_apply_pacing '{"watched":true,"intervalSeconds":5}'
live_apply_pacing '{"watched":true,"intervalSeconds":5}'
live_apply_pacing '{"watched":false,"intervalSeconds":300}'
check "logged once when the live view opens" [ "$(grep -c 'Live view opened: sending everything every 5 s' "$WORK/log")" = 1 ]
check "... and once when it closes" [ "$(grep -c 'Live view closed: sending performance data every 300 s' "$WORK/log")" = 1 ]
check "... nothing else" [ "$(wc -l < "$WORK/log")" = 2 ]

# 2. The push: what is collected and sent, and the answer applied
mkdir -p "$WORK/bin"
# curl: saves the payload (after -d), prints $CURL_BODY and the -w line with $CURL_CODE; exit $CURL_EXIT
cat > "$WORK/bin/curl" <<'EOF'
#!/bin/bash
[ "${CURL_EXIT:-0}" != 0 ] && exit "$CURL_EXIT"
while [ $# -gt 0 ]; do [ "$1" = -d ] && printf '%s' "$2" > "$WORK/payload"; shift; done
printf '%s\n%s' "$CURL_BODY" "$CURL_CODE"
EOF
chmod +x "$WORK/bin/curl"
export WORK CURL_BODY CURL_CODE CURL_EXIT
collect_live_metrics() { echo '{"cpuPercent": 1.5, "memoryPercent": 20.0, "diskPercent": 30}'; }
collect_live_processes() { echo processes >> "$WORK/collected"; LIVE_PROCESSES='[{"name":"bash","pid":1,"cpuPercent":0.0,"memoryMb":1.0,"userName":"root"}]'; }
collect_live_network() { echo '[{"name":"eth0","linkUp":true}]'; }
collect_agent_logs() { echo logs >> "$WORK/collected"; echo '[{"message":"started"}]'; }
refresh_logged_on_users() { :; }
LOGGED_ON_USERS='[]' NODE_ID=node-1 API_URL=http://server.invalid API_KEY=k LIVE_PROC_SAMPLE="1 2:3:4"
# push CODE BODY [CURL_EXIT]: one push, sets RC; the payload in $WORK/payload, collectors in $WORK/collected
push() {
    rm -f "$WORK/payload"; : > "$WORK/collected"
    CURL_CODE=$1 CURL_BODY=$2 CURL_EXIT=${3:-0}
    PATH="$WORK/bin:$PATH" push_live_data; RC=$?
}
has() { jq -e "$1" "$WORK/payload" >/dev/null 2>&1; }

reset_pace; LIVE_SERVER_PACES=1 LIVE_WATCHED=0 LIVE_PACE=300
push 200 '{"status":"ok","watched":false,"intervalSeconds":300}'
check "not watched: sent" [ "$RC" = 0 ]
check "not watched: the payload is valid JSON with the metrics, network and logged-on users" \
    has '.nodeId == "node-1" and .metrics.cpuPercent == 1.5 and (.network | length) == 1 and .loggedOnUsers == []'
check "not watched: no process list in the payload" has 'has("processes") | not'
check "not watched: no agent logs in the payload" has 'has("agentLogs") | not'
check "not watched: neither collected" [ ! -s "$WORK/collected" ]
check "not watched: the next full push takes a new CPU baseline" [ -z "$LIVE_PROC_SAMPLE" ]
check "not watched: next push after 300 s" [ "$LIVE_PACE" = 300 -a "$LIVE_WATCHED" = 0 ]

push 200 '{"status":"ok","watched":true,"intervalSeconds":5}'
check "the answer says watched: from the next push on everything every 5 s" [ "$LIVE_WATCHED" = 1 -a "$LIVE_PACE" = 5 ]
push 200 '{"status":"ok","watched":true,"intervalSeconds":5}'
check "watched: the process list and the agent logs are sent" \
    has '(.processes | length) == 1 and .processes[0].name == "bash" and (.agentLogs | length) == 1 and .metrics.diskPercent == 30'
check "watched: both collected" [ "$(sort "$WORK/collected" | tr '\n' ' ')" = "logs processes " ]

reset_pace
push 200 '{"status":"ok","processesStored":20}'
check "older server (no pacing in the answer): everything, as before" has 'has("processes") and has("agentLogs")'
check "... every LIVE_DATA_INTERVAL s" [ "$LIVE_PACE" = 5 -a "$LIVE_SERVER_PACES" = 0 ]

LIVE_SERVER_PACES=1 LIVE_WATCHED=0 LIVE_PACE=300
push 500 '{"detail":"error"}'
check "HTTP 500: failed (1), back to everything every 5 s" [ "$RC" = 1 -a "$LIVE_PACE" = 5 -a "$LIVE_SERVER_PACES" = 0 ]
LIVE_SERVER_PACES=1 LIVE_WATCHED=0 LIVE_PACE=300
push 000 '' 7
check "server not reachable: failed (1), back to everything every 5 s" [ "$RC" = 1 -a "$LIVE_PACE" = 5 -a "$LIVE_SERVER_PACES" = 0 ]
LIVE_SERVER_PACES=1 LIVE_WATCHED=0 LIVE_PACE=300
push 404 '{"detail":"Node not found"}'
check "404: the node is unknown (4), the pacing stays (the main loop pauses)" [ "$RC" = 4 -a "$LIVE_PACE" = 300 ]

# 3. The long-poll asks for live and passes it on
BIN2="$WORK/bin2"; mkdir -p "$BIN2"
cat > "$BIN2/curl" <<'EOF'
#!/bin/bash
echo "$*" >> "$WORK/calls"
printf '%s\n%s' "$LP_BODY" 200
EOF
chmod +x "$BIN2/curl"
export LP_BODY
LONG_POLL_SECONDS=55 LONG_POLL_RETRY_INTERVAL=15 LONG_POLL_RECHECK_INTERVAL=3600 LONG_POLL_FALLBACK_INTERVAL=600
check "the long-poll kinds include live" grep -qw live <<< "$(long_poll_kinds 2>/dev/null)"
: > "$WORK/calls"; LP_BODY='{"wake":["live"]}'
out=$(PATH="$BIN2:$PATH" long_poll_once)
check "the request asks for live" grep -q 'kinds=jobs,terminal,live&' "$WORK/calls"
check "a live wake-up is passed on" [ "$out" = live ]
DIR="$WORK/wake"; mkdir -p "$DIR"
sleep() { ls "$DIR" | tr '\n' ' ' >> "$WORK/seen"; echo >> "$WORK/seen"; rm -f "$DIR/jobs" "$DIR/terminal" "$DIR/live"; }
: > "$WORK/seen"; LP_BODY='{"wake":["live"]}'
PATH="$BIN2:$PATH" long_poll_loop "$DIR" 1
check "the long-poll loop leaves a live file for the main loop" grep -q '^active live $' "$WORK/seen"
unset -f sleep

# 4. The main loop: the server paces, opening the live view wakes the agent
# simulate SECONDS OPEN CLOSE: the live view is open from second OPEN to CLOSE (the server wakes the
# agent at OPEN); prints "<second> <full|perf>" per push
simulate() {
    local seconds=$1 open=$2 close=$3
    local now last_live=0 live_paused=0 live_rc live_next push_first=0 push_due
    wake_dir="$WORK/sim"; rm -rf "$wake_dir"; mkdir -p "$wake_dir"
    LIVE_SERVER_PACES=0 LIVE_WATCHED=0 LIVE_PACE=5 LIVE_DATA_INTERVAL=5
    push_live_data() {
        local full=$(( LIVE_WATCHED || ! LIVE_SERVER_PACES ))
        echo "$now $( (( full )) && echo full || echo perf)"
        if (( now >= open && now < close )); then
            live_apply_pacing '{"watched":true,"intervalSeconds":5}'
        else
            live_apply_pacing '{"watched":false,"intervalSeconds":300}'
        fi
        return 0
    }
    for (( now = 1000; now < 1000 + seconds; now++ )); do
        (( now == open )) && touch "$wake_dir/live"   # the long-poll's wake-up
        eval "$BLOCK"
    done
}
: > "$WORK/log"
out=$(simulate 500 1400 1460)
idle=$(awk '$1 < 1400' <<< "$out")
check "after the start: one full push, then performance data only" [ "$(head -1 <<< "$idle")" = "1000 full" -a "$(sed -n 2p <<< "$idle")" = "1300 perf" ]
check "not watched: every 300 s (2 pushes in the first 400 s, not 80)" [ "$(wc -l <<< "$idle")" = 2 ]
check "live view opened: a full push in the same second (not after the remaining 200 s)" grep -q '^1400 full$' <<< "$out"
open_pushes=$(awk '$1 >= 1400 && $1 < 1460 && $2 == "full"' <<< "$out" | wc -l)
check "while it is open: everything every 5 s (12 pushes in 60 s)" [ "$open_pushes" = 12 ]
after=$(awk '$1 >= 1460' <<< "$out")
check "after it closed: the next push says so, then every 300 s" [ "$(head -1 <<< "$after")" = "1460 full" -a "$(wc -l <<< "$after")" = 1 ]
check "the wake-up file is removed" [ ! -e "$WORK/sim/live" ]
check "logged: live view opened once (at the wake-up), closed once" \
    [ "$(grep -c 'Live view opened' "$WORK/log")" = 1 -a "$(grep -c 'Live view closed' "$WORK/log")" = 1 -a "$(wc -l < "$WORK/log")" = 2 ]

echo
if [ "$failures" -eq 0 ]; then echo "All live pacing tests passed"; else echo "$failures live pacing test(s) failed"; fi
exit $(( failures > 0 ))
