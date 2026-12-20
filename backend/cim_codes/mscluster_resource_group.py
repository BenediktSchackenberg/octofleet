"""MSCluster_ResourceGroup (root/MSCluster).
Docs: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resourcegroup (State,
GroupType), https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type (CLUSGROUP_TYPE).
ClusGroupTypeCoreSddc and ClusGroupTypeUserManager are declared after InfrastructureFileServer (122) without values of
their own; 123 and 124 are matched by real reads (live inventory 2026-12-20: "SDDC Group" 123 on both S2D clusters,
"User Manager Group" 124 on all four clusters)."""

UNKNOWN, ONLINE, OFFLINE, FAILED, PARTIAL_ONLINE, PENDING = -1, 0, 1, 2, 3, 4

CORE_CLUSTER = 1
AVAILABLE_STORAGE = 2
VIRTUAL_MACHINE = 111
CLUSTER_UPDATE_AGENT = 117
CORE_SDDC = 123
USER_MANAGER = 124
