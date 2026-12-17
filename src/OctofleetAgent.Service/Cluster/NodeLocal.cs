using System.Globalization;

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
    public string ReadAt { get; set; } = "";
    /// <summary>This node's memory in MB; null: not read (Error says why)</summary>
    public long? TotalMb { get; set; }
    public long? FreeMb { get; set; }
    public string? MemoryError { get; set; }
    /// <summary>The VMs on this node (Hyper-V); null: not read (VmsError says why) - an empty list: no VM</summary>
    public List<VmItem>? Vms { get; set; }
    public string? VmsError { get; set; }
    public PowerShellPolicy Policy { get; set; } = new();
}

/// <summary>A VM on this node. NeededMb: the memory a destination must have free to take it while it runs (the memory
/// assigned now when known, else its static or startup memory; 0 when it does not run - an off or saved VM moves without
/// memory). Estimated: the assigned memory of a dynamic-memory VM was not readable (startup memory counted).</summary>
public sealed record VmItem(string Name, string Id, int? State, string StateName, bool Running, long? StartupMb, bool? Dynamic,
    long? MaximumMb, long? AssignedMb, long? NeededMb, bool Estimated);

/// <summary>Whether PowerShell runs the run's commands in full language mode. Locked true: it would not (the run refuses
/// with the reason); null: not known (refused as well: unknown is never fine).</summary>
public sealed class PowerShellPolicy
{
    public bool? Locked { get; set; }
    public string Reason { get; set; } = "not read";
    /// <summary>The values read: __PSLockdownPolicy, AppLocker script EnforcementMode, WDAC user-mode enforcement</summary>
    public string? LockdownPolicy { get; set; }
    public int? AppLockerScriptMode { get; set; }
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
    /// <summary>The system environment variable __PSLockdownPolicy (absent: null)</summary>
    public string? LockdownPolicy { get; init; }
    /// <summary>HKLM\SOFTWARE\Policies\Microsoft\Windows\SrpV2\Script EnforcementMode (absent: null; 1 enforce, 0 audit)</summary>
    public int? AppLockerScriptMode { get; init; }
    /// <summary>Win32_DeviceGuard.UsermodeCodeIntegrityPolicyEnforcementStatus (0 off, 1 audit, 2 enforced); null: not read</summary>
    public int? UserModeCodeIntegrity { get; init; }
    public DateTimeOffset ReadAt { get; init; }
}

public static class NodeLocal
{
    public const int MaxVms = 1000;
    /// <summary>Msvm_ComputerSystem.EnabledState: 2 Enabled (running), 3 Disabled (off), 32768 Paused, 32769 Suspended
    /// (saved), 32770 Starting, 32773 Saving, 32774 Stopping, 32776 Pausing, 32777 Resuming</summary>
    public static readonly IReadOnlyDictionary<int, string> VmStates = new Dictionary<int, string>
    {
        [2] = "Running", [3] = "Off", [6] = "Off (enabled but offline)", [32768] = "Paused", [32769] = "Saved", [32770] = "Starting",
        [32773] = "Saving", [32774] = "Stopping", [32776] = "Pausing", [32777] = "Resuming",
    };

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
        return report;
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
        var vms = new List<VmItem>();
        foreach (var row in input.Vms.Rows!)
        {
            // the host itself is also a Msvm_ComputerSystem: a VM's Name is its GUID (no caption text compared)
            var id = Text(row, "Name");
            if (id == null || !Guid.TryParse(id, out _))
                continue;
            var name = Text(row, "ElementName") ?? id;
            var state = Int(row, "EnabledState");
            var running = state is 2 or 32768 or 32770 or 32776 or 32777;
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
                running, startup, dynamic, dynamic == true ? Long(m, "Limit") : null, now, needed, estimated));
            if (vms.Count >= MaxVms)
                break;
        }
        return (vms.OrderBy(v => v.Name, StringComparer.OrdinalIgnoreCase).ToList(), null);
    }

    /// <summary>Full language mode or not, from three values (never from a text PowerShell prints)</summary>
    public static PowerShellPolicy Policy(NodeLocalInput input)
    {
        var p = new PowerShellPolicy
        {
            LockdownPolicy = input.LockdownPolicy, AppLockerScriptMode = input.AppLockerScriptMode,
            UserModeCodeIntegrity = input.UserModeCodeIntegrity,
        };
        if (!input.PolicyRead)
        {
            p.Locked = null;
            p.Reason = "not read: " + (input.PolicyError ?? "-");
            return p;
        }
        var reasons = new List<string>();
        // __PSLockdownPolicy: PowerShell's system lockdown switch; 8 is the documented "no lockdown" value
        if (!string.IsNullOrWhiteSpace(input.LockdownPolicy) && input.LockdownPolicy.Trim() != "8")
            reasons.Add($"__PSLockdownPolicy is {input.LockdownPolicy.Trim()} (constrained language mode)");
        if (input.AppLockerScriptMode == 1)
            reasons.Add("AppLocker script rules are enforced (PowerShell runs commands in constrained language mode)");
        if (input.UserModeCodeIntegrity == 2)
            reasons.Add("Windows Defender Application Control enforces user-mode code integrity (constrained language mode)");
        p.Locked = reasons.Count > 0;
        p.Reason = reasons.Count > 0 ? string.Join("; ", reasons) : "full language mode: no lockdown policy, no enforced AppLocker script rules, no enforced WDAC user-mode policy";
        return p;
    }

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
