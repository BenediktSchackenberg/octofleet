using System.Text.Json;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// Settings -> Failover clusters set to Off: the agent skips the detailed cluster inventory (roles, CSVs, S2D pool,
/// disks, jobs - ClusterInventoryProbe). The cheap membership check (member, name, nodes, S2D, state) always runs, and the
/// restart guard and the maintenance-window-only rule for cluster nodes never look at this switch.
///
/// The agent learns it from the live-data answer it already reads for its pacing (<c>"clusterDetail": true|false</c>);
/// an answer without it (an older server) changes nothing. The last "off" is kept in a marker file, so a system inventory
/// right after an agent restart - before the first live-data answer - does not read the details either. No timer, no
/// polling of its own. Pure apart from the marker file's path (tested off Windows).
/// </summary>
public static class ClusterDetailSwitch
{
    private static readonly object Gate = new();
    private static bool? _detail;

    /// <summary>%ProgramData%\Octofleet\cluster-detail-off: exists while the server says off</summary>
    public static string MarkerPath { get; set; } = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Octofleet", "cluster-detail-off");

    /// <summary>Whether to read the detailed cluster inventory: the server's last answer, else the marker file, else on</summary>
    public static bool Detail
    {
        get
        {
            lock (Gate)
            {
                _detail ??= !File.Exists(MarkerPath);
                return _detail.Value;
            }
        }
    }

    /// <summary>The server's switch from a live-data answer: true / false, or null when the answer does not carry it</summary>
    public static bool? FromAnswer(JsonElement root) =>
        root.ValueKind == JsonValueKind.Object && root.TryGetProperty("clusterDetail", out var value)
            ? value.ValueKind switch { JsonValueKind.True => true, JsonValueKind.False => false, _ => null }
            : null;

    /// <summary>Takes the answer's switch; returns the new value when it changed (for one log line), else null.
    /// The marker file follows the change only - nothing is written while it stays the same.</summary>
    public static bool? Apply(JsonElement root)
    {
        var fromServer = FromAnswer(root);
        if (fromServer is not { } detail)
            return null;
        lock (Gate)
        {
            var before = _detail ?? !File.Exists(MarkerPath);
            _detail = detail;
            if (before == detail)
                return null;
            try
            {
                if (detail)
                    File.Delete(MarkerPath);
                else
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(MarkerPath)!);
                    File.WriteAllText(MarkerPath, "Settings -> Failover clusters: Off");
                }
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                // kept in memory; only a restart before the next answer would read the details once
            }
            return detail;
        }
    }

    /// <summary>For tests: forget the value read so far</summary>
    public static void Reset()
    {
        lock (Gate) _detail = null;
    }
}
