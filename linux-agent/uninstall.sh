#!/usr/bin/env bash
#
# Removes the Octofleet Linux agent from this machine.
#
# The Octofleet console does the same through the "uninstall-agent" job (Remove node).
# Run this by hand, as root, on machines the console can no longer reach; then delete the
# node in the console.
#
#   sudo ./uninstall.sh              (tells the server: "Agent removed on the device")
#   sudo ./uninstall.sh --no-goodbye (does not)
#
set -euo pipefail

INSTALL_DIR="/opt/octofleet-agent"
SERVICE_NAME="octofleet-agent"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
LOG_DIR="/var/log/octofleet-agent"
LOG_FILE="/var/log/octofleet-agent.log"  # the single log of agents before #330 (now a link)
LOGROTATE_FILE="/etc/logrotate.d/octofleet-agent"
NOTIFY_ICON="/usr/share/icons/hicolor/128x128/apps/octofleet.png"  # the restart notice's icon

if [[ $EUID -ne 0 ]]; then
    echo "ERROR: Please run as root (sudo)" >&2
    exit 1
fi

# Tell the server first (the node is marked "Agent removed on the device", not deleted): one call, 5 s at most,
# never stops the uninstall. Skipped with --no-goodbye, as a package upgrade's prerm does.
if [[ "${1:-}" != "--no-goodbye" && -x "$INSTALL_DIR/agent.sh" ]]; then
    "$INSTALL_DIR/agent.sh" goodbye >/dev/null 2>&1 || true
fi

if command -v systemctl &>/dev/null; then
    systemctl disable --now "$SERVICE_NAME" 2>/dev/null || true
    rm -f "$SERVICE_FILE"
    systemctl daemon-reload
fi
rm -rf "$INSTALL_DIR"
rm -rf "$LOG_DIR"
rm -f "$LOG_FILE" "$LOG_FILE".*
rm -f "$NOTIFY_ICON"
# the agent's logrotate configuration, unless an administrator took it over (marker line removed)
if grep -qF "# octofleet-agent: managed" "$LOGROTATE_FILE" 2>/dev/null; then
    rm -f "$LOGROTATE_FILE"
fi

echo "Octofleet agent removed. The console marks the node \"Agent removed on the device\"; delete it there if you no longer need it."
