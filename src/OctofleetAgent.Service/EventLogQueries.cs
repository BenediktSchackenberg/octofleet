namespace OctofleetAgent.Service;

/// <summary>Which Windows event log entries the agent sends, as event log XPath queries - no Windows API
/// here, so the rules can be tested anywhere. Errors, warnings and critical events of System and
/// Application, failure audits of Security, a short list of Information events that matter for
/// operations (reboots and shutdowns, new services, installed updates) and of Security log changes
/// that matter for security (log cleared, audit policy changed, accounts and group members changed,
/// lockouts, services and scheduled tasks created), each by provider AND event ID, so an ID of another
/// provider does not slip in. Logons and process starts are not here: the security sensors send them
/// (with logon types and command lines), and they are far too many for the event log path.</summary>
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
        // Security log: written only when Windows audits that category (Advanced Audit Policy); success
        // audits, a few per day and server - on a domain controller they cover the domain's accounts
        new("Security", "Microsoft-Windows-Eventlog", new[] { 1102 }, "the Security log was cleared"),
        new("Security", Auditing, new[] { 4719 }, "the audit policy was changed"),
        new("Security", Auditing, new[] { 4720, 4722, 4725, 4726 }, "a user account was created, enabled, disabled or deleted"),
        new("Security", Auditing, new[] { 4723, 4724 }, "a password was changed or reset"),
        new("Security", Auditing, new[] { 4728, 4729, 4732, 4733, 4756, 4757 }, "a member was added to or removed from a security group (global, local, universal)"),
        new("Security", Auditing, new[] { 4740 }, "a user account was locked out"),
        new("Security", Auditing, new[] { 4697 }, "a service was installed"),
        new("Security", Auditing, new[] { 4698 }, "a scheduled task was created"),
    };

    private const string Auditing = "Microsoft-Windows-Security-Auditing";

    public static readonly string[] Logs = { "System", "Application", "Security" };

    /// <summary>Keywords bits of the Security log's audit results</summary>
    public const long AuditFailure = 0x10000000000000;
    public const long AuditSuccess = 0x20000000000000;

    /// <summary>The XPath query of one log: what it sends, newer than the bookmark (the last record number
    /// sent) or, without one, since a time (the first run after a start).</summary>
    public static string Query(string log, long? afterRecordId, DateTime? sinceUtc)
    {
        var conditions = new List<string>();
        var what = log == "Security"
            ? new List<string> { $"band(Keywords,{AuditFailure})" }
            : new List<string> { "Level=1", "Level=2", "Level=3" };
        // one clause per provider: Windows refuses queries with too many expressions
        foreach (var provider in Allowlist.Where(a => a.Log == log).GroupBy(a => a.Provider))
            what.Add($"(Provider[@Name='{provider.Key}'] and ({string.Join(" or ", provider.SelectMany(a => a.Ids).Select(id => $"EventID={id}"))}))");
        conditions.Add($"({string.Join(" or ", what)})");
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
