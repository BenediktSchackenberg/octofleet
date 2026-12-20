"""MSCluster_Resource (root/MSCluster).
Doc: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resource (State). The type
names are as Windows reports them (live inventory 2026-12-20: "Health Service", "SDDC Management", "Physical Disk")."""

UNKNOWN, INHERITED, INITIALIZING, ONLINE, OFFLINE, FAILED = -1, 0, 1, 2, 3, 4
PENDING, ONLINE_PENDING, OFFLINE_PENDING = 128, 129, 130

HEALTH_SERVICE = "health service"   # MSCluster_Resource.Type, compared lower case
