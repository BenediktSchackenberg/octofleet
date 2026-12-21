#!/usr/bin/env bash
# Octofleet Linux Agent Installer
#
# Installs linux-agent/agent.sh as a systemd service.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/linux-agent/install.sh -o ~/octofleet-install.sh && \
#     sudo bash ~/octofleet-install.sh --api-url http://YOUR_SERVER:8080 --api-key YOUR_API_KEY [--node-id NAME] [--ref main]
#
#   The command works in bash, zsh, sh and fish (no variables, no $(...)).
#
#   Download first, then run: with "curl ... | sudo bash" a failed download
#   still ends with success. The script body is a function called on the last
#   line, so a partly downloaded script does nothing.
#
#   API_URL / API_KEY / NODE_ID environment variables are accepted as well
#   (use "sudo -E" or "sudo API_URL=... API_KEY=... bash install.sh").
#
# Agent files are taken from, in this order: the local repository checkout
# (when run from one), the Octofleet server given with --api-url, or GitHub
# at --ref (default: main).

set -euo pipefail

# >>> install-group
# A stop (SIGTERM: client push at its time limit, passed on by sudo) ends the whole install - also a download or a
# package manager it waits for - not only this script: bash defers its traps while a command runs, and sudo passes
# the signal to this script alone. So, run from a file without a terminal, the install runs under GNU timeout with
# no time limit: in a process group of its own, which timeout sends a SIGTERM it gets on to (SIGKILL 10 s later).
# With a terminal it stays in the foreground group (Ctrl+C keeps working).
if [ -z "${OCTOFLEET_INSTALL_GROUP:-}" ] && [ ! -t 0 ] && [ -f "$0" ] && command -v timeout >/dev/null 2>&1; then
    export OCTOFLEET_INSTALL_GROUP=1
    exec timeout --kill-after=10 0 "${BASH:-bash}" "$0" "$@"
fi
# <<< install-group

INSTALL_DIR="/opt/octofleet-agent"
SERVICE_NAME="octofleet-agent"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
REPO_RAW="https://raw.githubusercontent.com/BenediktSchackenberg/octofleet"

API_URL="${API_URL:-}"
API_KEY="${API_KEY:-}"
ENROLL_TOKEN="${ENROLL_TOKEN:-${OCTOFLEET_ENROLL_TOKEN:-}}"
ENROLLMENT_PENDING_ID="${ENROLLMENT_PENDING_ID:-}"
NODE_ID="${NODE_ID:-}"
REF="${OCTOFLEET_REF:-main}"

usage() {
    cat <<USAGE
Usage: install.sh --api-url URL (--enroll-token TOKEN | --api-key KEY) [--node-id NAME] [--ref GIT_REF] [--ascii]

  --api-url   Octofleet API, e.g. http://your-server:8080 (without /api/v1)
  --api-key   Octofleet API key
  --enroll-token  One-time enrollment token (recommended)
  --node-id   Node identifier (default: hostname)
  --ref       Git ref to download agent files from (default: main)
  --ascii     Plain ASCII output (also OCTOFLEET_ASCII=1), e.g. for a terminal
              that is not set to UTF-8
USAGE
}

# utf8_terminal: whether the output may use UTF-8 box lines. Only when the locale's
# character set is UTF-8 (locale charmap, else LC_ALL, LC_CTYPE, LANG in that order) and plain ASCII
# was not asked for: in a terminal set to another character set (PuTTY with Latin-1, a C/POSIX
# locale, a serial console) the symbols came out as garbage.
utf8_terminal() {
    [[ "${OCTOFLEET_ASCII:-0}" == 1 ]] && return 1
    local charmap
    charmap=$(locale charmap 2>/dev/null) || charmap=""
    if [[ -z "$charmap" ]]; then
        charmap="${LC_ALL:-${LC_CTYPE:-${LANG:-}}}"
        charmap="${charmap#*.}"
        charmap="${charmap%%@*}"
    fi
    [[ "${charmap^^}" == UTF-8 || "${charmap^^}" == UTF8 ]]
}

# set_symbols: the header lines, UTF-8 box lines or plain ASCII (see utf8_terminal). The output lines
# themselves are plain text in every terminal, like the Windows installer's (no emoji).
set_symbols() {
    if utf8_terminal; then
        RULE="═══════════════════════════════════════════════════════════"
    else
        RULE="==========================================================="
    fi
    S_ERR="ERROR:"
}

main() {
for arg in "$@"; do [[ "$arg" == --ascii ]] && OCTOFLEET_ASCII=1; done
set_symbols
while [[ $# -gt 0 ]]; do
    case "$1" in
        --api-url) API_URL="${2:-}"; shift 2 ;;
        --api-key) API_KEY="${2:-}"; shift 2 ;;
        --enroll-token) ENROLL_TOKEN="${2:-}"; shift 2 ;;
        --node-id) NODE_ID="${2:-}"; shift 2 ;;
        --ref)     REF="${2:-}"; shift 2 ;;
        --ascii)   shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "$S_ERR Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

echo "$RULE"
echo "   Octofleet Linux Agent Installer"
echo "$RULE"

if [[ "$EUID" -ne 0 ]]; then
    echo "$S_ERR Please run as root (sudo)" >&2
    exit 1
fi

if [[ -z "$API_URL" || ( -z "$API_KEY" && -z "$ENROLL_TOKEN" ) || ( -n "$API_KEY" && -n "$ENROLL_TOKEN" ) ]]; then
    echo "$S_ERR --api-url and exactly one of --enroll-token or --api-key are required." >&2
    echo "" >&2
    usage >&2
    exit 1
fi

# agent.sh appends /api/v1 itself
API_URL="${API_URL%/}"
API_URL="${API_URL%/api/v1}"

# Dependencies used by agent.sh
missing=()
for cmd in curl jq bc; do
    command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
done
if [[ ${#missing[@]} -gt 0 ]]; then
    echo "Installing dependencies: ${missing[*]}"
    if command -v apt-get >/dev/null 2>&1; then
        # Without questions and without debconf's notes ("delaying package configuration", "unable to
        # initialize frontend"): no debconf dialog, keep changed config files, needrestart only lists.
        # apt's output goes to a file and is shown only when it fails.
        apt_log="$(mktemp)"
        if ! { apt-get update -qq && DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
                apt-get install -y -qq -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
                "${missing[@]}"; } >"$apt_log" 2>&1; then
            tail -n 20 "$apt_log" >&2
            rm -f "$apt_log"
            echo "$S_ERR Installing ${missing[*]} failed (apt-get output above)." >&2
            exit 1
        fi
        rm -f "$apt_log"
    elif command -v dnf >/dev/null 2>&1; then
        dnf install -y -q "${missing[@]}"
    elif command -v yum >/dev/null 2>&1; then
        yum install -y -q "${missing[@]}"
    elif command -v pacman >/dev/null 2>&1; then
        # Not -Sy: new package databases with an old system is a partial upgrade, which breaks Arch
        pacman -S --needed --noconfirm "${missing[@]}" || {
            echo "$S_ERR Installing ${missing[*]} failed. Update the system first (sudo pacman -Syu), then run the installer again." >&2
            exit 1
        }
    else
        echo "$S_ERR Please install: ${missing[*]}" >&2
        exit 1
    fi
fi

if [[ -n "$ENROLL_TOKEN" ]]; then
    registration=$(jq -n --arg hostname "${NODE_ID:-$(hostname)}" \
        --arg machineId "$(cat /etc/machine-id 2>/dev/null || hostname)" \
        '{hostname: $hostname, osName: "Linux", machineId: $machineId}')
    # curl's arguments and logs never include the token or the returned registration secret.
    response=$(printf 'header = "X-Enrollment-Token: %s"\n' "$ENROLL_TOKEN" |
        curl -fsS --max-time 30 --config - -H 'Content-Type: application/json' \
            --data "$registration" "$API_URL/api/v1/nodes/register")
    pending_id=$(jq -er '.pendingId' <<<"$response")
    ENROLLMENT_PENDING_ID="$pending_id"
    registration_secret=$(jq -er '.registrationSecret' <<<"$response")
    config_response=$(printf 'header = "X-Registration-Secret: %s"\n' "$registration_secret" |
        curl -fsS --max-time 30 --config - \
            "$API_URL/api/v1/pending-nodes/$pending_id/config")
    if [[ "$(jq -r '.status' <<<"$config_response")" != approved ]]; then
        echo "$S_ERR Enrollment was not approved." >&2
        exit 1
    fi
    API_KEY=$(jq -er '.config.InventoryApiKey' <<<"$config_response")
    ENROLL_TOKEN=""
    registration_secret=""
fi

# Source of agent files: local checkout or GitHub
SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/agent.sh" && -f "$SCRIPT_DIR/octofleet-agent.service" ]]; then
    echo "Using agent files from $SCRIPT_DIR"
    cp "$SCRIPT_DIR/agent.sh" "$SCRIPT_DIR/octofleet-agent.service" "$TMP_DIR/"
    if [[ -f "$SCRIPT_DIR/uninstall.sh" ]]; then cp "$SCRIPT_DIR/uninstall.sh" "$TMP_DIR/"; fi
elif release=$(curl -fsS --max-time 15 "$API_URL/api/v1/agent/releases/linux/latest" 2>/dev/null); then
    # The server offers an agent: from here on, any failure stops the install
    # instead of silently switching to GitHub.
    server_files="$API_URL/api/v1/agent/releases/linux"
    files=(agent.sh octofleet-agent.service)
    checks=("agent.sh:sha256" "octofleet-agent.service:service_sha256")
    # uninstall.sh: from servers that offer it (older servers do not list it; the install goes on without it)
    if [[ -n "$(jq -r '.uninstall_sha256 // empty' <<< "$release")" ]]; then
        files+=(uninstall.sh)
        checks+=("uninstall.sh:uninstall_sha256")
    fi
    for file in "${files[@]}"; do
        if ! curl -fsS --max-time 120 "$server_files/$file" -o "$TMP_DIR/$file"; then
            echo "$S_ERR Download of $file from the Octofleet server failed" >&2
            exit 1
        fi
    done
    for check in "${checks[@]}"; do
        file="${check%%:*}"
        expected=$(jq -r --arg key "${check#*:}" '.[$key] // empty' <<< "$release")
        actual=$(sha256sum "$TMP_DIR/$file" | cut -d' ' -f1)
        if [[ -z "$expected" || "$actual" != "$expected" ]]; then
            echo "$S_ERR SHA256 check of $file from the Octofleet server failed (expected: ${expected:-none}, got: $actual)" >&2
            exit 1
        fi
    done
    echo "Using agent v$(jq -r '.version' <<< "$release") from the Octofleet server"
else
    echo "Downloading agent files from GitHub ($REF)..."
    curl -fsSL "$REPO_RAW/$REF/linux-agent/agent.sh" -o "$TMP_DIR/agent.sh"
    curl -fsSL "$REPO_RAW/$REF/linux-agent/octofleet-agent.service" -o "$TMP_DIR/octofleet-agent.service"
    curl -fsSL "$REPO_RAW/$REF/linux-agent/uninstall.sh" -o "$TMP_DIR/uninstall.sh" || rm -f "$TMP_DIR/uninstall.sh"
fi
bash -n "$TMP_DIR/agent.sh"
if [[ -f "$TMP_DIR/uninstall.sh" ]]; then bash -n "$TMP_DIR/uninstall.sh"; fi

echo "Installing agent to $INSTALL_DIR..."
install -d -m 700 "$INSTALL_DIR"
# Remove the embedded Python agent installed by earlier versions of this script
rm -rf "$INSTALL_DIR/venv" "$INSTALL_DIR/agent.py"
install -m 755 "$TMP_DIR/agent.sh" "$INSTALL_DIR/agent.sh"
# the uninstaller next to the agent: removing the agent needs no copy from the repository
# (sudo /opt/octofleet-agent/uninstall.sh - it tells the server "Agent removed on the device")
if [[ -f "$TMP_DIR/uninstall.sh" ]]; then install -m 700 "$TMP_DIR/uninstall.sh" "$INSTALL_DIR/uninstall.sh"; fi
# A new enrollment: the server knows the node only after its first inventory push, so the agent
# pushes that first and starts live data after it (agent.sh, NEW_ENROLLMENT_FILE)
if [[ -n "$ENROLLMENT_PENDING_ID" ]]; then
    (umask 077; : > "$INSTALL_DIR/new-enrollment")
fi

# config.env contains the API key: readable by root only. agent.sh sources it and the
# unit reads it as EnvironmentFile; %q quotes each value so that both read it back
# exactly, even with $, `, quotes or spaces.
# A PUSH_INTERVAL set in an existing config.env stays (older installs wrote 1800); new ones use the
# agent's default (3600, spread over the interval).
KEEP_PUSH_INTERVAL=""
if [[ -f "$INSTALL_DIR/config.env" ]]; then
    KEEP_PUSH_INTERVAL="$(sed -n 's/^PUSH_INTERVAL=\([0-9]\+\)$/\1/p' "$INSTALL_DIR/config.env" | tail -n 1)"
fi
(
    umask 077
    {
        printf 'API_URL=%q\n' "$API_URL"
        printf 'API_KEY=%q\n' "$API_KEY"
        printf 'NODE_ID=%q\n' "${NODE_ID:-$(hostname)}"
        [[ -n "$ENROLLMENT_PENDING_ID" ]] && printf 'ENROLLMENT_PENDING_ID=%q\n' "$ENROLLMENT_PENDING_ID"
        [[ -n "$KEEP_PUSH_INTERVAL" ]] && printf 'PUSH_INTERVAL=%s\n' "$KEEP_PUSH_INTERVAL"
        printf 'JOB_POLL_INTERVAL=60\n'
        printf 'LIVE_DATA_INTERVAL=5\n'
    } > "$INSTALL_DIR/config.env"
)
chmod 600 "$INSTALL_DIR/config.env"

# Rotate the agent's logs in /var/log/octofleet-agent (/etc/logrotate.d/octofleet-agent); the service
# checks it again at every start
"$INSTALL_DIR/agent.sh" logrotate || true

echo "Installing systemd service..."
install -m 644 "$TMP_DIR/octofleet-agent.service" "$SERVICE_FILE"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null
systemctl restart "$SERVICE_NAME"

sleep 2
echo ""
echo "$RULE"
echo "   Octofleet Linux Agent installed ($("$INSTALL_DIR/agent.sh" version 2>/dev/null | tail -1))"
echo "$RULE"
echo ""
systemctl --no-pager status "$SERVICE_NAME" | head -5 || true
echo ""
echo "Commands:"
echo "  sudo systemctl status $SERVICE_NAME"
echo "  sudo journalctl -u $SERVICE_NAME -f"
echo "  sudo tail -f /var/log/octofleet-agent/Agent.log      (one log per component: /var/log/octofleet-agent/*.log)"
if [[ -f "$INSTALL_DIR/uninstall.sh" ]]; then
    echo "  sudo $INSTALL_DIR/uninstall.sh                (removes the agent and tells the server)"
fi
}

main "$@"
