#!/usr/bin/env bash
# Exercise the job types shared with the backend without starting the agent service.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null || { echo "jq is required"; exit 2; }

eval "$(awk '/^schedule_restart\(\) \{/ { found = 1 } found && /^# ===/ { exit } found { print }' "$AGENT")"
declare -F execute_job >/dev/null || { echo "execute_job not found"; exit 2; }

RESULT=$(mktemp)
RESTART=$(mktemp)
trap 'rm -f "$RESULT" "$RESTART"' EXIT
API_URL=http://localhost:8080
API_KEY=test-key
info() { :; }
warn() { :; }
curl() {
    while (($#)); do
        if [[ "$1" == "-d" ]]; then printf '%s' "$2" > "$RESULT"; shift 2; else shift; fi
    done
}
push_inventory() { echo "Inventory sent"; }
systemctl() { :; }
systemd-run() { printf '%s\n' "$*" > "$RESTART"; }

job() {
    jq -nc --arg kind "$1" --arg payload "$2" \
        '{instanceId: "00000000-0000-0000-0000-000000000001", jobName: "test", commandType: $kind, commandPayload: $payload}'
}
check() {
    local kind="$1" payload="$2" expected="$3"
    execute_job "$(job "$kind" "$payload")"
    jq -e --arg expected "$expected" '.status == "success" and (.stdout | contains($expected))' "$RESULT" >/dev/null || {
        echo "FAIL $kind: $(cat "$RESULT")"; exit 1;
    }
    echo "PASS $kind"
}

check inventory '{}' 'Inventory sent'
check inventory_push '{}' 'Inventory sent'
check run '{"command":["printf","%s","hello world"]}' 'hello world'
check restart-agent '{}' 'Agent restart scheduled'
grep -q -- '--on-active=30s' "$RESTART" || { echo "FAIL restart timer"; exit 1; }

# reboot hands its payload to run_reboot (its own tests: reboot.test.sh)
run_reboot() { echo "Reboot requested: $1"; }
check reboot '{"action":"reboot"}' 'Reboot requested: {"action":"reboot"}'

execute_job "$(job run '{"command":[]}')"
jq -e '.status == "failed" and .exitCode == 1' "$RESULT" >/dev/null || {
    echo "FAIL empty run command"; exit 1;
}
echo "PASS empty run command fails"

# powershell: run with pwsh when it is installed (a fake pwsh first in PATH that prints its arguments), as the
# Windows agent does
FAKEBIN=$(mktemp -d)
trap 'rm -f "$RESULT" "$RESTART"; rm -rf "$FAKEBIN"' EXIT
printf '#!/bin/sh\nprintf "pwsh"; for a in "$@"; do printf " [%%s]" "$a"; done; echo " NO_COLOR=$NO_COLOR"\n' > "$FAKEBIN/pwsh"
chmod +x "$FAKEBIN/pwsh"
SAVED_PATH=$PATH
PATH="$FAKEBIN:$PATH"
check powershell '{"command":"Get-Date"}' 'pwsh [-NoProfile] [-NonInteractive] [-Command] [Get-Date]'
check powershell '{"script":"Get-Process | Select-Object -First 1"}' '[-Command] [Get-Process | Select-Object -First 1]'
check powershell '{"command":["powershell.exe","-NoProfile","-Command","$PSVersionTable"]}' 'pwsh [-NoProfile] [-Command] [$PSVersionTable]'
check powershell '{"command":["Get-ChildItem","/tmp"]}' '[-Command] [Get-ChildItem /tmp]'
# without NO_COLOR pwsh writes its errors with terminal color codes into the captured output
check powershell '{"command":"Get-Date"}' '[Get-Date] NO_COLOR=1'
check powershell '{"command":["pwsh","-Command","Get-Date"]}' '[Get-Date] NO_COLOR=1'
execute_job "$(job powershell '{}')"
jq -e '.status == "failed" and .exitCode == 1 and (.stdout | contains("Missing command"))' "$RESULT" >/dev/null || {
    echo "FAIL powershell without a command: $(cat "$RESULT")"; exit 1;
}
echo "PASS powershell without a command fails"
PATH=$SAVED_PATH

# without pwsh (GitHub's runners have one: `command -v pwsh` answers "not found"): fails with 127, says why, runs nothing
command() { if [[ "${1:-}" == "-v" && "${2:-}" == "pwsh" ]]; then return 1; fi; builtin command "$@"; }
execute_job "$(job powershell '{"command":"Get-Date"}')"
unset -f command
jq -e '.status == "failed" and .exitCode == 127 and (.stdout | contains("PowerShell (pwsh) is not installed on this node"))' "$RESULT" >/dev/null || {
    echo "FAIL powershell without pwsh: $(cat "$RESULT")"; exit 1;
}
echo "PASS powershell without pwsh fails with 127 and says so"
