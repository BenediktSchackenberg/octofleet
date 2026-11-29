#!/usr/bin/env bash
# Tests for collect_network in linux-agent/agent.sh: the link speed per interface (speedMbps, from
# /sys/class/net/<name>/speed, none for -1 or a missing file) and the DNS servers (the real ones
# from systemd-resolved's copy when resolv.conf names only its local stub). `ip` is a fake; SYS_NET_DIR,
# RESOLV_CONF and RESOLVED_CONF point at fake files.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

# Load only collect_network: sourcing agent.sh would start the agent. Its JSON here-document has a
# "}" at the start of a line, so the function ends at the first "}" line after "EOF".
eval "$(awk '/^collect_network\(\) \{/ { f = 1 } f { print } f && /^EOF$/ { e = 1 } e && /^}$/ { exit }' "$AGENT")"
declare -F collect_network >/dev/null || { echo "collect_network not found in $AGENT"; exit 2; }

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
ip() {
    case "$*" in
        "-j addr show") cat <<'JSON'
[{"ifname":"lo","address":"00:00:00:00:00:00","mtu":65536,"operstate":"UNKNOWN","addr_info":[{"family":"inet","local":"127.0.0.1","prefixlen":8}]},
 {"ifname":"eth0","address":"00:15:5d:00:00:01","mtu":1500,"operstate":"UP","addr_info":[{"family":"inet","local":"10.0.0.4","prefixlen":24}]},
 {"ifname":"eth1","address":"00:15:5d:00:00:02","mtu":1500,"operstate":"DOWN","addr_info":[]},
 {"ifname":"wg0","address":null,"mtu":1420,"operstate":"UNKNOWN","addr_info":[]}]
JSON
        ;;
        "route show default") echo "default via 10.0.0.1 dev eth0 proto dhcp" ;;
    esac
}

export SYS_NET_DIR="$TMP/net"
mkdir -p "$SYS_NET_DIR"/{lo,eth0,eth1,wg0}
echo 1000 > "$SYS_NET_DIR/eth0/speed"
echo -1 > "$SYS_NET_DIR/eth1/speed"       # link down
# lo and wg0: no readable speed

export RESOLV_CONF="$TMP/resolv.conf" RESOLVED_CONF="$TMP/resolved.conf"
printf '# This is the stub resolver\nnameserver 127.0.0.53\noptions edns0 trust-ad\nsearch example.org\n' > "$RESOLV_CONF"
printf 'nameserver 10.0.0.2\nnameserver 10.0.0.3\n# nameserver 10.9.9.9\n' > "$RESOLVED_CONF"

OUT=$(collect_network)
field() { jq -c "$1" <<< "$OUT"; }
check "valid JSON" bash -c 'jq -e . >/dev/null <<< "$1"' _ "$OUT"
check "eth0: link speed in Mb/s" [ "$(field '.interfaces[] | select(.name == "eth0") | .speedMbps')" = "1000" ]
check "eth1: no speed while the link is down (-1)" [ "$(field '.interfaces[] | select(.name == "eth1") | .speedMbps')" = "null" ]
check "wg0: no speed without the file" [ "$(field '.interfaces[] | select(.name == "wg0") | .speedMbps')" = "null" ]
check "the default gateway" [ "$(field .defaultGateway)" = '"10.0.0.1"' ]
check "resolv.conf with only the stub: systemd-resolved's real servers" [ "$(field .dnsServers)" = '["10.0.0.2","10.0.0.3"]' ]

printf 'nameserver 127.0.0.53\nnameserver 127.0.0.54\n' > "$RESOLV_CONF"
OUT=$(collect_network)
check "both stub addresses: the real servers too" [ "$(field .dnsServers)" = '["10.0.0.2","10.0.0.3"]' ]

rm "$RESOLVED_CONF"
OUT=$(collect_network)
check "stub without resolved's copy: the stub is kept" [ "$(field .dnsServers)" = '["127.0.0.53","127.0.0.54"]' ]

printf 'nameserver 192.0.2.53\nnameserver 2001:db8::53\n' > "$RESOLV_CONF"
printf 'nameserver 10.0.0.2\n' > "$RESOLVED_CONF"
OUT=$(collect_network)
check "real servers in resolv.conf are used as they are" [ "$(field .dnsServers)" = '["192.0.2.53","2001:db8::53"]' ]

rm "$RESOLV_CONF"
OUT=$(collect_network)
check "no resolv.conf: an empty list, still valid JSON" [ "$(field .dnsServers)" = '[]' ]

[ "$failures" -eq 0 ] && echo "all passed" || { echo "$failures failed"; exit 1; }
