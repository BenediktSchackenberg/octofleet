#!/usr/bin/env bash
# The Linux agent's version order: check_for_update in linux-agent/agent.sh takes the server's
# version only if `sort -V` puts it after its own. A release is X.Y.Z-linux; a build that is not
# a release is X.Y.Z-linux.local.N (it sorts after X.Y.Z-linux and before the next release).
# The server orders the same way (backend/tests/test_agent_versions.py uses the same list):
#   0.5.6-linux < 0.5.6-linux.local.1 < 0.5.6-linux.local.12 < 0.5.7-linux
# Runs without network: curl is a shell function that answers the version check only.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="$REPO/linux-agent/agent.sh"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

eval "$(sed -n '/^check_for_update() {/,/^}/p' "$AGENT")"
declare -F check_for_update >/dev/null || { echo "check_for_update not found in $AGENT"; exit 2; }

WORKDIR=$(mktemp -d)
trap 'rm -rf "$WORKDIR"' EXIT

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

ORDER=(0.5.5-linux 0.5.6-linux 0.5.6-linux.local.1 0.5.6-linux.local.2 0.5.6-linux.local.12
       0.5.7-linux 0.5.10-linux 0.5.57-linux 0.6.0-linux)

# 1. sort -V itself, on the list shuffled
shuffled=$(printf '%s\n' "${ORDER[@]}" | awk '{ print (NR * 7919) % 101, $0 }' | sort -n | cut -d' ' -f2)
check "sort -V orders releases and .local.N builds" test "$(sort -V <<< "$shuffled" | tr '\n' ' ')" = "${ORDER[*]} "

# 2. check_for_update: does the agent at version $1 take version $2 from the server?
takes() {
    local out
    out=$(
        VERSION="$1" OFFER="$2" API_URL="http://octofleet.test" SCRIPT_DIR="$WORKDIR" AUTO_UPDATE=true
        info() { echo "INFO $*"; }
        warn() { echo "WARN $*"; }
        curl() {
            local url="" arg
            for arg in "$@"; do [[ "$arg" == http* ]] && url="$arg"; done
            [[ "$url" == */linux/latest ]] || return 1  # the download: the decision is already made
            printf '{"version":"%s","sha256":"%064d","download_url":"http://octofleet.test/agent.sh"}' "$OFFER" 0
        }
        check_for_update 2>&1
    )
    grep -qF "Update available: v$1 -> v$2" <<< "$out"
}
keeps() { ! takes "$@"; }

for ((i = 0; i < ${#ORDER[@]}; i++)); do
    for ((j = 0; j < ${#ORDER[@]}; j++)); do
        if ((j > i)); then
            check "agent ${ORDER[i]} takes ${ORDER[j]}" takes "${ORDER[i]}" "${ORDER[j]}"
        else
            check "agent ${ORDER[i]} keeps its version against ${ORDER[j]}" keeps "${ORDER[i]}" "${ORDER[j]}"
        fi
    done
done

echo ""
if ((failures)); then echo "$failures check(s) failed"; exit 1; fi
echo "All version order checks passed"
