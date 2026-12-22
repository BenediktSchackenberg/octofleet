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
Assert(security.StartsWith($"*[System[(band(Keywords,{EventLogQueries.AuditFailure}) or ") && security.EndsWith(" and EventRecordID>99]]"), $"Security: failure audits first (got {security})");
Assert(security.Contains("(Provider[@Name='Microsoft-Windows-Eventlog'] and (EventID=1102))"), "Security: log cleared (1102) only from the Eventlog provider");
Assert(security.Contains("(Provider[@Name='Microsoft-Windows-Security-Auditing'] and (EventID=4719 or EventID=4720 or "), "Security: the audited changes in one clause of the auditing provider");
Assert(security.Split("Provider[@Name='Microsoft-Windows-Security-Auditing']").Length == 2, "Security: one clause per provider (Windows refuses queries with too many expressions)");
foreach (var id in new[] { 4719, 4720, 4722, 4723, 4724, 4725, 4726, 4728, 4729, 4732, 4733, 4740, 4756, 4757, 4697, 4698 })
    Assert(security.Contains($"EventID={id})") || security.Contains($"EventID={id} "), $"Security: {id} is sent");
foreach (var id in new[] { 4624, 4625, 4634, 4672, 4688, 4689 })
    Assert(!security.Contains($"EventID={id}"), $"Security: {id} is not on the list (the sensors send logons and process starts; far too many)");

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
Assert(EventLogQueries.Level(0, EventLogQueries.AuditSuccess | 0x4000000000000000) == (4, "SuccessAudit"), "a Security log change (success audit, also 1102) is stored as SuccessAudit");

// Process events: the Security log's event ID, and processes the agent started
{
    const int agent = 4000;
    var byAgent = new HashSet<int> { 4100 };
    bool Known(int pid) => byAgent.Contains(pid);
    Assert(OctofleetAgent.Service.Security.ProcessOrigin.StartedByAgent(agent, agent, Known), "started by the agent itself");
    Assert(OctofleetAgent.Service.Security.ProcessOrigin.StartedByAgent(4100, agent, Known), "started by a process the agent started (its PowerShell)");
    Assert(!OctofleetAgent.Service.Security.ProcessOrigin.StartedByAgent(812, agent, Known), "started by anything else: not the agent");
    Assert(!OctofleetAgent.Service.Security.ProcessOrigin.StartedByAgent(0, 0, _ => true), "no parent: not the agent");
    var audited = OctofleetAgent.Service.Security.ProcessOrigin.Metadata(4688, true);
    Assert(Equals(audited["event_id"], 4688) && Equals(audited["log"], "Security") && Equals(audited["started_by"], "Octofleet agent"), "a start from 4688 by the agent: event ID, log, started by");
    Assert(OctofleetAgent.Service.Security.ProcessOrigin.Metadata(null, false).Count == 0, "a start from the process trace by someone else: no metadata");
}

// The buffer between the subscriptions and the push loop
var buffer = new OctofleetAgent.Service.EventBuffer<int>(5);
for (var i = 1; i <= 7; i++) buffer.Add(i);
Assert(buffer.Count == 5 && buffer.TakeDropped() == 2 && buffer.TakeDropped() == 0, "full: the oldest are dropped and counted once");
var first = buffer.Take(3);
Assert(first.SequenceEqual(new[] { 3, 4, 5 }) && buffer.Count == 2, "taken oldest first, at most the batch size");
buffer.ReturnToFront(first);
Assert(buffer.Take(10).SequenceEqual(new[] { 3, 4, 5, 6, 7 }), "a failed push goes back in front, in order");
for (var i = 1; i <= 4; i++) buffer.Add(i);
buffer.ReturnToFront(new[] { 10, 11, 12 });
Assert(buffer.Take(10).SequenceEqual(new[] { 12, 1, 2, 3, 4 }) && buffer.TakeDropped() == 2, "returned entries that no longer fit: the oldest are dropped");
var waiter = new OctofleetAgent.Service.EventBuffer<int>(10);
var sw = System.Diagnostics.Stopwatch.StartNew();
var waiting = waiter.WaitAsync(TimeSpan.FromSeconds(30), CancellationToken.None);
waiter.Add(0);
Assert(waiting.Result && sw.Elapsed < TimeSpan.FromSeconds(5), "an added entry ends the wait");
// A burst already added when the wait looks is one wake-up: the wait takes it all. (Adds that race a running
// wake-up may leave one more wake-up behind - EventLogPusher then waits Quiet and finds nothing to send; the test
// used to add during the wait and failed under load for exactly that, 3 in 40 runs.)
for (var i = 1; i <= 100; i++) waiter.Add(i);
Assert(waiter.WaitAsync(TimeSpan.FromSeconds(5), CancellationToken.None).Result, "a burst wakes the wait");
Assert(!waiter.WaitAsync(TimeSpan.FromMilliseconds(50), CancellationToken.None).Result, "a burst is one wake-up");
Assert(!new OctofleetAgent.Service.EventBuffer<int>(10).WaitAsync(TimeSpan.FromMilliseconds(50), CancellationToken.None).Result, "nothing added: the timeout ends the wait");
Parallel.For(0, 8, _ => { for (var i = 0; i < 1000; i++) waiter.Add(i); });
Assert(waiter.Count == 10 && waiter.TakeDropped() == 8000 + 101 - 10, "adds from several threads at once stay bounded and counted");

// The service change monitor: two snapshots -> the events
{
    var S = (string state, string mode = "Auto", string path = @"C:\x.exe") => new OctofleetAgent.Service.Security.ServiceState("X", path, mode, state);
    var before = new Dictionary<string, OctofleetAgent.Service.Security.ServiceState>(StringComparer.OrdinalIgnoreCase)
        { ["a"] = S("Running"), ["b"] = S("Stopped"), ["c"] = S("Running"), ["d"] = S("Stopped"), ["gone"] = S("Running") };
    var now = new Dictionary<string, OctofleetAgent.Service.Security.ServiceState>(StringComparer.OrdinalIgnoreCase)
        { ["a"] = S("Stopped"), ["b"] = S("Running"), ["c"] = S("Running", "Disabled"), ["d"] = S("Start Pending"), ["new"] = S("Stopped", "Manual") };
    var changes = OctofleetAgent.Service.Security.ServiceDiff.Compare(before, now);
    string Type(string n) => changes.SingleOrDefault(c => c.Name == n)?.EventType ?? "-";
    Assert(Type("a") == "service.stop" && Type("b") == "service.start", "state changes: stop and start");
    Assert(Type("c") == "service.config_change", "start type changed: config_change");
    Assert(Type("d") == "-", "a pending state is not reported yet");
    Assert(Type("new") == "service.install" && Type("gone") == "service.remove", "installed and removed services");
    Assert(changes.Count == 5, "nothing else");
    var next = OctofleetAgent.Service.Security.ServiceDiff.Next(before, now);
    Assert(next["d"].State == "Stopped" && next["a"].State == "Stopped", "the snapshot keeps the last final state while pending");
    var later = new Dictionary<string, OctofleetAgent.Service.Security.ServiceState>(next, StringComparer.OrdinalIgnoreCase) { ["d"] = S("Running") };
    Assert(OctofleetAgent.Service.Security.ServiceDiff.Compare(next, later).Single().EventType == "service.start", "... and reports the start once it is reached");
    Assert(OctofleetAgent.Service.Security.ServiceDiff.Compare(now, now).Count == 0, "no change, no event");
    Assert(OctofleetAgent.Service.Security.ServiceDiff.StateName("StartPending") == "Start Pending" && OctofleetAgent.Service.Security.ServiceDiff.StartModeName("Automatic") == "Auto",
        "names in the form Win32_Service used");
}

Console.WriteLine(failures == 0 ? "All event log query tests passed" : $"{failures} event log query test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
