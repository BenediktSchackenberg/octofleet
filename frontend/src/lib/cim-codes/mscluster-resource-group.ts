/** MSCluster_ResourceGroup. Docs: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resourcegroup
 *  (State), https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type (GroupType). Pinned by
 *  backend/tests/test_cim_codes.py. */
export const ONLINE = 0;
export const OFFLINE = 1;
export const FAILED = 2;
export const PARTIAL_ONLINE = 3;
export const PENDING = 4;
export const AVAILABLE_STORAGE = 2;
