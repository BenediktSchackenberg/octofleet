/**
 * MSFT_PhysicalDisk (root/Microsoft/Windows/Storage) - the codes the pages decide by, never the names (a German Windows
 * names them in German). Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-physicaldisk
 * (HealthStatus: storage-health.ts). The page has no OperationalStatus table: Windows' own ValueMap read on the lab (a lab node,
 * 2026-12-20). The same codes as the agent (Cluster/Codes/MsftPhysicalDisk.cs) and the backend (cim_codes); pinned by
 * backend/tests/test_cim_codes.py.
 */
export const OK = 2;
export const IN_MAINTENANCE = 0xd016;
