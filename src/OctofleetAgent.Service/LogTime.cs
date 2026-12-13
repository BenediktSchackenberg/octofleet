namespace OctofleetAgent.Service;

/// <summary>
/// Times in log messages: the PC's local time with its offset ("2026-12-13 14:23:42 +01:00"), like the log line's own
/// time stamp (CMTrace format: local) - never a UTC "Z" time in a local log. Reports to the server stay UTC.
/// </summary>
public static class LogTime
{
    public static string Local(DateTimeOffset time) => time.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss zzz", System.Globalization.CultureInfo.InvariantCulture);

    public static string Local(DateTimeOffset? time) => time is { } t ? Local(t) : "-";
}
