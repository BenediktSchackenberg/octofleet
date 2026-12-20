using OctofleetAgent.Service.Cluster;

/// <summary>
/// C9-4: every CIM/WMI code the cluster code decides by or names, pinned to the vendor's table. The test data is the table
/// as text, copied from the Microsoft page (or, where the page has no table, from Windows' own class definition read on
/// the lab) - never the constants themselves. A wrong constant (round 8: In Maintenance Mode as 0xD012, Windows says
/// 0xD016) fails here by name.
/// </summary>
public static class CodeTableChecks
{
    // https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-physicaldisk etc.: HealthStatus
    const string Health = "0 Healthy, 1 Warning, 2 Unhealthy, 5 Unknown";

    // MSFT_PhysicalDisk.OperationalStatus: the doc page has no value map; Windows' ValueMap/Values read on a lab node
    // (2026-12-20, [wmiclass] with amended qualifiers). Windows writes 0xD01C as "0xDO1C" (a letter O) - written here as
    // the number it is.
    const string PhysicalDiskStatus = "0 Unknown, 1 Other, 2 OK, 3 Degraded, 4 Stressed, 5 Predictive Failure, 6 Error, " +
        "7 Non-Recoverable Error, 8 Starting, 9 Stopping, 10 Stopped, 11 In Service, 12 No Contact, 13 Lost Communication, " +
        "14 Aborted, 15 Dormant, 16 Supporting Entity in Error, 17 Completed, 18 Power Mode, 19 Relocating, 0xD004 Failed Media, " +
        "0xD005 Split, 0xD006 Stale Metadata, 0xD007 IO Error, 0xD008 Unrecognized Metadata, 0xD015 Removing From Pool, " +
        "0xD016 In Maintenance Mode, 0xD017 Updating Firmware, 0xD018 Device Hardware Error, 0xD019 Not Usable, " +
        "0xD01A Transient Error, 0xD01C Starting Maintenance Mode, 0xD01D Stopping Maintenance Mode, 0xD025 Threshold Exceeded, " +
        "0xD026 Abnormal Latency";
    // https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-physicaldisk
    const string Usage = "0 Unknown, 1 Auto-Select, 2 Manual-Select, 3 Hot Spare, 4 Retired, 5 Journal";
    const string MediaType = "0 Unspecified, 3 HDD, 4 SSD, 5 SCM";
    // 14 MAX ("reserved for system use") is not a bus: left out on purpose
    const string BusType = "0 Unknown, 1 SCSI, 2 ATAPI, 3 ATA, 4 1394, 5 SSA, 6 Fibre Channel, 7 USB, 8 RAID, 9 iSCSI, 10 SAS, " +
        "11 SATA, 12 SD, 13 MMC, 15 File Backed Virtual, 16 Storage Spaces, 17 NVMe";
    const string CannotPoolReason = "0 Unknown, 1 Other, 2 In a Pool, 3 Not Healthy, 4 Removable Media, 5 In Use by Cluster, " +
        "6 Offline, 7 Insufficient Capacity, 8 Spare Disk, 9 Reserved by subsystem, 10 Starting";

    const string Cim20 = "0 Unknown, 1 Other, 2 OK, 3 Degraded, 4 Stressed, 5 Predictive Failure, 6 Error, 7 Non-Recoverable Error, " +
        "8 Starting, 9 Stopping, 10 Stopped, 11 In Service, 12 No Contact, 13 Lost Communication, 14 Aborted, 15 Dormant, " +
        "16 Supporting Entity in Error, 17 Completed, 18 Power Mode, 19 Relocating";
    // https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-virtualdisk
    const string VirtualDiskStatus = Cim20 + ", 0xD002 Detached, 0xD003 Incomplete";
    // https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagepool
    const string PoolStatus = Cim20 + ", 0x8000 Majority Disks Unhealthy, 0x8001 Minority Disks Unhealthy";
    // https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagejob
    const string JobState = "2 New, 3 Starting, 4 Running, 5 Suspended, 6 Shutting Down, 7 Completed, 8 Terminated, 9 Killed, " +
        "10 Exception, 11 Service, 12 Query Pending";

    // https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-node
    const string NodeState = "-1 Unknown, 0 Up, 1 Down, 2 Paused, 3 Joining";
    const string NodeDrainStatus = "0 Not Initiated, 1 In Progress, 2 Completed, 3 Failed";
    // https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resourcegroup
    const string GroupState = "-1 Unknown, 0 Online, 1 Offline, 2 Failed, 3 Partial Online, 4 Pending";
    // https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type (identifiers); 123
    // ClusGroupTypeCoreSddc and 124 ClusGroupTypeUserManager: declared after 122 without a value, matched by real reads
    // (stored inventory 2026-12-20: "SDDC Group" GroupType 123 on both S2D clusters, "User Manager Group" 124 on all four)
    const string GroupType = "1 ClusGroupTypeCoreCluster, 2 ClusGroupTypeAvailableStorage, 3 ClusGroupTypeTemporary, " +
        "4 ClusGroupTypeSharedVolume, 5 ClusGroupTypeStoragePool, 100 ClusGroupTypeFileServer, 101 ClusGroupTypePrintServer, " +
        "102 ClusGroupTypeDhcpServer, 103 ClusGroupTypeDtc, 104 ClusGroupTypeMsmq, 105 ClusGroupTypeWins, " +
        "106 ClusGroupTypeStandAloneDfs, 107 ClusGroupTypeGenericApplication, 108 ClusGroupTypeGenericService, " +
        "109 ClusGroupTypeGenericScript, 110 ClusGroupTypeIScsiNameService, 111 ClusGroupTypeVirtualMachine, " +
        "112 ClusGroupTypeTsSessionBroker, 113 ClusGroupTypeIScsiTarget, 114 ClusGroupTypeScaleoutFileServer, " +
        "115 ClusGroupTypeVMReplicaBroker, 116 ClusGroupTypeTaskScheduler, 117 ClusGroupTypeClusterUpdateAgent, " +
        "118 ClusGroupTypeScaleoutCluster, 119 ClusGroupTypeStorageReplica, 120 ClusGroupTypeVMReplicaCoordinator, " +
        "121 ClusGroupTypeCrossClusterOrchestrator, 122 ClusGroupTypeInfrastructureFileServer, 123 ClusGroupTypeCoreSddc, " +
        "124 ClusGroupTypeUserManager, 9999 ClusGroupTypeUnknown";
    // https://learn.microsoft.com/en-us/previous-versions/windows/desktop/mscs/groups-autofailbacktype
    const string AutoFailbackType = "0 ClusterGroupPreventFailback, 1 ClusterGroupAllowFailback";
    // https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resource
    const string ResourceState = "-1 Unknown, 0 Inherited, 1 Initializing, 2 Online, 3 Offline, 4 Failed, 128 Pending, " +
        "129 Online Pending, 130 Offline Pending";
    // https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-clustersharedvolume
    const string CsvFaultState = "0 No Faults, 1 Redirected Access, 2 No Access, 4 In Maintenance";
    // https://learn.microsoft.com/en-us/windows/win32/hyperv_v2/msvm-computersystem: the EnabledState table (0..10) and
    // its prose ("EnabledState is set to 32768 (Paused)", "32769 (Suspended) or 32768 (Paused)"); nothing else
    const string VmEnabledState = "0 Unknown, 1 Other, 2 Enabled, 3 Disabled, 4 Shutting Down, 5 Not Applicable, 6 Enabled but Offline, " +
        "7 In Test, 8 Deferred, 9 Quiesce, 10 Starting, 32768 Paused, 32769 Suspended";
    const string CsvBackupState = "0 None, 1 In Progress";
    // Q5: https://learn.microsoft.com/en-us/dotnet/api/system.management.automation.pslanguagemode (members and values)
    // Q1: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagediagnoseresult (PerceivedSeverity)
    const string DiagnoseSeverity = "0 Unknown, 2 Information, 3 Degraded/Warning, 4 Minor, 5 Major, 6 Critical, 7 Fatal/NonRecoverable";
    // Q1: https://learn.microsoft.com/en-us/azure/azure-local/manage/health-service-faults:
    // "PerceivedSeverity = { 4, 5, 6 } = { "Informational", "Warning", and "Error" }"
    const string FaultPageSeverity = "4 Informational, 5 Warning, 6 Error";
    const string LanguageModes = "0 FullLanguage, 1 RestrictedLanguage, 2 NoLanguage, 3 ConstrainedLanguage";
    // Q5: https://learn.microsoft.com/en-us/windows/client-management/mdm/applocker-csp, the policy schema's
    // EnforcementModeType: <xs:enumeration value="NotConfigured" /> <xs:enumeration value="Enabled" /> <xs:enumeration value="AuditOnly" />
    static readonly string[] EnforcementModeType = { "NotConfigured", "Enabled", "AuditOnly" };

    public static void Run(Action<bool, string> assert)
    {
        // the names: exactly the vendor's table (the MSCluster ones shown in sentence case)
        Same(assert, "MSFT_PhysicalDisk.HealthStatus", Health, MsftPhysicalDisk.HealthStatus.Names);
        Same(assert, "MSFT_VirtualDisk.HealthStatus", Health, MsftVirtualDisk.HealthStatus.Names);
        Same(assert, "MSFT_StoragePool.HealthStatus", Health, MsftStoragePool.HealthStatus.Names);
        Same(assert, "MSFT_PhysicalDisk.OperationalStatus", PhysicalDiskStatus, MsftPhysicalDisk.OperationalStatus.Names);
        Same(assert, "MSFT_PhysicalDisk.Usage", Usage, MsftPhysicalDisk.Usage.Names);
        Same(assert, "MSFT_PhysicalDisk.MediaType", MediaType, MsftPhysicalDisk.MediaType.Names);
        Same(assert, "MSFT_PhysicalDisk.BusType", BusType, MsftPhysicalDisk.BusType.Names);
        Same(assert, "MSFT_VirtualDisk.OperationalStatus", VirtualDiskStatus, MsftVirtualDisk.OperationalStatus.Names);
        Same(assert, "MSFT_StoragePool.OperationalStatus", PoolStatus, MsftStoragePool.OperationalStatus.Names);
        Same(assert, "MSFT_StorageJob.JobState", JobState, MsftStorageJob.JobState.Names);
        Same(assert, "MSCluster_Node.State", NodeState, MsClusterNode.State.Names, ignoreCase: true);
        Same(assert, "MSCluster_Node.NodeDrainStatus", NodeDrainStatus, MsClusterNode.NodeDrainStatus.Names, ignoreCase: true);
        Same(assert, "MSCluster_ResourceGroup.State", GroupState, MsClusterResourceGroup.State.Names, ignoreCase: true);
        Same(assert, "MSCluster_Resource.State", ResourceState, MsClusterResource.State.Names, ignoreCase: true);
        Same(assert, "MSCluster_ClusterSharedVolume.FaultState", CsvFaultState, MsClusterSharedVolume.FaultState.Names, ignoreCase: true);
        Same(assert, "Msvm_ComputerSystem.EnabledState", VmEnabledState, MsvmComputerSystem.EnabledState.Names);
        var vm = Parse(VmEnabledState);
        Pin(assert, "VM Enabled", vm, "Enabled", MsvmComputerSystem.EnabledState.Enabled);
        Pin(assert, "VM Disabled", vm, "Disabled", MsvmComputerSystem.EnabledState.Disabled);
        Pin(assert, "VM Starting", vm, "Starting", MsvmComputerSystem.EnabledState.Starting);
        Pin(assert, "VM Paused", vm, "Paused", MsvmComputerSystem.EnabledState.Paused);
        Pin(assert, "VM Suspended (saved)", vm, "Suspended", MsvmComputerSystem.EnabledState.Suspended);
        // fail safe: only off and saved hold no memory; Starting, Paused, Shutting Down, an undocumented state (round 8's
        // 32776 "Pausing") and a state not read are running
        assert(!MsvmComputerSystem.EnabledState.Running(Code(vm, "Disabled")) && !MsvmComputerSystem.EnabledState.Running(Code(vm, "Suspended"))
               && new[] { Code(vm, "Enabled"), Code(vm, "Starting"), Code(vm, "Paused"), Code(vm, "Shutting Down"), Code(vm, "Unknown"), 32776 }
                   .All(c => MsvmComputerSystem.EnabledState.Running(c)) && MsvmComputerSystem.EnabledState.Running(null),
               "VM running: only off (3) and saved (32769) are not");
        // Q6 (round 10, the user's decision): every EnabledState value outside the doc's table counts as running - the
        // whole uint16 range, so no value can ever be taken for "off" unless the doc says so (3 Disabled, 32769 Suspended)
        var notRunning = Enumerable.Range(0, 65536).Where(c => !MsvmComputerSystem.EnabledState.Running(c)).ToList();
        assert(notRunning.SequenceEqual(new[] { Code(vm, "Disabled"), Code(vm, "Suspended") }),
               $"VM running: of 0..65535 only the documented off and saved are not running ({string.Join(", ", notRunning)})");
        assert(Enumerable.Range(0, 65536).Where(c => !vm.ContainsKey(c)).All(c => MsvmComputerSystem.EnabledState.Running(c)),
               "VM running: every value not in the doc's EnabledState table counts as running (fail safe)");
        assert(NodeLocal.VmStates[2] == "Running" && NodeLocal.VmStates[3] == "Off" && NodeLocal.VmStates[32769] == "Saved"
               && NodeLocal.VmStates[10] == "Starting" && !NodeLocal.VmStates.ContainsKey(32776) && !NodeLocal.VmStates.ContainsKey(32770),
               "VM state names: Hyper-V Manager's words for 2/3/32769, the doc's for the rest, none for an undocumented state");
        Same(assert, "MSCluster_ClusterSharedVolume.BackupState", CsvBackupState, MsClusterSharedVolume.BackupState.Names, ignoreCase: true);
        Same(assert, "MSFT_StorageDiagnoseResult.PerceivedSeverity", DiagnoseSeverity, MsftStorageDiagnoseResult.PerceivedSeverity.Names);
        Same(assert, "Health Service faults page PerceivedSeverity", FaultPageSeverity, MsftStorageDiagnoseResult.PerceivedSeverity.FaultPageNames);
        var sev = Parse(DiagnoseSeverity);
        var page = Parse(FaultPageSeverity);
        Pin(assert, "fault Critical", sev, "Critical", MsftStorageDiagnoseResult.PerceivedSeverity.Critical);
        Pin(assert, "fault Fatal", sev, "Fatal/NonRecoverable", MsftStorageDiagnoseResult.PerceivedSeverity.Fatal);
        Pin(assert, "fault Error (faults page)", page, "Error", MsftStorageDiagnoseResult.PerceivedSeverity.Critical);
        // the user's rule: Error/Critical (and Fatal, Unknown, anything undocumented) blocks; Warning and below is shown
        assert(Enumerable.Range(0, 65536).Where(c => !MsftStorageDiagnoseResult.PerceivedSeverity.Blocks(c))
                   .SequenceEqual(new[] { Code(sev, "Information"), Code(sev, "Degraded/Warning"), Code(sev, "Minor"), Code(sev, "Major") })
               && page.Where(kv => kv.Value != "Error").All(kv => !MsftStorageDiagnoseResult.PerceivedSeverity.Blocks(kv.Key))
               && MsftStorageDiagnoseResult.PerceivedSeverity.Blocks(Code(page, "Error")) && MsftStorageDiagnoseResult.PerceivedSeverity.Blocks(null),
               "fault severity: only Information, Degraded/Warning, Minor, Major (Informational, Warning on the faults page) are not blocking");
        Same(assert, "PSLanguageMode", LanguageModes, PsLanguageMode.Names);
        var modes = Parse(LanguageModes);
        Pin(assert, "PSLanguageMode FullLanguage", modes, "FullLanguage", PsLanguageMode.FullLanguage);
        Pin(assert, "PSLanguageMode ConstrainedLanguage", modes, "ConstrainedLanguage", PsLanguageMode.ConstrainedLanguage);
        assert(modes.All(kv => PsLanguageMode.Parse(kv.Value) == kv.Key) && PsLanguageMode.Parse("fulllanguage") == null && PsLanguageMode.Parse("Full") == null,
               "PSLanguageMode: every member's printed name parses to its value, nothing else does");
        assert(AppLockerPolicy.EnforcementModes.OrderBy(m => m, StringComparer.Ordinal).SequenceEqual(EnforcementModeType.OrderBy(m => m, StringComparer.Ordinal))
               && AppLockerPolicy.Enabled == "Enabled" && AppLockerPolicy.AuditOnly == "AuditOnly" && AppLockerPolicy.NotConfigured == "NotConfigured",
               "AppLocker EnforcementModeType: exactly the schema's three values");
        // group types: our display names are our own words - the numbers are the vendor's
        var types = Parse(GroupType);
        assert(types.Keys.OrderBy(k => k).SequenceEqual(MsClusterResourceGroup.GroupType.Names.Keys.OrderBy(k => k)),
            "CLUSGROUP_TYPE: every documented group type is named, no other");

        // every constant the code decides by, by its documented name
        var pd = Parse(PhysicalDiskStatus);
        Pin(assert, "PhysicalDisk OK", pd, "OK", MsftPhysicalDisk.OperationalStatus.Ok);
        Pin(assert, "PhysicalDisk Lost Communication", pd, "Lost Communication", MsftPhysicalDisk.OperationalStatus.LostCommunication);
        Pin(assert, "PhysicalDisk In Maintenance Mode", pd, "In Maintenance Mode", MsftPhysicalDisk.OperationalStatus.InMaintenance);
        Pin(assert, "PhysicalDisk Starting Maintenance Mode", pd, "Starting Maintenance Mode", MsftPhysicalDisk.OperationalStatus.StartingMaintenance);
        Pin(assert, "PhysicalDisk Stopping Maintenance Mode", pd, "Stopping Maintenance Mode", MsftPhysicalDisk.OperationalStatus.StoppingMaintenance);
        assert(MsftPhysicalDisk.OperationalStatus.InMaintenance == 53270, "In Maintenance Mode is 53270 - the value the lab's drained node's disks read");
        Pin(assert, "CannotPoolReason In a Pool", Parse(CannotPoolReason), "In a Pool", MsftPhysicalDisk.CannotPoolReason.InAPool);
        var h = Parse(Health);
        foreach (var (cls, healthy, warning, unhealthy, unknown) in new[]
        {
            ("MSFT_PhysicalDisk", MsftPhysicalDisk.HealthStatus.Healthy, MsftPhysicalDisk.HealthStatus.Warning, MsftPhysicalDisk.HealthStatus.Unhealthy, MsftPhysicalDisk.HealthStatus.Unknown),
            ("MSFT_VirtualDisk", MsftVirtualDisk.HealthStatus.Healthy, MsftVirtualDisk.HealthStatus.Warning, MsftVirtualDisk.HealthStatus.Unhealthy, MsftVirtualDisk.HealthStatus.Unknown),
            ("MSFT_StoragePool", MsftStoragePool.HealthStatus.Healthy, MsftStoragePool.HealthStatus.Warning, MsftStoragePool.HealthStatus.Unhealthy, MsftStoragePool.HealthStatus.Unknown),
        })
        {
            Pin(assert, $"{cls} Healthy", h, "Healthy", healthy);
            Pin(assert, $"{cls} Warning", h, "Warning", warning);
            Pin(assert, $"{cls} Unhealthy", h, "Unhealthy", unhealthy);
            Pin(assert, $"{cls} Unknown", h, "Unknown", unknown);
        }
        var vd = Parse(VirtualDiskStatus);
        Pin(assert, "VirtualDisk OK", vd, "OK", MsftVirtualDisk.OperationalStatus.Ok);
        Pin(assert, "VirtualDisk Degraded", vd, "Degraded", MsftVirtualDisk.OperationalStatus.Degraded);
        Pin(assert, "VirtualDisk In Service", vd, "In Service", MsftVirtualDisk.OperationalStatus.InService);
        Pin(assert, "VirtualDisk Detached", vd, "Detached", MsftVirtualDisk.OperationalStatus.Detached);
        Pin(assert, "VirtualDisk Incomplete", vd, "Incomplete", MsftVirtualDisk.OperationalStatus.Incomplete);
        Pin(assert, "StoragePool OK", Parse(PoolStatus), "OK", MsftStoragePool.OperationalStatus.Ok);
        var js = Parse(JobState);
        Pin(assert, "JobState Starting", js, "Starting", MsftStorageJob.JobState.Starting);
        Pin(assert, "JobState Running", js, "Running", MsftStorageJob.JobState.Running);
        Pin(assert, "JobState Suspended", js, "Suspended", MsftStorageJob.JobState.Suspended);
        Pin(assert, "JobState Completed", js, "Completed", MsftStorageJob.JobState.Completed);
        Pin(assert, "JobState Terminated", js, "Terminated", MsftStorageJob.JobState.Terminated);
        Pin(assert, "JobState Killed", js, "Killed", MsftStorageJob.JobState.Killed);
        Pin(assert, "JobState Exception", js, "Exception", MsftStorageJob.JobState.Exception);
        assert(MsftStorageJob.JobState.Failed.OrderBy(x => x).SequenceEqual(new[] { Code(js, "Terminated"), Code(js, "Killed"), Code(js, "Exception") }.OrderBy(x => x)),
            "a failed repair: Terminated, Killed, Exception");
        var ns = Parse(NodeState);
        Pin(assert, "Node Unknown", ns, "Unknown", MsClusterNode.State.Unknown);
        Pin(assert, "Node Up", ns, "Up", MsClusterNode.State.Up);
        Pin(assert, "Node Down", ns, "Down", MsClusterNode.State.Down);
        Pin(assert, "Node Paused", ns, "Paused", MsClusterNode.State.Paused);
        Pin(assert, "Node Joining", ns, "Joining", MsClusterNode.State.Joining);
        var ds = Parse(NodeDrainStatus);
        Pin(assert, "Drain Not Initiated", ds, "Not Initiated", MsClusterNode.NodeDrainStatus.NotInitiated);
        Pin(assert, "Drain In Progress", ds, "In Progress", MsClusterNode.NodeDrainStatus.InProgress);
        Pin(assert, "Drain Completed", ds, "Completed", MsClusterNode.NodeDrainStatus.Completed);
        Pin(assert, "Drain Failed", ds, "Failed", MsClusterNode.NodeDrainStatus.Failed);
        var gs = Parse(GroupState);
        Pin(assert, "Group Unknown", gs, "Unknown", MsClusterResourceGroup.State.Unknown);
        Pin(assert, "Group Online", gs, "Online", MsClusterResourceGroup.State.Online);
        Pin(assert, "Group Offline", gs, "Offline", MsClusterResourceGroup.State.Offline);
        Pin(assert, "Group Failed", gs, "Failed", MsClusterResourceGroup.State.Failed);
        Pin(assert, "Group Partial Online", gs, "Partial Online", MsClusterResourceGroup.State.PartialOnline);
        Pin(assert, "Group Pending", gs, "Pending", MsClusterResourceGroup.State.Pending);
        Pin(assert, "GroupType core cluster", types, "ClusGroupTypeCoreCluster", MsClusterResourceGroup.GroupType.CoreCluster);
        Pin(assert, "GroupType available storage", types, "ClusGroupTypeAvailableStorage", MsClusterResourceGroup.GroupType.AvailableStorage);
        Pin(assert, "GroupType temporary", types, "ClusGroupTypeTemporary", MsClusterResourceGroup.GroupType.Temporary);
        Pin(assert, "GroupType shared volume", types, "ClusGroupTypeSharedVolume", MsClusterResourceGroup.GroupType.SharedVolume);
        Pin(assert, "GroupType storage pool", types, "ClusGroupTypeStoragePool", MsClusterResourceGroup.GroupType.StoragePool);
        Pin(assert, "GroupType virtual machine", types, "ClusGroupTypeVirtualMachine", MsClusterResourceGroup.GroupType.VirtualMachine);
        Pin(assert, "GroupType cluster-aware updating", types, "ClusGroupTypeClusterUpdateAgent", MsClusterResourceGroup.GroupType.ClusterUpdateAgent);
        Pin(assert, "GroupType core SDDC (Health Service)", types, "ClusGroupTypeCoreSddc", MsClusterResourceGroup.GroupType.CoreSddc);
        Pin(assert, "GroupType user manager", types, "ClusGroupTypeUserManager", MsClusterResourceGroup.GroupType.UserManager);
        Pin(assert, "GroupType unknown", types, "ClusGroupTypeUnknown", MsClusterResourceGroup.GroupType.Unknown);
        var af = Parse(AutoFailbackType);
        Pin(assert, "AutoFailbackType prevent", af, "ClusterGroupPreventFailback", MsClusterResourceGroup.AutoFailbackType.PreventFailback);
        Pin(assert, "AutoFailbackType allow", af, "ClusterGroupAllowFailback", MsClusterResourceGroup.AutoFailbackType.AllowFailback);
        var rs = Parse(ResourceState);
        Pin(assert, "Resource Unknown", rs, "Unknown", MsClusterResource.State.Unknown);
        Pin(assert, "Resource Inherited", rs, "Inherited", MsClusterResource.State.Inherited);
        Pin(assert, "Resource Initializing", rs, "Initializing", MsClusterResource.State.Initializing);
        Pin(assert, "Resource Online", rs, "Online", MsClusterResource.State.Online);
        Pin(assert, "Resource Offline", rs, "Offline", MsClusterResource.State.Offline);
        Pin(assert, "Resource Failed", rs, "Failed", MsClusterResource.State.Failed);
        Pin(assert, "Resource Pending", rs, "Pending", MsClusterResource.State.Pending);
        Pin(assert, "Resource Online Pending", rs, "Online Pending", MsClusterResource.State.OnlinePending);
        Pin(assert, "Resource Offline Pending", rs, "Offline Pending", MsClusterResource.State.OfflinePending);
    }

    /// <summary>"0 Unknown, 0xD016 In Maintenance Mode" -> code -> name</summary>
    static Dictionary<int, string> Parse(string table) =>
        table.Split(", ").Select(e => e.Split(' ', 2)).ToDictionary(
            p => p[0].StartsWith("0x", StringComparison.Ordinal) ? Convert.ToInt32(p[0][2..], 16) : int.Parse(p[0], System.Globalization.CultureInfo.InvariantCulture),
            p => p[1]);

    static void Pin(Action<bool, string> assert, string what, Dictionary<int, string> table, string name, int constant)
    {
        var documented = table.Where(kv => kv.Value == name).Select(kv => (int?)kv.Key).SingleOrDefault();
        assert(documented == constant, $"code {what}: {constant} = the documented {name} ({documented?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "not in the table"})");
    }

    static int Code(Dictionary<int, string> table, string name) => table.Single(kv => kv.Value == name).Key;

    static void Same(Action<bool, string> assert, string what, string table, IReadOnlyDictionary<int, string> names, bool ignoreCase = false)
    {
        var doc = Parse(table);
        var cmp = ignoreCase ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;
        var wrong = doc.Where(kv => !names.TryGetValue(kv.Key, out var n) || !cmp.Equals(n, kv.Value)).Select(kv => $"{kv.Key} {kv.Value}")
            .Concat(names.Keys.Where(k => !doc.ContainsKey(k)).Select(k => $"{k} not documented")).ToList();
        assert(wrong.Count == 0, $"names {what}: the documented table" + (wrong.Count > 0 ? " - wrong: " + string.Join("; ", wrong) : ""));
    }
}
