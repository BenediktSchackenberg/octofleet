using System.Text.Json;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service.Discovery;

/// <summary>
/// Which neighbor-table entries the agent leaves out of its report: those seen on a container or virtual bridge
/// (docker0, br-*, veth*, Hyper-V's Default Switch, WSL ...). The patterns come with the server's policy
/// (skipInterfaces, shell-style: * and ?, case-sensitive like interface names -
/// veth* must not catch Hyper-V's "vEthernet (External)", the host's own LAN); the defaults apply when the server sends none
/// (an older server). The server filters broadcast, multicast and unresolved entries and checks the interfaces again.
/// </summary>
public static class NeighborFilter
{
    public static readonly string[] DefaultSkipInterfaces =
    {
        "docker0", "br-*", "veth*", "virbr*", "cni*", "flannel*", "cali*", "vEthernet (Default Switch)", "vEthernet (WSL*)"
    };

    /// <summary>Report interval without an answer (no policy, an older server): one hour, as before</summary>
    public static readonly TimeSpan DefaultReportInterval = TimeSpan.FromHours(1);
    public const int MinReportMinutes = 15;
    public const int MaxReportMinutes = 1440;

    /// <summary>
    /// How often the agent reports its neighbor table: the policy's reportMinutes (Settings -> Discovery -> Discovery
    /// schedule), kept within 15 minutes and 24 hours; the default when the answer has none (an older server)
    /// </summary>
    public static TimeSpan ReportInterval(JsonElement policy)
    {
        if (!policy.TryGetProperty("reportMinutes", out var value) || value.ValueKind != JsonValueKind.Number
            || !value.TryGetInt32(out var minutes))
            return DefaultReportInterval;
        return TimeSpan.FromMinutes(Math.Clamp(minutes, MinReportMinutes, MaxReportMinutes));
    }

    /// <summary>The interface patterns of the policy answer, or the defaults when it has none</summary>
    public static IReadOnlyList<string> Patterns(JsonElement policy)
    {
        if (!policy.TryGetProperty("skipInterfaces", out var list) || list.ValueKind != JsonValueKind.Array)
            return DefaultSkipInterfaces;
        return list.EnumerateArray()
            .Where(item => item.ValueKind == JsonValueKind.String)
            .Select(item => item.GetString()!)
            .Where(pattern => !string.IsNullOrWhiteSpace(pattern))
            .ToArray();
    }

    /// <summary>True when the interface matches one of the patterns</summary>
    public static bool Skip(string? interfaceAlias, IReadOnlyList<string> patterns)
    {
        if (string.IsNullOrEmpty(interfaceAlias)) return false;
        foreach (var pattern in patterns)
        {
            var regex = "^" + Regex.Escape(pattern).Replace("\\*", ".*").Replace("\\?", ".") + "$";
            if (Regex.IsMatch(interfaceAlias, regex, RegexOptions.CultureInvariant)) return true;
        }
        return false;
    }
}
