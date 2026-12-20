"""MSFT_StorageJob (root/Microsoft/Windows/Storage).
Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagejob (JobState 2..12)."""

NEW, STARTING, RUNNING, SUSPENDED, SHUTTING_DOWN, COMPLETED = 2, 3, 4, 5, 6, 7
TERMINATED, KILLED, EXCEPTION, SERVICE, QUERY_PENDING = 8, 9, 10, 11, 12
