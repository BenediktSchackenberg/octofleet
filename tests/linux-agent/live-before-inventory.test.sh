#!/usr/bin/env bash
# Live data of a new node (linux-agent/agent.sh): the server knows a node only from its first
# inventory push, which comes a random 0-60 s after the start (and later when it fails). Live data
# went out every 5 s from the start and got a 404 each time until then. Now a 404 makes the agent push
# the inventory at once and send live data only after it is in. A node the installer has just
# enrolled (install.sh leaves new-enrollment) does that from the start: no 404 at all. Runs the main
# loop's real start and live data/push blocks against a simulated server and clock.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

for fn in push_live_data live_apply_pacing live_after_push next_push_time; do
    # (push_live_data holds a here-document whose JSON ends with "}" in column 1: not its end)
    eval "$(awk -v f="$fn" '$0 ~ "^" f "\\(\\) \\{" { p = 1 } p { print } p && /<< *EOF$/ { h = 1 } p && /^EOF$/ { h = 0 } p && !h && /^}$/ { exit }' "$AGENT")"
done
declare -F push_live_data >/dev/null || { echo "push_live_data not found in $AGENT"; exit 2; }
# the main loop's live data and inventory push block, as it is in the agent
BLOCK=$(awk '/^        # Push live data/ { p = 1 } /^        # While the long-poll works/ { p = 0 } p' "$AGENT")
[[ -n "$BLOCK" ]] || { echo "the live data block of the main loop was not found in $AGENT"; exit 2; }
# the main loop's start: push_due and the new-enrollment check, as they are in the agent
START=$(awk '/^    push_due=\$\(\( \$\(date \+%s\) \+ RANDOM % 61 \)\)$/ { p = 1 } p { print } p && /^    fi$/ { exit }' "$AGENT")
grep -q NEW_ENROLLMENT_FILE <<<"$START" || { echo "the start block of the main loop was not found in $AGENT"; exit 2; }

debug() { :; }
NEW_ENROLLMENT_FILE="$WORK/new-enrollment"   # not there: a node installed before
info() { echo "INFO $*" >> "$WORK/log"; }

# 1. push_live_data's answer: 0 sent, 4 node unknown (404), 1 anything else
collect_live_metrics() { echo '{}'; }; collect_live_processes() { :; }; collect_live_network() { echo '[]'; }
collect_agent_logs() { echo '[]'; }; refresh_logged_on_users() { :; }
LIVE_PROCESSES='[]' LOGGED_ON_USERS='[]' NODE_ID=node-1 API_URL=http://server.invalid API_KEY=k LIVE_WATCHED=0 LIVE_SERVER_PACES=0 LIVE_DATA_INTERVAL=5 LIVE_PACE=5
mkdir -p "$WORK/bin"
printf '#!/bin/sh\n[ "$CURL_EXIT" != 0 ] && exit "$CURL_EXIT"\nprintf %%s "$CURL_CODE"\n' > "$WORK/bin/curl"; chmod +x "$WORK/bin/curl"
rc_for() { CURL_CODE=$1 CURL_EXIT=${2:-0} PATH="$WORK/bin:$PATH" push_live_data; echo $?; }
export CURL_CODE CURL_EXIT
check "200: sent (0)" [ "$(rc_for 200)" = 0 ]
check "404: the server does not know the node (4)" [ "$(rc_for 404)" = 4 ]
check "500: failed (1)" [ "$(rc_for 500)" = 1 ]
check "server not reachable: failed (1)" [ "$(rc_for 000 7)" = 1 ]
check "live_after_push: 404 before the first push worked -> push now" [ "$(live_after_push 4 0)" = "pause push" ]
check "live_after_push: 404 after a push worked -> pause only" [ "$(live_after_push 4 1)" = "pause" ]
check "live_after_push: sent -> nothing" [ -z "$(live_after_push 0 0)" ]
check "live_after_push: other errors -> nothing (keep sending)" [ -z "$(live_after_push 1 0)" ]

# 2. The main loop with a simulated server: the node is known once an inventory push got through
# simulate SECONDS [PUSH_FAILS]: prints one line per request: "<second> live <code>" / "<second> push <rc>"
simulate() {
    local seconds=$1 push_fails=${2:-0}
    local known=0 now push_due push_failures=0 push_first=1 push_rc last_live=0 live_paused=0 live_rc live_next
    PUSH_INTERVAL=3600 PUSH_RETRY_INTERVAL=60 LIVE_DATA_INTERVAL=5 LIVE_PACE=5 wake_dir=""
    push_live_data() { if (( known )); then echo "$now live 200"; return 0; else echo "$now live 404"; return 4; fi; }
    push_inventory() {
        if (( push_fails > 0 )); then push_fails=$(( push_fails - 1 )); echo "$now push 1"; return 1; fi
        known=1; echo "$now push 0"; return 0
    }
    push_due=$(( 1000 + 45 ))   # the agent's random 0-60 s after the start
    for (( now = 1000; now < 1000 + seconds; now++ )); do
        eval "$BLOCK"
    done
}
out=$(simulate 120)
check "new node: one 404, then the inventory goes first" [ "$(grep -c ' live 404' <<<"$out")" = 1 ]
check "... pushed in the same second as the 404, not after 45 s" grep -q '^1000 push 0$' <<<"$out"
check "... live data right after it, every 5 s" [ "$(awk '$2 == "live" && $3 == 200' <<<"$out" | wc -l)" -ge 23 ]
check "... and no second push at the old start time" [ "$(grep -c ' push ' <<<"$out")" = 1 ]
grep -q 'pushing the inventory first' "$WORK/log"; check "... says so in the log" [ $? = 0 ]

out=$(simulate 400 2)
check "server refuses the first two pushes: still only one live 404" [ "$(grep -c ' live 404' <<<"$out")" = 1 ]
check "... retried with the push back-off (60-90 s, 120-180 s), then live data" \
    bash -c '[ "$(grep -c " push 1" <<<"$1")" = 2 ] && grep -q " push 0" <<<"$1" && grep -q " live 200" <<<"$1"' _ "$out"

# A node the server knows: nothing changes
simulate_known() {
    local known=1 now push_due push_failures=0 push_first=1 push_rc last_live=0 live_paused=0 live_rc live_next
    PUSH_INTERVAL=3600 PUSH_RETRY_INTERVAL=60 LIVE_DATA_INTERVAL=5 LIVE_PACE=5 wake_dir=""
    push_live_data() { echo "$now live 200"; return 0; }
    push_inventory() { echo "$now push 0"; return 0; }
    push_due=$(( 1000 + 45 ))
    for (( now = 1000; now < 1060; now++ )); do eval "$BLOCK"; done
}
out=$(simulate_known)
check "known node: live data from the first second, every 5 s" [ "$(grep -c ' live 200' <<<"$out")" = 12 ]
check "known node: the inventory push keeps its random start time" grep -q '^1045 push 0$' <<<"$out"

# A node the installer has just enrolled: the inventory first, at once, live data after it - no 404
simulate_start() {   # simulate_start SECONDS [PUSH_FAILS], with the agent's own start block
    local seconds=$1 push_fails=${2:-0}
    local known=0 now push_due push_failures=0 push_first=1 push_rc last_live=0 live_paused=0 live_rc live_next
    PUSH_INTERVAL=3600 PUSH_RETRY_INTERVAL=60 LIVE_DATA_INTERVAL=5 LIVE_PACE=5 wake_dir=""
    push_live_data() { if (( known )); then echo "$now live 200"; return 0; else echo "$now live 404"; return 4; fi; }
    push_inventory() {
        if (( push_fails > 0 )); then push_fails=$(( push_fails - 1 )); echo "$now push 1"; return 1; fi
        known=1; echo "$now push 0"; return 0
    }
    date() { echo 1000; }
    eval "$START"
    unset -f date
    for (( now = 1000; now < 1000 + seconds; now++ )); do eval "$BLOCK"; done
}
: > "$NEW_ENROLLMENT_FILE"
: > "$WORK/log"
out=$(simulate_start 60)
check "new enrollment: no live 404" [ "$(grep -c ' live 404' <<<"$out")" = 0 ]
check "... the inventory pushed at the start" grep -q '^1000 push 0$' <<<"$out"
check "... live data right after it, every 5 s" [ "$(awk '$2 == "live" && $3 == 200' <<<"$out" | wc -l)" -ge 11 ]
check "... and the file is removed once the server knows the node" [ ! -e "$NEW_ENROLLMENT_FILE" ]
grep -q 'New node: pushing the inventory first' "$WORK/log"; check "... says so in the log" [ $? = 0 ]
: > "$NEW_ENROLLMENT_FILE"
out=$(simulate_start 400 2)
check "new enrollment, server refuses the first two pushes: no live data and no 404 until one got through" \
    bash -c '[ "$(grep -c " live 404" <<<"$1")" = 0 ] && [ "$(grep -c " push 1" <<<"$1")" = 2 ] && grep -q " live 200" <<<"$1"' _ "$out"
check "... the file stays until a push got through, then goes" [ ! -e "$NEW_ENROLLMENT_FILE" ]
out=$(simulate_start 60)
check "installed before (no file): the random start time stays" [ "$(grep -c ' push ' <<<"$out")" -le 1 ]

echo
if [ "$failures" -eq 0 ]; then echo "All live-before-inventory tests passed"; else echo "$failures live-before-inventory test(s) failed"; fi
exit $(( failures > 0 ))
