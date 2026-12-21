"""MSCluster_Node (root/MSCluster).
Doc: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-node (State, NodeDrainStatus)."""

UNKNOWN, UP, DOWN, PAUSED, JOINING = -1, 0, 1, 2, 3

DRAIN_NOT_INITIATED, DRAIN_IN_PROGRESS, DRAIN_COMPLETED, DRAIN_FAILED = 0, 1, 2, 3
