using System.Globalization;
using System.Text.Json.Nodes;
using OctofleetAgent.Service.Cluster.Run;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// What only this node can tell about itself, for the cluster run's checks (read-only, WMI SELECTs and registry values):
/// its memory (total, free), its Hyper-V VMs with the memory a move needs, and whether PowerShell would run the run's
/// commands in full language mode (constrained language mode, AppLocker script rules, WDAC user-mode enforcement). Sent
/// with the system inventory (`cluster.local`, stored per node, not per cluster) and with every pretend report (fresh).
/// Pure: built from the answers (<see cref="NodeLocalInput"/>), tested off Windows; NodeLocalProbe does the reading.
/// Every decision is made from numbers and codes, never from (possibly localized) names. Unknown is never "fine".
/// </summary>
public sealed class NodeLocalReport
{
    /// <summary>C7-1: the coded texts (autoUpdate, wuaSetting, restartReasons) for the UI's languages; null: none</summary>
    public JsonObject? T { get; set; }

    public Tx AutoUpdateText() => Tx.From(AutoUpdate ?? "", T?["autoUpdate"]);
    public Tx WuaSettingTextOf() => Tx.From(WuaSetting ?? "", T?["wuaSetting"]);
    public List<Tx> RestartReasonTexts() =>
        RestartReasons.Select((r, i) => Tx.From(r, T?["restartReasons"] is JsonArray a && i < a.Count ? a[i] : null)).ToList();

    public string ReadAt { get; set; } = "";
    /// <summary>This node's memory in MB; null: not read (Error says why)</summary>
    public long? TotalMb { get; set; }
    public long? FreeMb { get; set; }
    public string? MemoryError { get; set; }
    /// <summary>The VMs on this node (Hyper-V); null: not read (VmsError says why) - an empty list: no VM</summary>
    public List<VmItem>? Vms { get; set; }
    public string? VmsError { get; set; }
    public PowerShellPolicy Policy { get; set; } = new();
    /// <summary>Hyper-V is installed (its management service exists); false: no Hyper-V (no VM, the capacity column is
    /// not shown); null: not known</summary>
    public bool? HyperV { get; set; }
    /// <summary>Windows' build and update revision (CurrentBuildNumber.UBR, e.g. "20348.2849"); null: not read</summary>
    public string? Build { get; set; }
    public int? BuildNumber { get; set; }
    public int? Ubr { get; set; }
    /// <summary>A restart is pending: Windows Update (Auto Update\RebootRequired) or servicing (CBS RebootPending);
    /// null: not read. PendingFileRenameOperations is listed in RestartReasons but does not count (many drivers and
    /// virus scanners leave it set for good)</summary>
    public bool? RestartPending { get; set; }
    public List<string> RestartReasons { get; set; } = new();
    /// <summary>The servicing packages of cumulative updates that wait for the restart (their key names); null: not read</summary>
    public List<string>? PendingRollups { get; set; }
    /// <summary>Where Windows Update scans: "WSUS &lt;server&gt;" (UseWUServer 1 and WUServer set) or "Windows Update";
    /// null: not read</summary>
    public string? UpdateSource { get; set; }
    /// <summary>Whether Windows Update installs (and then restarts) by itself, from the Group Policy values
    /// (NodeLocal.AutoUpdatePolicy): true only with AUOptions 4 (scheduled install); false with NoAutoUpdate 1 or AUOptions
    /// 2, 3, 7; null: not known (no policy - the OS default applies -, AUOptions 5 - the local admin chooses -, an unknown
    /// value, or not read). AutoUpdate says in words which values were read and what they mean.</summary>
    public bool? AutoInstall { get; set; }
    public string? AutoUpdate { get; set; }
    /// <summary>Q4: Windows Update's own setting (WUA IAutomaticUpdatesSettings.NotificationLevel: 0 not configured,
    /// 1 disabled, 2 notify before download, 3 notify before install, 4 scheduled install), shown as information only -
    /// never read as "safe" (AutoInstall comes from the policy alone); null: not read (WuaError says why)</summary>
    public int? WuaNotificationLevel { get; set; }
    public string? WuaSetting { get; set; }
    /// <summary>Exchange Server is installed (HKLM\SOFTWARE\Microsoft\ExchangeServer\v14 or v15 \Setup): a DAG member;
    /// null: not read</summary>
    public bool? Exchange { get; set; }
    /// <summary>The cluster's administrative access point (MSCluster_Cluster.AdministrativeAccessPoint: 0 none - as an
    /// Exchange DAG since 2013 SP1, 1 Active Directory and DNS, 2 DNS only); null: not read or not on this version</summary>
    public int? AccessPoint { get; set; }
}

/// <summary>A VM on this node. NeededMb: the memory a destination must have free to take it while it runs (the memory
/// assigned now when known, else its static or startup memory; 0 when it does not run - an off or saved VM moves without
/// memory). Estimated: the assigned memory of a dynamic-memory VM was not readable (startup memory counted).</summary>
public sealed record VmItem(string Name, string Id, int? State, string StateName, bool Running, long? StartupMb, bool? Dynamic,
    long? MaximumMb, long? AssignedMb, long? NeededMb, bool Estimated)
{
    /// <summary>What Hyper-V does with the VM when the host shuts down or restarts (Msvm_VirtualSystemSettingData.
    /// AutomaticShutdownAction: 2 turn off, 3 save, 4 shut down); null: not read. A VM that is not a cluster role is never
    /// moved by a drain: the restart stops it this way.</summary>
    public int? StopAction { get; init; }
    public string? StopActionName { get; init; }
}

/// <summary>Whether PowerShell runs the run's commands in full language mode. Locked true: it would not (the run refuses
/// with the reason); null: not known (refused as well: unknown is never fine).</summary>
public sealed class PowerShellPolicy
{
    public bool? Locked { get; set; }
    public string Reason { get; set; } = "not read";
    /// <summary>C7-1: Reason coded for the UI's languages (RunText.cs); null: not coded</summary>
    public JsonNode? ReasonT { get; set; }

    public void SetReason(Tx reason)
    {
        Reason = reason.En;
        ReasonT = reason.Node?.DeepClone();
    }

    public Tx ReasonText() => Tx.From(Reason, ReasonT);
    /// <summary>The values read (Q5, round 10 - documented values only): the language mode the run's PowerShell gets
    /// ($ExecutionContext.SessionState.LanguageMode, Codes/PsLanguageMode.cs), AppLocker's Script EnforcementMode from
    /// Get-AppLockerPolicy -Effective -Xml, WDAC user-mode enforcement (Win32_DeviceGuard)</summary>
    public string? LanguageMode { get; set; }
    public string? AppLockerScript { get; set; }
    public int? UserModeCodeIntegrity { get; set; }
}

public sealed record NodeLocalInput
{
    public WmiRows Os { get; init; } = WmiRows.Failed("not read");
    /// <summary>null: Hyper-V is not installed (no root/virtualization/v2): no VM, not an error</summary>
    public WmiRows? Vms { get; init; }
    public WmiRows? MemorySettings { get; init; }
    /// <summary>Win32_PerfFormattedData_BalancerStats_HyperVDynamicMemoryVM (Name = VM name, PhysicalMemory MB); optional</summary>
    public WmiRows? Balancer { get; init; }
    public bool PolicyRead { get; init; }
    public string? PolicyError { get; init; }
    /// <summary>Q5: $ExecutionContext.SessionState.LanguageMode as a PowerShell started like the run's commands printed it
    /// (a PSLanguageMode member's name); null: not read (PolicyError says why)</summary>
    public string? LanguageMode { get; init; }
    /// <summary>Q5: Get-AppLockerPolicy -Effective -Xml as printed; null: not read (PolicyError says why)</summary>
    public string? AppLockerXml { get; init; }
    /// <summary>Win32_DeviceGuard.UsermodeCodeIntegrityPolicyEnforcementStatus (0 off, 1 audit, 2 enforced); null: not read</summary>
    public int? UserModeCodeIntegrity { get; init; }
    public DateTimeOffset ReadAt { get; init; }
    /// <summary>Msvm_VirtualSystemSettingData of the realized VMs (InstanceID "Microsoft:&lt;VM GUID&gt;",
    /// AutomaticShutdownAction); optional - without it the VMs' stop action is unknown</summary>
    public WmiRows? VmSettings { get; init; }
    /// <summary>The Hyper-V management service exists (null: not known)</summary>
    public bool? HyperV { get; init; }
    /// <summary>The registry values read for the build, a pending restart, Windows Update's source and policy, Exchange
    /// (null: not read, with RegistryError)</summary>
    public NodeRegistry? Registry { get; init; }
    public string? RegistryError { get; init; }
    /// <summary>MSCluster_Cluster.AdministrativeAccessPoint (null: not read)</summary>
    public int? AccessPoint { get; init; }
    /// <summary>Q4: WUA's NotificationLevel (Microsoft.Update.AutoUpdate Settings), null: not read (WuaError)</summary>
    public int? WuaNotificationLevel { get; init; }
    public string? WuaError { get; init; }
}

/// <summary>Registry values (HKLM), as read; null: absent</summary>
public sealed record NodeRegistry
{
    public string? CurrentBuildNumber { get; init; }
    public int? Ubr { get; init; }
    public bool WuRebootRequired { get; init; }
    public bool CbsRebootPending { get; init; }
    /// <summary>PendingRestart.PendingRollups: the cumulative update packages that wait for a restart; null: not read</summary>
    public IReadOnlyList<string>? PendingRollups { get; init; }
    public bool PendingFileRename { get; init; }
    public string? WuServer { get; init; }
    public int? UseWuServer { get; init; }
    public int? NoAutoUpdate { get; init; }
    public int? AuOptions { get; init; }
    public int? ScheduledInstallDay { get; init; }
    public int? ScheduledInstallTime { get; init; }
    public int? NoAutoRebootWithLoggedOnUsers { get; init; }
    public int? AlwaysAutoRebootAtScheduledTime { get; init; }
    public bool Exchange { get; init; }
}

public static class NodeLocal
{
    public const int MaxVms = 1000;
    /// <summary>The namespaces of the node's Hyper-V queries (WithHyperV's query callback): root\virtualization\v2, root\cimv2</summary>
    public const string VirtualizationScope = "virtualization", Cimv2Scope = "cimv2";

    /// <summary>Hyper-V is installed when its management service (vmms) exists: <paramref name="serviceKeyExists"/> reads
    /// that registry key (no error text is ever compared); null when the key could not be read - not known, never a guess</summary>
    public static bool? HyperVInstalled(Func<bool> serviceKeyExists)
    {
        try
        {
            return serviceKeyExists();
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            return null;
        }
    }

    /// <summary>The Hyper-V part of the node's read (C6-4). No Hyper-V (false): no query at all - nothing of
    /// root\virtualization\v2 (Msvm_*) and not the Hyper-V memory counters; the report says "no Hyper-V". Installed or not
    /// known (null): the VMs, their memory and stop action (a failed read is then reported, never "no VM"); not known stays
    /// null in the report. <paramref name="query"/>: (scope, WQL, properties) -> rows.</summary>
    public static NodeLocalInput WithHyperV(NodeLocalInput input, bool? hyperV, Func<string, string, string[], WmiRows> query)
    {
        input = input with { HyperV = hyperV };
        if (hyperV == false)
            return input;
        return input with
        {
            Vms = query(VirtualizationScope, "SELECT Name, ElementName, EnabledState FROM Msvm_ComputerSystem",
                new[] { "Name", "ElementName", "EnabledState" }),
            MemorySettings = query(VirtualizationScope, "SELECT InstanceID, VirtualQuantity, DynamicMemoryEnabled, Limit, Reservation FROM Msvm_MemorySettingData",
                new[] { "InstanceID", "VirtualQuantity", "DynamicMemoryEnabled", "Limit", "Reservation" }),
            Balancer = query(Cimv2Scope, "SELECT Name, PhysicalMemory FROM Win32_PerfFormattedData_BalancerStats_HyperVDynamicMemoryVM",
                new[] { "Name", "PhysicalMemory" }),
            // what the host's restart does with a VM that is not a cluster role (turn off, save, shut down)
            VmSettings = query(VirtualizationScope, "SELECT InstanceID, AutomaticShutdownAction FROM Msvm_VirtualSystemSettingData " +
                "WHERE VirtualSystemType = 'Microsoft:Hyper-V:System:Realized'", new[] { "InstanceID", "AutomaticShutdownAction" }),
        };
    }
    /// <summary>Msvm_ComputerSystem.EnabledState as shown (Codes/MsvmComputerSystem.cs): Hyper-V Manager's words for 2, 3
    /// and 32769, the doc's names for the rest; an undocumented state "Unknown (n)"</summary>
    public static readonly IReadOnlyDictionary<int, string> VmStates = MsvmComputerSystem.EnabledState.Names
        .ToDictionary(kv => kv.Key, kv => kv.Key switch
        {
            MsvmComputerSystem.EnabledState.Enabled => "Running",
            MsvmComputerSystem.EnabledState.Disabled => "Off",
            MsvmComputerSystem.EnabledState.Suspended => "Saved",
            _ => kv.Value,
        });

    public static NodeLocalReport Build(NodeLocalInput input)
    {
        var report = new NodeLocalReport { ReadAt = input.ReadAt.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ", CultureInfo.InvariantCulture) };
        var os = input.Os.Ok ? input.Os.Rows!.FirstOrDefault() : null;
        var total = Long(os, "TotalVisibleMemorySize");
        var free = Long(os, "FreePhysicalMemory");
        if (total is > 0 && free is >= 0)
        {
            report.TotalMb = total / 1024;
            report.FreeMb = free / 1024;
        }
        else
            report.MemoryError = input.Os.Error ?? "Win32_OperatingSystem gave no memory values";
        (report.Vms, report.VmsError) = Vms(input);
        report.Policy = Policy(input);
        report.HyperV = input.HyperV;
        report.AccessPoint = input.AccessPoint;
        if (input.Registry is { } reg)
        {
            report.BuildNumber = int.TryParse(reg.CurrentBuildNumber, NumberStyles.Integer, CultureInfo.InvariantCulture, out var b) ? b : null;
            report.Ubr = reg.Ubr;
            report.Build = report.BuildNumber is { } bn ? (reg.Ubr is { } u ? string.Create(CultureInfo.InvariantCulture, $"{bn}.{u}") : bn.ToString(CultureInfo.InvariantCulture)) : null;
            var reasons = new List<Tx>();
            if (reg.WuRebootRequired)
                reasons.Add(Tx.Of("local.restart.wu", "Windows Update: RebootRequired"));
            if (reg.CbsRebootPending)
                reasons.Add(Tx.Of("local.restart.cbs", "servicing (CBS): RebootPending"));
            report.RestartPending = reg.WuRebootRequired || reg.CbsRebootPending;
            report.PendingRollups = reg.PendingRollups?.ToList();
            if (reg.PendingFileRename)
                reasons.Add(Tx.Of("local.restart.file_rename", "PendingFileRenameOperations set (not counted: drivers and virus scanners often leave it)"));
            report.RestartReasons = reasons.Select(r => r.En).ToList();
            report.UpdateSource = reg.UseWuServer == 1 && !string.IsNullOrWhiteSpace(reg.WuServer) ? $"WSUS {reg.WuServer.Trim()}" : "Windows Update";
            var (autoInstall, autoUpdate) = AutoUpdatePolicyTx(reg);
            (report.AutoInstall, report.AutoUpdate) = (autoInstall, autoUpdate.En);
            report.Exchange = reg.Exchange;
            report.T = Tx.Texts(("autoUpdate", autoUpdate)) ?? new JsonObject();
            if (Tx.List(reasons) is { } coded)
                report.T["restartReasons"] = coded;
        }
        report.WuaNotificationLevel = input.WuaNotificationLevel;
        var wua = WuaSettingTx(input.WuaNotificationLevel, input.WuaError);
        report.WuaSetting = wua.En;
        if (wua.Node != null)
            (report.T ??= new JsonObject())["wuaSetting"] = wua.Node.DeepClone();
        return report;
    }

    /// <summary>Q4 (decided 2026-12-19): Windows Update's own setting in words - information only. It never makes a node
    /// "safe" for the staged mode: only the Group Policy decides (AutoUpdatePolicy), and without one it stays "not known".</summary>
    public static string WuaSettingText(int? level, string? error) => WuaSettingTx(level, error).En;

    public static Tx WuaSettingTx(int? level, string? error)
    {
        Tx what = level switch
        {
            null => string.IsNullOrWhiteSpace(error) ? Tx.Of("local.wua.not_read", "not read")
                : Tx.Of("local.wua.not_read_because", "not read ({error})", ("error", error)),
            0 => Tx.Of("local.wua.0", "0 not configured"),
            1 => Tx.Of("local.wua.1", "1 disabled"),
            2 => Tx.Of("local.wua.2", "2 notify before download"),
            3 => Tx.Of("local.wua.3", "3 notify before install"),
            4 => Tx.Of("local.wua.4", "4 scheduled install"),
            { } v => Tx.Of("local.wua.unknown", "{value} unknown value", ("value", v)),
        };
        return Tx.Of("local.wua.setting", "Windows Update's own setting (NotificationLevel): {what} - information only, never read as safe", ("what", what));
    }

    private static readonly Tx[] Days =
    {
        Tx.Of("local.day.0", "every day"), Tx.Of("local.day.1", "Sunday"), Tx.Of("local.day.2", "Monday"), Tx.Of("local.day.3", "Tuesday"),
        Tx.Of("local.day.4", "Wednesday"), Tx.Of("local.day.5", "Thursday"), Tx.Of("local.day.6", "Friday"), Tx.Of("local.day.7", "Saturday"),
    };

    /// <summary>The Windows Update Group Policy (HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU) in words, and
    /// whether it installs by itself. AUOptions per Microsoft's documentation ("Configure Automatic Updates"): 2 notify for
    /// download and install, 3 download automatically and notify for install, 4 download automatically and install at the
    /// scheduled time (the only value that installs - and then restarts - by itself; ScheduledInstallDay 0 every day, 1-7
    /// Sunday-Saturday, ScheduledInstallTime 0-23), 5 the local admin chooses, 7 download automatically, notify for install,
    /// notify for restart (Windows Server 2016 and later). NoAutoUpdate 1 turns automatic updates off. No policy: the OS
    /// default applies (not a policy value, so it is not guessed: null). An unknown value is never "ok": null.</summary>
    public static (bool? AutoInstall, string Text) AutoUpdatePolicy(NodeRegistry reg)
    {
        var (auto, text) = AutoUpdatePolicyTx(reg);
        return (auto, text.En);
    }

    /// <summary>AutoUpdatePolicy with its text coded for the UI's languages (C7-1)</summary>
    public static (bool? AutoInstall, Tx Text) AutoUpdatePolicyTx(NodeRegistry reg)
    {
        if (reg.NoAutoUpdate == 1)
            return (false, Tx.Of("local.au.off", "NoAutoUpdate 1: automatic updates are off - Windows Update installs nothing by itself"));
        if (reg.NoAutoUpdate is { } nau and not 0)
            return (null, Tx.Of("local.au.nau_unknown", "NoAutoUpdate {value}: unknown value - whether it installs by itself is not known", ("value", nau)));
        switch (reg.AuOptions)
        {
            case null:
                return (null, Tx.Of("local.au.none", "no AUOptions policy: the OS default applies (no policy set) - whether it installs by itself is not known"));
            case 2:
                return (false, Tx.Of("local.au.2", "AUOptions 2: notify before download and install - installs nothing by itself"));
            case 3:
                return (false, Tx.Of("local.au.3", "AUOptions 3: downloads by itself, notifies before install - installs nothing by itself"));
            case 5:
                return (null, Tx.Of("local.au.5", "AUOptions 5: the local admin chooses the setting (not read) - whether it installs by itself is not known"));
            case 7:
                return (false, Tx.Of("local.au.7", "AUOptions 7: downloads by itself, notifies before install and before restart - installs and restarts nothing by itself"));
            case 4:
                Tx day = reg.ScheduledInstallDay switch
                {
                    null => Tx.Of("local.au.day_not_set", "day not set (every day)"),
                    { } d when d >= 0 && d <= 7 => Days[d],
                    { } d => Tx.Of("local.au.day_unknown", "unknown day {value}", ("value", d)),
                };
                Tx time = reg.ScheduledInstallTime switch
                {
                    null => Tx.Of("local.au.time_not_set", "time not set (03:00)"),
                    { } h when h >= 0 && h <= 23 => string.Create(CultureInfo.InvariantCulture, $"{h:00}:00"),
                    { } h => Tx.Of("local.au.time_unknown", "unknown time {value}", ("value", h)),
                };
                var text = Tx.Of("local.au.4", "AUOptions 4: installs by itself at the scheduled time ({day}, {time}), then restarts the node",
                    ("day", day), ("time", time));
                if (reg.NoAutoRebootWithLoggedOnUsers == 1)
                    text += Tx.Of("local.au.no_reboot_logged_on", "; NoAutoRebootWithLoggedOnUsers 1: not while a user is logged on");
                if (reg.AlwaysAutoRebootAtScheduledTime == 1)
                    text += Tx.Of("local.au.always_reboot", "; AlwaysAutoRebootAtScheduledTime 1: restarts then even with users logged on");
                return (true, text);
            case { } o:
                return (null, Tx.Of("local.au.unknown", "AUOptions {value}: unknown value - whether it installs by itself is not known", ("value", o)));
        }
    }

    private static (List<VmItem>?, string?) Vms(NodeLocalInput input)
    {
        if (input.Vms == null)
            return (new List<VmItem>(), null);   // no Hyper-V: no VM
        if (!input.Vms.Ok)
            return (null, input.Vms.Error ?? "not read");
        if (input.MemorySettings is not { Ok: true } settings)
            return (null, "VM memory not read: " + (input.MemorySettings?.Error ?? "not read"));
        // the VM's own memory setting: InstanceID "Microsoft:<VM GUID>\..." (a checkpoint's settings carry its own GUID)
        var memory = new Dictionary<string, IReadOnlyDictionary<string, object?>>(StringComparer.OrdinalIgnoreCase);
        foreach (var row in settings.Rows!)
        {
            var id = Text(row, "InstanceID");
            if (id == null || !id.StartsWith("Microsoft:", StringComparison.OrdinalIgnoreCase))
                continue;
            var rest = id["Microsoft:".Length..];
            var slash = rest.IndexOf('\\');
            var guid = slash < 0 ? rest : rest[..slash];
            memory.TryAdd(guid, row);
        }
        var assigned = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
        if (input.Balancer is { Ok: true } balancer)
            foreach (var row in balancer.Rows!)
                if (Text(row, "Name") is { } n && Long(row, "PhysicalMemory") is { } mb)
                    assigned[n] = mb;
        // the realized VM's settings: InstanceID "Microsoft:<VM GUID>" (a checkpoint's settings have another form)
        var stop = new Dictionary<string, int?>(StringComparer.OrdinalIgnoreCase);
        if (input.VmSettings is { Ok: true } vss)
            foreach (var row in vss.Rows!)
            {
                var id = Text(row, "InstanceID");
                if (id == null || !id.StartsWith("Microsoft:", StringComparison.OrdinalIgnoreCase))
                    continue;
                var guid = id["Microsoft:".Length..];
                if (Guid.TryParse(guid, out _))
                    stop.TryAdd(guid, Int(row, "AutomaticShutdownAction"));
            }
        var vms = new List<VmItem>();
        foreach (var row in input.Vms.Rows!)
        {
            // the host itself is also a Msvm_ComputerSystem: a VM's Name is its GUID (no caption text compared)
            var id = Text(row, "Name");
            if (id == null || !Guid.TryParse(id, out _))
                continue;
            var name = Text(row, "ElementName") ?? id;
            var state = Int(row, "EnabledState");
            // C9-4: by the documented codes, fail safe - only off (3) or saved (32769) is not running
            var running = MsvmComputerSystem.EnabledState.Running(state);
            memory.TryGetValue(id, out var m);
            var startup = Long(m, "VirtualQuantity");
            var dynamic = Bool(m, "DynamicMemoryEnabled");
            long? now = assigned.TryGetValue(name, out var a) ? a : null;
            long? needed;
            var estimated = false;
            if (!running)
                needed = 0;
            else if (startup == null)
                needed = null;   // unknown: the capacity check refuses
            else if (dynamic == true)
            {
                needed = now is { } n2 ? Math.Max(n2, startup.Value) : startup;
                estimated = now == null;
            }
            else
                needed = startup;
            vms.Add(new VmItem(Cut(name), id, state, state is { } st && VmStates.TryGetValue(st, out var sn) ? sn : $"Unknown ({state})",
                running, startup, dynamic, dynamic == true ? Long(m, "Limit") : null, now, needed, estimated)
            {
                StopAction = stop.TryGetValue(id, out var action) ? action : null,
                StopActionName = stop.TryGetValue(id, out var a2) ? StopActionName(a2) : null,
            });
            if (vms.Count >= MaxVms)
                break;
        }
        return (vms.OrderBy(v => v.Name, StringComparer.OrdinalIgnoreCase).ToList(), null);
    }

    /// <summary>Msvm_VirtualSystemSettingData.AutomaticShutdownAction as Hyper-V Manager names it</summary>
    public static string StopActionName(int? action) => action switch
    {
        2 => "turn off",
        3 => "save",
        4 => "shut down",
        null => "unknown",
        _ => string.Create(CultureInfo.InvariantCulture, $"unknown ({action})"),
    };

    /// <summary>Full language mode or not, from documented values only (Q5, round 10; never from a text PowerShell prints
    /// in its own language, never from undocumented registry numbers): the language mode the run's PowerShell gets
    /// (PSLanguageMode, by its member name), AppLocker's Script rule collection (EnforcementModeType), WDAC's user-mode
    /// enforcement. Locked when the language mode is not FullLanguage, AppLocker enforces script rules, or WDAC
    /// enforces; unknown (null - the run refuses) when a value was not read or is not a documented one.</summary>
    public static PowerShellPolicy Policy(NodeLocalInput input)
    {
        var p = new PowerShellPolicy { LanguageMode = input.LanguageMode?.Trim(), UserModeCodeIntegrity = input.UserModeCodeIntegrity };
        if (!input.PolicyRead || input.LanguageMode == null || input.AppLockerXml == null)
        {
            p.Locked = null;
            p.SetReason(Tx.Of("local.ps.not_read", "not read: {error}", ("error", input.PolicyError ?? "-")));
            return p;
        }
        var reasons = new List<Tx>();
        var unknown = new List<Tx>();
        var mode = PsLanguageMode.Parse(input.LanguageMode);
        if (mode == null)
            unknown.Add(Tx.Of("local.ps.mode_unknown", "language mode not known: {value}", ("value", Cut(input.LanguageMode.Trim(), 120))));
        else if (mode != PsLanguageMode.FullLanguage)
            reasons.Add(Tx.Of("local.ps.mode", "PowerShell runs in {mode}", ("mode", PsLanguageMode.Names[mode.Value])));
        try
        {
            p.AppLockerScript = AppLockerPolicy.ScriptEnforcementMode(input.AppLockerXml);
            if (p.AppLockerScript == AppLockerPolicy.Enabled)
                reasons.Add(Tx.Of("local.ps.applocker", "AppLocker script rules are enforced (PowerShell runs commands in constrained language mode)"));
            else if (!AppLockerPolicy.EnforcementModes.Contains(p.AppLockerScript))
                unknown.Add(Tx.Of("local.ps.applocker_unknown", "AppLocker Script EnforcementMode not known: {value}", ("value", Cut(p.AppLockerScript, 60))));
        }
        catch (Exception ex) when (ex is System.Xml.XmlException or FormatException)
        {
            unknown.Add(Tx.Of("local.ps.applocker_unreadable", "AppLocker policy not readable: {error}", ("error", Cut(ex.Message, 200))));
        }
        if (input.UserModeCodeIntegrity == 2)
            reasons.Add(Tx.Of("local.ps.wdac", "Windows Defender Application Control enforces user-mode code integrity (constrained language mode)"));
        p.Locked = reasons.Count > 0 ? true : unknown.Count > 0 ? null : false;
        p.SetReason(reasons.Count + unknown.Count > 0 ? Tx.Join("; ", reasons.Concat(unknown).ToList())
            : Tx.Of("local.ps.full", "full language mode: PowerShell runs in FullLanguage, no enforced AppLocker script rules, no enforced WDAC user-mode policy"));
        return p;
    }

    /// <summary>Q5: the policy read's output (PolicyReadScript) split into the language mode and the AppLocker XML; the
    /// marker lines are the agent's own, the values PowerShell's. Missing: null with the reason.</summary>
    public static (string? Mode, string? Xml, string? Error) ParsePolicyRead(string? stdout, string? stderr, int exitCode)
    {
        var text = (stdout ?? "").Replace("\r\n", "\n");
        var modeAt = text.IndexOf(PolicyModeMarker, StringComparison.Ordinal);
        var xmlAt = text.IndexOf(PolicyXmlMarker, StringComparison.Ordinal);
        var errAt = text.IndexOf(PolicyAppLockerErrorMarker, StringComparison.Ordinal);
        string? mode = null, xml = null, error = null;
        if (modeAt >= 0)
        {
            var end = text.IndexOf('\n', modeAt);
            mode = text[(modeAt + PolicyModeMarker.Length)..(end < 0 ? text.Length : end)].Trim();
            if (mode.Length == 0) mode = null;
        }
        if (errAt >= 0)
            error = "Get-AppLockerPolicy: " + Cut(text[(errAt + PolicyAppLockerErrorMarker.Length)..].Trim(), 300);
        else if (xmlAt >= 0)
        {
            xml = text[(xmlAt + PolicyXmlMarker.Length)..].Trim();
            if (xml.Length == 0) xml = null;
        }
        if (mode == null)
            error = $"language mode not read (exit {exitCode}){(string.IsNullOrWhiteSpace(stderr) ? "" : ": " + Cut(stderr.Trim(), 300))}"
                + (error != null ? "; " + error : "");
        else if (xml == null && error == null)
            error = $"AppLocker policy not read (exit {exitCode}){(string.IsNullOrWhiteSpace(stderr) ? "" : ": " + Cut(stderr.Trim(), 300))}";
        return (mode, xml, error);
    }

    public const string PolicyModeMarker = "OCTOFLEET-LANGUAGEMODE=", PolicyXmlMarker = "OCTOFLEET-APPLOCKER-XML=",
        PolicyAppLockerErrorMarker = "OCTOFLEET-APPLOCKER-ERROR=";

    /// <summary>Q5: the read-only script the agent runs in a PowerShell started like the run's commands (no profile, not
    /// interactive): the session's language mode (about_Language_Modes), then the effective AppLocker policy as XML.
    /// Only reads; runs in ConstrainedLanguage too (string output, one cmdlet).</summary>
    public const string PolicyReadScript =
        "$ProgressPreference = 'SilentlyContinue'; " +
        "'" + PolicyModeMarker + "' + $ExecutionContext.SessionState.LanguageMode; " +
        "try { $x = Get-AppLockerPolicy -Effective -Xml -ErrorAction Stop; '" + PolicyXmlMarker + "'; $x } " +
        "catch { '" + PolicyAppLockerErrorMarker + "' + $_.Exception.Message }";

    private static string Cut(string text, int max) => text.Length <= max ? text : text[..max] + "...";

    private static object? Value(IReadOnlyDictionary<string, object?>? row, string name) =>
        row != null && row.TryGetValue(name, out var v) ? v : null;

    private static string? Text(IReadOnlyDictionary<string, object?>? row, string name) =>
        Value(row, name) is { } v && Convert.ToString(v, CultureInfo.InvariantCulture) is { Length: > 0 } s ? s : null;

    private static long? Long(IReadOnlyDictionary<string, object?>? row, string name) =>
        Value(row, name) switch
        {
            null => null,
            string s => long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out var l) ? l : null,
            IConvertible c => TryConvert(c),
            _ => null,
        };

    private static long? TryConvert(IConvertible c)
    {
        try { return c.ToInt64(CultureInfo.InvariantCulture); }
        catch (Exception ex) when (ex is FormatException or InvalidCastException or OverflowException) { return null; }
    }

    private static int? Int(IReadOnlyDictionary<string, object?>? row, string name) =>
        Long(row, name) is { } l and >= int.MinValue and <= int.MaxValue ? (int)l : null;

    private static bool? Bool(IReadOnlyDictionary<string, object?>? row, string name) => Value(row, name) as bool?;

    private static string Cut(string text) => text.Length <= ClusterInventory.MaxText ? text : text[..ClusterInventory.MaxText];
}
