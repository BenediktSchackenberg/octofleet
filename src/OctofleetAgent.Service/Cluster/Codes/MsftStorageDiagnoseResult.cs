namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSFT_StorageDiagnoseResult (root/Microsoft/Windows/Storage) - a Health Service fault, as MSFT_StorageSubSystem.Diagnose
/// returns it (Q1, round 10). Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagediagnoseresult
/// (properties EventTime, FaultId, FaultingObject, FaultingObjectDescription, FaultingObjectLocation, FaultType,
/// PerceivedSeverity, Reason, RecommendedActions). How to read: the Health Service faults page,
/// https://learn.microsoft.com/en-us/azure/azure-local/manage/health-service-faults - "Invoke Diagnose to get any current
/// faults scoped to the target CimInstance, which can be either the cluster or any volume"; its sample picks the
/// MSFT_StorageSubSystem whose FriendlyName contains "Cluster", calls Diagnose without parameters and reads the out
/// parameter DiagnoseResults. (The Windows Server copy of that page and Get-HealthFault's own page answer 404.)
///
/// PerceivedSeverity - the two pages disagree:
/// - the class page: 0 Unknown, 2 Information, 3 Degraded/Warning, 4 Minor, 5 Major, 6 Critical, 7 Fatal/NonRecoverable;
/// - the faults page: "PerceivedSeverity = { 4, 5, 6 } = { "Informational", "Warning", and "Error" }" (its example: a
///   volume running out of space, 5).
/// The user's rule: Error/Critical stops a run and holds installs, Warning is shown. Both pages call 6 Critical or Error;
/// 7 Fatal is worse than both. 2..5 are Information, Warning, Minor or Major on one page and Informational or Warning on
/// the other - shown, not blocking. 0 Unknown, a value neither page lists, or none at all: unknown is never healthy - it
/// blocks. The lab read script (crun report, round 10) confirms the values on a real cluster. Pinned by CodeTableChecks.
/// </summary>
public static class MsftStorageDiagnoseResult
{
    public static class PerceivedSeverity
    {
        public const int Unknown = 0, Information = 2, DegradedWarning = 3, Minor = 4, Major = 5, Critical = 6, Fatal = 7;

        /// <summary>The class page's names</summary>
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [0] = "Unknown", [2] = "Information", [3] = "Degraded/Warning", [4] = "Minor", [5] = "Major", [6] = "Critical",
            [7] = "Fatal/NonRecoverable",
        };

        /// <summary>The Health Service faults page's names for 4, 5, 6</summary>
        public static readonly IReadOnlyDictionary<int, string> FaultPageNames = new Dictionary<int, string>
        {
            [4] = "Informational", [5] = "Warning", [6] = "Error",
        };

        /// <summary>Shown, not blocking: documented as information or warning (2..5)</summary>
        public static readonly IReadOnlySet<int> NotBlocking = new HashSet<int> { Information, DegradedWarning, Minor, Major };

        /// <summary>Stops a run and holds installs: Critical/Error, Fatal, Unknown, undocumented, not read</summary>
        public static bool Blocks(int? severity) => !(severity is { } s && NotBlocking.Contains(s));

        /// <summary>The name shown: both pages' names where they have one ("Major / Warning"), else the class page's,
        /// else "unknown (n)"</summary>
        public static string Name(int? severity) => severity is not { } s ? "unknown"
            : Names.TryGetValue(s, out var name)
                ? FaultPageNames.TryGetValue(s, out var page) ? $"{name} / {page}" : name
                : string.Create(System.Globalization.CultureInfo.InvariantCulture, $"unknown ({s})");
    }
}
