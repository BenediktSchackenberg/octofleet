namespace OctofleetAgent.Service;

/// <summary>Which Windows event log entries the agent sends, as event log XPath queries - no Windows API
/// here, so the rules can be tested anywhere. Errors, warnings and critical events of System and
/// Application, failure audits of Security, and a short list of Information events that matter for
/// operations (reboots and shutdowns, new services, installed updates), each by provider AND event ID,
/// so an ID of another provider does not slip in.</summary>
public static class EventLogQueries
{
    public record InfoEvent(string Log, string Provider, int[] Ids, string Why);

    public static readonly InfoEvent[] Allowlist =
    {
        new("System", "User32", new[] { 1074, 1076 }, "planned shutdown or restart with process, user and reason; the reason given after an unexpected one"),
        new("System", "EventLog", new[] { 6005, 6006, 6009 }, "event log started (boot), stopped (clean shutdown), OS version at boot"),
        new("System", "Microsoft-Windows-Kernel-General", new[] { 12, 13 }, "operating system start and shutdown time"),
        new("System", "Service Control Manager", new[] { 7045 }, "a new service was installed"),
        new("System", "Microsoft-Windows-WindowsUpdateClient", new[] { 19 }, "an update was installed"),
    };

    public static readonly string[] Logs = { "System", "Application", "Security" };

    /// <summary>Keywords bits of the Security log's audit results</summary>
    public const long AuditFailure = 0x10000000000000;
    public const long AuditSuccess = 0x20000000000000;

    /// <summary>The XPath query of one log: what it sends, newer than the bookmark (the last record number
    /// sent) or, without one, since a time (the first run after a start).</summary>
    public static string Query(string log, long? afterRecordId, DateTime? sinceUtc)
    {
        var conditions = new List<string>();
        if (log == "Security")
        {
            conditions.Add($"band(Keywords,{AuditFailure})");
        }
        else
        {
            var what = new List<string> { "Level=1", "Level=2", "Level=3" };
            foreach (var info in Allowlist.Where(a => a.Log == log))
                what.Add($"(Provider[@Name='{info.Provider}'] and ({string.Join(" or ", info.Ids.Select(id => $"EventID={id}"))}))");
            conditions.Add($"({string.Join(" or ", what)})");
        }
        if (afterRecordId is { } after)
            conditions.Add($"EventRecordID>{after}");
        if (sinceUtc is { } since)
            conditions.Add($"TimeCreated[@SystemTime>='{since.ToUniversalTime():yyyy-MM-ddTHH:mm:ss.fffZ}']");
        return $"*[System[{string.Join(" and ", conditions)}]]";
    }

    /// <summary>(level, level name) as the server stores them - the numbers the agent always sent
    /// (Error 1, Warning 2, Information 3, SuccessAudit 4, FailureAudit 5), with Critical as 1 too.</summary>
    public static (int Level, string LevelName) Level(byte? level, long? keywords)
    {
        var k = keywords ?? 0;
        if ((k & AuditFailure) != 0) return (5, "FailureAudit");
        if ((k & AuditSuccess) != 0) return (4, "SuccessAudit");
        return level switch
        {
            1 => (1, "Critical"),
            2 => (1, "Error"),
            3 => (2, "Warning"),
            5 => (3, "Verbose"),
            _ => (3, "Information"),
        };
    }

    /// <summary>The bookmark after reading: the highest record number read, or the old one when nothing
    /// came; null when the log was cleared (its newest record is below the bookmark - read from the start
    /// of the window again).</summary>
    public static long? NextBookmark(long? bookmark, IEnumerable<long> readRecordIds, long? newestInLog)
    {
        var max = readRecordIds.DefaultIfEmpty(-1).Max();
        if (max >= 0) return Math.Max(max, bookmark ?? 0);
        if (bookmark is { } b && newestInLog is { } newest && newest < b) return null;
        return bookmark;
    }
}
