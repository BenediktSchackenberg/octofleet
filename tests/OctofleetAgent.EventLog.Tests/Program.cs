using OctofleetAgent.Service;

// Which event log entries the Windows agent sends (EventLogQueries): the XPath queries per log, the level
// names the server stores, and the bookmark that keeps entries from being sent twice or lost.

var system = EventLogQueries.Query("System", null, new DateTime(2026, 11, 29, 10, 0, 0, DateTimeKind.Utc));
Assert(system.StartsWith("*[System[(Level=1 or Level=2 or Level=3 or ") && system.EndsWith("]]"), $"System: errors, warnings and critical first (got {system})");
Assert(system.Contains("(Provider[@Name='User32'] and (EventID=1074 or EventID=1076))"), "System: 1074/1076 only from User32 (who restarted and why)");
Assert(system.Contains("(Provider[@Name='EventLog'] and (EventID=6005 or EventID=6006 or EventID=6009))"), "System: 6005/6006/6009 only from the EventLog provider");
Assert(system.Contains("Provider[@Name='Service Control Manager'] and (EventID=7045)"), "System: a new service (7045, Service Control Manager)");
Assert(system.Contains("TimeCreated[@SystemTime>='2026-11-29T10:00:00.000Z']") && !system.Contains("EventRecordID"), "first run: since a time, no bookmark yet");

var withBookmark = EventLogQueries.Query("System", 41_234, null);
Assert(withBookmark.Contains(" and EventRecordID>41234") && !withBookmark.Contains("TimeCreated"), "later runs: only what is newer than the bookmark");

var application = EventLogQueries.Query("Application", 7, null);
Assert(application == "*[System[(Level=1 or Level=2 or Level=3) and EventRecordID>7]]", $"Application: errors, warnings, critical; no Information events (got {application})");

var security = EventLogQueries.Query("Security", 99, null);
Assert(security == $"*[System[band(Keywords,{EventLogQueries.AuditFailure}) and EventRecordID>99]]", $"Security: failure audits only (got {security})");

// levels as the server stores them (unchanged numbers; Critical is new)
Assert(EventLogQueries.Level(1, 0) == (1, "Critical") && EventLogQueries.Level(2, 0) == (1, "Error"), "critical and error");
Assert(EventLogQueries.Level(3, 0) == (2, "Warning") && EventLogQueries.Level(4, 0) == (3, "Information") && EventLogQueries.Level(0, 0) == (3, "Information"), "warning; information (also level 0, LogAlways - 6005/6006 use it)");
Assert(EventLogQueries.Level(0, EventLogQueries.AuditFailure | 0x80000000000000) == (5, "FailureAudit"), "a failure audit by its keyword, whatever the level");
Assert(EventLogQueries.Level(null, null) == (3, "Information"), "no level: information");

// the bookmark
Assert(EventLogQueries.NextBookmark(null, new long[] { 5, 9, 7 }, 9) == 9, "first run: the highest record read");
Assert(EventLogQueries.NextBookmark(9, Array.Empty<long>(), 12) == 9, "nothing new that matches: the bookmark stays");
Assert(EventLogQueries.NextBookmark(9, Array.Empty<long>(), 3) == null, "the log was cleared (newest record below the bookmark): start again");
Assert(EventLogQueries.NextBookmark(9, Array.Empty<long>(), null) == 9, "newest unknown: the bookmark stays");
Assert(EventLogQueries.Allowlist.All(a => a.Ids.Length > 0 && a.Why.Length > 0), "every allowlist entry says why");

Console.WriteLine(failures == 0 ? "All event log query tests passed" : $"{failures} event log query test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
