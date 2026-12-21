#!/bin/sh
# prerm hook for a future DEB/RPM package of the Linux agent: say goodbye on remove, never on upgrade.
#   DEB: prerm is called with "remove" (or "purge"/"deconfigure") - and "upgrade" on an upgrade.
#   RPM: %preun gets the number of versions left after the transaction: 0 on remove, 1 or more on upgrade.
# Best effort: 5 s at most, it never fails the package transaction.
case "${1:-}" in
    remove|purge|deconfigure|0) /opt/octofleet-agent/agent.sh goodbye >/dev/null 2>&1 || true ;;
    *) : ;;  # upgrade, failed-upgrade, 1, 2: the agent stays
esac
exit 0
