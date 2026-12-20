namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// Msvm_ComputerSystem (root/virtualization/v2): a VM's EnabledState. Doc:
/// https://learn.microsoft.com/en-us/windows/win32/hyperv_v2/msvm-computersystem - the EnabledState table 0..10, and in
/// its prose 32768 (Paused) and 32769 (Suspended - a saved VM). Nothing else is documented: round 8 had 32770 Starting,
/// 32773 Saving, 32774 Stopping, 32776 Pausing and 32777 Resuming from memory (32770..32774 are OperationalStatus[1]
/// values on that page, 32776/32777 are nowhere). Fail safe: only a VM documented as off (3 Disabled) or saved (32769)
/// holds no memory and is not running; every other state - an undocumented one too - counts as running (its memory must
/// fit on another node, it goes down with the restart). Pinned by CodeTableChecks.
/// </summary>
public static class MsvmComputerSystem
{
    public static class EnabledState
    {
        public const int Unknown = 0, Other = 1, Enabled = 2, Disabled = 3, ShuttingDown = 4, NotApplicable = 5, EnabledButOffline = 6,
            InTest = 7, Deferred = 8, Quiesce = 9, Starting = 10, Paused = 32768, Suspended = 32769;

        /// <summary>The documented states of a VM that holds no memory: turned off, saved</summary>
        public static readonly IReadOnlySet<int> NotRunning = new HashSet<int> { Disabled, Suspended };

        /// <summary>Running unless documented as off or saved; not read (null) counts as running</summary>
        public static bool Running(int? state) => !(state is { } s && NotRunning.Contains(s));

        /// <summary>The page's names (Hyper-V Manager says Running, Off, Saved for 2, 3, 32769)</summary>
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [0] = "Unknown", [1] = "Other", [2] = "Enabled", [3] = "Disabled", [4] = "Shutting Down", [5] = "Not Applicable",
            [6] = "Enabled but Offline", [7] = "In Test", [8] = "Deferred", [9] = "Quiesce", [10] = "Starting",
            [32768] = "Paused", [32769] = "Suspended",
        };
    }
}
