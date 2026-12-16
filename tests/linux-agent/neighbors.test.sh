#!/usr/bin/env bash
# Tests for collect_neighbors in linux-agent/agent.sh: entries on container and virtual bridges are left out by
# the policy's skipInterfaces (or the defaults from an older server), each entry carries its state and the prefix
# length of the agent's own address on its interface. `ip` is a fake.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

eval "$(grep '^NEIGHBOR_SKIP_DEFAULT=' "$AGENT")"
eval "$(awk '/^collect_neighbors\(\) \{/ { f = 1 } f { print } f && /^}$/ { exit }' "$AGENT")"
declare -F collect_neighbors >/dev/null || { echo "collect_neighbors not found in $AGENT"; exit 2; }

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

ip() {
    case "$*" in
        "-j -4 addr show") cat <<'JSON'
[{"ifname":"eth0","addr_info":[{"family":"inet","local":"10.0.0.4","prefixlen":24}]},
 {"ifname":"docker0","addr_info":[{"family":"inet","local":"172.17.0.1","prefixlen":16}]},
 {"ifname":"LAB-Switch","addr_info":[{"family":"inet","local":"10.9.0.1","prefixlen":23}]}]
JSON
        ;;
        "-j neigh") cat <<'JSON'
[{"dst":"10.0.0.1","dev":"eth0","lladdr":"aa:bb:cc:00:00:01","state":["REACHABLE"]},
 {"dst":"10.0.0.9","dev":"eth0","state":["FAILED"]},
 {"dst":"10.0.0.10","dev":"eth0","lladdr":"aa:bb:cc:00:00:10","state":["STALE"]},
 {"dst":"172.17.0.2","dev":"docker0","lladdr":"02:42:ac:11:00:02","state":["REACHABLE"]},
 {"dst":"172.18.0.3","dev":"br-0123456789ab","lladdr":"02:42:ac:12:00:03","state":["REACHABLE"]},
 {"dst":"10.0.0.11","dev":"veth1a2b3c4","lladdr":"aa:bb:cc:00:00:11","state":["REACHABLE"]},
 {"dst":"10.9.0.5","dev":"LAB-Switch","lladdr":"aa:bb:cc:00:00:05","state":["DELAY"]},
 {"dst":"fe80::1","dev":"eth0","lladdr":"aa:bb:cc:00:00:01","state":["REACHABLE"]}]
JSON
        ;;
    esac
}

out=$(collect_neighbors '{"enabled":true}')
check "an older server: the default patterns skip docker0, br-* and veth*" \
    test "$(jq -c '[.[].interface] | unique' <<<"$out")" = '["LAB-Switch","eth0"]'
check "an entry without a MAC (FAILED) is not reported" test "$(jq '[.[] | select(.ip == "10.0.0.9")] | length' <<<"$out")" = 0
check "the state goes along" test "$(jq -r '.[] | select(.ip == "10.0.0.10") | .state' <<<"$out")" = STALE
check "the prefix length of the agent's own address on the interface" \
    test "$(jq -r '.[] | select(.ip == "10.0.0.1") | .prefixLength' <<<"$out")" = 24
check "an IPv6 entry carries no IPv4 prefix length" \
    test "$(jq -r '.[] | select(.ip == "fe80::1") | .prefixLength' <<<"$out")" = null

out=$(collect_neighbors '{"enabled":true,"skipInterfaces":["LAB-*","x.y"]}')
check "the server's patterns replace the defaults (docker0 is reported, LAB-Switch is not)" \
    test "$(jq -c '[.[].interface] | unique' <<<"$out")" = '["br-0123456789ab","docker0","eth0","veth1a2b3c4"]'
out=$(collect_neighbors '{"enabled":true,"skipInterfaces":["lab-*"]}')
check "patterns are case-sensitive like interface names" \
    test "$(jq '[.[] | select(.interface == "LAB-Switch")] | length' <<<"$out")" = 1
out=$(collect_neighbors '{"enabled":true,"skipInterfaces":["eth?"]}')
check "? matches one character" test "$(jq '[.[] | select(.interface == "eth0")] | length' <<<"$out")" = 0
out=$(collect_neighbors '{"enabled":true,"skipInterfaces":[]}')
check "an empty list skips nothing" test "$(jq length <<<"$out")" = 7

[ "$failures" -eq 0 ] && echo "All neighbor collection tests passed." || echo "$failures test(s) failed."
exit "$failures"
