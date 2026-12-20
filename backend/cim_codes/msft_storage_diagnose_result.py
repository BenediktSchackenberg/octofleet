"""MSFT_StorageDiagnoseResult (root/Microsoft/Windows/Storage) - a Health Service fault (Q1, round 10).
Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagediagnoseresult (PerceivedSeverity
0 Unknown, 2 Information, 3 Degraded/Warning, 4 Minor, 5 Major, 6 Critical, 7 Fatal/NonRecoverable). The Health Service
faults page, https://learn.microsoft.com/en-us/azure/azure-local/manage/health-service-faults, names
"PerceivedSeverity = { 4, 5, 6 } = { "Informational", "Warning", and "Error" }". Both call 6 Critical or Error; the
user's rule: Error/Critical holds the cluster's installs, Warning is shown. 2..5 are shown only; 6, 7, 0, anything
undocumented or no value: held (unknown is never healthy). Same as the agent's Codes/MsftStorageDiagnoseResult.cs."""

UNKNOWN, INFORMATION, DEGRADED_WARNING, MINOR, MAJOR, CRITICAL, FATAL = 0, 2, 3, 4, 5, 6, 7

NAMES = {0: "Unknown", 2: "Information", 3: "Degraded/Warning", 4: "Minor", 5: "Major", 6: "Critical",
         7: "Fatal/NonRecoverable"}
FAULT_PAGE_NAMES = {4: "Informational", 5: "Warning", 6: "Error"}

NOT_BLOCKING = frozenset({INFORMATION, DEGRADED_WARNING, MINOR, MAJOR})


def blocks(severity) -> bool:
    """Error/Critical, Fatal, Unknown, undocumented or none: the cluster's installs are held"""
    return not (isinstance(severity, int) and not isinstance(severity, bool) and severity in NOT_BLOCKING)
