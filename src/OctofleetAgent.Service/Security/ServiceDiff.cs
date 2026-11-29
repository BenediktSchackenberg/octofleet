namespace OctofleetAgent.Service.Security;

/// <summary>A service as the change monitor compares it - the values in the form Win32_Service gave them
/// (StartMode "Auto"/"Manual"/"Disabled"/"Boot"/"System", State "Running"/"Stopped"/"Start Pending"/...).</summary>
public sealed record ServiceState(string DisplayName, string PathName, string StartMode, string State);

/// <summary>One change between two snapshots, as the event the server gets (service.install, .remove, .start,
/// .stop, .config_change)</summary>
public sealed record ServiceChange(string EventType, string Name, ServiceState? Now, ServiceState? Before);

/// <summary>What changed between two snapshots of the services. Pure: no Windows API, tested anywhere.</summary>
public static class ServiceDiff
{
    public static List<ServiceChange> Compare(IReadOnlyDictionary<string, ServiceState> before, IReadOnlyDictionary<string, ServiceState> now)
    {
        var changes = new List<ServiceChange>();
        foreach (var (name, current) in now)
        {
            if (!before.TryGetValue(name, out var previous))
            {
                changes.Add(new ServiceChange("service.install", name, current, null));
                continue;
            }
            if (current.State != previous.State)
            {
                // a pending state is on its way: the final one is reported when it is reached
                if (current.State.EndsWith("Pending", StringComparison.OrdinalIgnoreCase)) continue;
                var type = current.State switch
                {
                    "Running" => "service.start",
                    "Stopped" => "service.stop",
                    _ => "service.config_change",
                };
                changes.Add(new ServiceChange(type, name, current, previous));
            }
            else if (current.PathName != previous.PathName || current.StartMode != previous.StartMode)
            {
                changes.Add(new ServiceChange("service.config_change", name, current, previous));
            }
        }
        foreach (var (name, previous) in before)
        {
            if (!now.ContainsKey(name))
                changes.Add(new ServiceChange("service.remove", name, null, previous));
        }
        return changes;
    }

    /// <summary>A pending state is not taken over into the snapshot: the next comparison still sees the
    /// change from the last final state</summary>
    public static Dictionary<string, ServiceState> Next(IReadOnlyDictionary<string, ServiceState> before, IReadOnlyDictionary<string, ServiceState> now)
    {
        var next = new Dictionary<string, ServiceState>(StringComparer.OrdinalIgnoreCase);
        foreach (var (name, current) in now)
        {
            next[name] = current.State.EndsWith("Pending", StringComparison.OrdinalIgnoreCase) && before.TryGetValue(name, out var previous)
                ? current with { State = previous.State }
                : current;
        }
        return next;
    }

    /// <summary>ServiceControllerStatus / ServiceStartMode names in the form Win32_Service used</summary>
    public static string StateName(string status) => status switch
    {
        "StartPending" => "Start Pending",
        "StopPending" => "Stop Pending",
        "ContinuePending" => "Continue Pending",
        "PausePending" => "Pause Pending",
        _ => status,
    };

    public static string StartModeName(string startType) => startType == "Automatic" ? "Auto" : startType;
}
