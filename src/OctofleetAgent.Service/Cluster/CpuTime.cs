using System.Globalization;

namespace OctofleetAgent.Service.Cluster;

/// <summary>The agent's CPU time as text. Windows counts a process's CPU time in clock ticks of about 15.6 ms, so a value
/// below 16 ms only says "less than one tick" - "0 ms" would be wrong (the read did use CPU). The server shows it the same
/// way (cluster_run.cpu_text).</summary>
public static class CpuTime
{
    public const double TickMs = 16;

    public static string Text(double ms) =>
        ms < TickMs ? "<16 ms" : string.Create(CultureInfo.InvariantCulture, $"{ms:0} ms");
}
