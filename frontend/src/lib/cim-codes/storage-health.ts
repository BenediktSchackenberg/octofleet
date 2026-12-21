/** HealthStatus of MSFT_PhysicalDisk, MSFT_VirtualDisk and MSFT_StoragePool - the same documented values on each page:
 *  https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagepool. Pinned by
 *  backend/tests/test_cim_codes.py. */
export const HEALTHY = 0;
export const WARNING = 1;
export const UNHEALTHY = 2;
export const UNKNOWN = 5;
