using System.Collections.Concurrent;
using System.Globalization;
using System.Text.Json;
using OctofleetAgent.Service.Cluster.Events;
using OctofleetAgent.Service.Cluster.Run;
using OctofleetAgent.Service.Cluster.Steps;

namespace OctofleetAgent.ClusterSteps.Tests;

/// <summary>The node's own events for a cluster run (cluster_events) with a fake event log, and what a drain waits for</summary>
public static class ClusterEventTests
{
    private static readonly DateTimeOffset Now = new(2026, 12, 25, 11, 5, 0, TimeSpan.Zero);

    private sealed class FakeLog : IClusterEventSource
    {
        public Dictionary<string, List<ClusterEvent>> Logs = new();
        public HashSet<string> Broken = new();
        public Action? OnRead;
        public List<string> Asked = new();

        public IEnumerable<ClusterEvent> Read(ClusterEventQuery query, DateTimeOffset since, DateTimeOffset? until,
            Func<int, string, string?, bool> counts, int max, CancellationToken ct)
        {
            Asked.Add(query.Log);
            OnRead?.Invoke();
            ct.ThrowIfCancellationRequested();
            if (Broken.Contains(query.Log))
                throw new UnauthorizedAccessException("Attempted to perform an unauthorized operation.");
            if (!Logs.TryGetValue(query.Log, out var events))
                throw new ClusterEventLogAbsent(query.Log);
            return events.Where(e => e.Time >= since && (until == null || e.Time <= until))
                .Where(e => counts(e.Id, e.Provider, e.About)).OrderByDescending(e => e.Time).Take(max);
        }

        // a German node: 7031 carries the localized display name
        public IReadOnlyCollection<string> ClusterServiceNames() => new[] { "ClusSvc", "Clusterdienst" };
    }

    private static ClusterEvent Event(int id, string provider, string log, int secondsAgo, string text, string? first = null, int level = 2) =>
        new(1000 + id - secondsAgo, Now.AddSeconds(-secondsAgo), id, level, provider, log, text, first);

    private static string Payload(string set, DateTimeOffset? since = null) =>
        JsonSerializer.Serialize(new { runId = "r1", node = "S2N3", set, since = (since ?? Now.AddMinutes(-10)).ToString("o", CultureInfo.InvariantCulture) });

    public static void Run(Action<bool, string> assert, string repo)
    {
        ClusterEventReport Read(FakeLog log, string payload) => new ClusterEventReader(log, () => Now).Run(payload, "S2N3", "0.0.0", CancellationToken.None);

        const string scm = ClusterEventReader.ServiceManager, clu = ClusterEventReader.Clustering;
        var system = new FakeLog
        {
            Logs =
            {
                ["System"] = new()
                {
                    Event(1177, clu, "System", 300, "Der Clusterdienst wird heruntergefahren, da das Quorum verloren wurde.", level: 1),
                    Event(1135, clu, "System", 300, "Der Clusterknoten \"S2N1\" wurde aus der aktiven\r\nFailoverclustermitgliedschaft entfernt.", "S2N1", 1),
                    Event(7031, scm, "System", 298, "Der Dienst \"Clusterdienst\" wurde unerwartet beendet.", "Clusterdienst"),
                    Event(7031, scm, "System", 200, "Der Dienst \"Druckwarteschlange\" wurde unerwartet beendet.", "Druckwarteschlange"),
                    Event(1135, clu, "System", 3000, "too old", "S2N2", 1),
                },
            },
        };
        var quorum = Read(system, Payload(ClusterEventRequest.Cluster));
        assert(quorum.Error == null && quorum.Events.Select(e => e.Id).Order().SequenceEqual(new[] { 1135, 1177, 7031 }) && system.Asked.SequenceEqual(new[] { "System" }),
            $"cluster events: 1135, 1177 and 7031 of the cluster service since then, from the System log only ({string.Join(", ", quorum.Events.Select(e => e.Id))})");
        assert(quorum.Events.Single(e => e.Id == 1135) is { About: "S2N1" } gone && gone.Text == "Der Clusterknoten \"S2N1\" wurde aus der aktiven Failoverclustermitgliedschaft entfernt."
            && quorum.Events.Single(e => e.Id == 7031).About == null,
            "cluster events: 1135 names its node, the text is the node's own on one line; 7031 is told apart by the service's localized name");

        const string vmms = "Microsoft-Windows-Hyper-V-VMMS-Admin", ha = "Microsoft-Windows-Hyper-V-High-Availability-Admin", worker = "Microsoft-Windows-Hyper-V-Worker-Admin";
        var moves = new FakeLog
        {
            Logs =
            {
                [vmms] = Enumerable.Range(0, 200).Select(i => Event(21024, "Microsoft-Windows-Hyper-V-VMMS", vmms, i, new string('x', 5000))).ToList(),
                [ha] = new() { Event(21111, "Microsoft-Windows-Hyper-V-High-Availability", ha, 1, "VM1 stays on its node.") },
            },
            Broken = { worker },
        };
        var why = Read(moves, Payload(ClusterEventRequest.Moves));
        assert(why.Events.Count == ClusterEventReader.MaxEvents && why.Truncated && why.Events.All(e => e.Text.Length <= ClusterEventReader.MaxText + 4)
            && why.Events.Any(e => e.Id == 21111) && why.Events.SequenceEqual(why.Events.OrderBy(e => e.Time)),
            $"move reasons: at most {ClusterEventReader.MaxEvents} events, the newest, in their order, each text cut ({why.Events.Count})");
        var size = JsonSerializer.Serialize(why, ClusterEventReader.Json).Length;
        assert(size < 200_000, $"move reasons: the largest answer stays small ({size} characters)");
        assert(why.Logs.Single(l => l.Log == worker).Error!.StartsWith("UnauthorizedAccessException", StringComparison.Ordinal) && why.Error == null,
            "move reasons: a log that was not read says why, the others are still there");
        assert(Read(new FakeLog(), Payload(ClusterEventRequest.Moves)) is { Error: null } none && none.Logs.All(l => l.Absent) && none.Events.Count == 0,
            "move reasons: a node without Hyper-V has no such logs: nothing to read, no error");
        assert(Read(new FakeLog(), Payload(ClusterEventRequest.Cluster)).Logs.Single() is { Absent: false, Error: "System does not exist" },
            "empty: no System log is \"not read\", never \"no event\"");

        var slow = new FakeLog { Logs = system.Logs };
        using var stopped = new CancellationTokenSource();
        slow.OnRead = stopped.Cancel;
        assert(new ClusterEventReader(slow, () => Now).Run(Payload(ClusterEventRequest.Cluster), "S2N3", null, stopped.Token).Logs.Single().Error is not null,
            "cluster events: past the time limit the log says it was not read");
        foreach (var bad in new[] { "", "[]", "{}", """{"runId":"r1","set":"Security","since":"2026-12-25T11:00:00Z"}""", """{"runId":"r1","set":"moves"}""" })
        {
            var log = new FakeLog();
            assert(Read(log, bad).Error != null && log.Asked.Count == 0, $"cluster events: refused, nothing read: {(bad.Length == 0 ? "(empty)" : bad)}");
        }
        assert(ClusterEventRequest.Parse(Payload(ClusterEventRequest.Moves, Now.AddDays(-30)), Now, out _)!.Since == Now - ClusterEventRequest.MaxAge,
            "cluster events: never further back than two days");
        var xpath = ClusterEventReader.XPath(ClusterEventReader.Queries(ClusterEventRequest.Cluster)[0], Now, Now.AddMinutes(1));
        assert(xpath.EndsWith("TimeCreated[@SystemTime>='2026-12-25T11:05:00.000Z' and @SystemTime<='2026-12-25T11:06:00.000Z']]]", StringComparison.Ordinal)
            && xpath.Contains("EventID=1177", StringComparison.Ordinal) && !xpath.Contains("1561", StringComparison.Ordinal),
            $"cluster events: the query has its time range in UTC, whatever the culture ({CultureInfo.CurrentCulture.Name})");
        var source = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/Cluster/Events/WindowsEventSource.cs"));
        assert(!source.Contains("EventLogSession", StringComparison.Ordinal) && !source.Contains("ClearLog", StringComparison.Ordinal)
            && !source.Contains(".Stop(", StringComparison.Ordinal) && !source.Contains(".Start(", StringComparison.Ordinal),
            "cluster events: only this computer's own logs, nothing is written, no service touched");
        var poller = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs"));
        assert(poller.IndexOf("ClusterEventReader.CommandType", StringComparison.Ordinal) is > 0 and var at && at < poller.IndexOf("E3-08: Execute Pre-Script", StringComparison.Ordinal),
            "cluster events: its own path in the poller, before any script");

        Drain(assert);
    }

    private static void Drain(Action<bool, string> assert)
    {
        DrainState State(params string[] roles) => new(roles.Select(r => new DrainRole(r, 111)).ToList(),
            new[] { new DrainResource("Health", "Health Service", "SDDC Group", 130) });
        var tick = TimeSpan.FromMilliseconds(5);
        var sent = new ConcurrentQueue<DrainState>();
        var reads = 0;
        using (new DrainWatch(() => State(Interlocked.Increment(ref reads) < 4 ? new[] { "VM1", "VM2" } : new[] { "VM2" }), s => { sent.Enqueue(s); return true; }, tick))
            SpinWait.SpinUntil(() => sent.Count >= 2 && reads > 8, 5000);
        var after = reads;
        Thread.Sleep(50);
        assert(sent.Count == 2 && sent.First().Roles.Count == 2 && sent.Last().Roles.Single().Name == "VM2" && sent.Last().Resources.Single().State == 130,
            $"drain: told only when something changed ({sent.Count} times in {after} looks)");
        assert(reads == after, "drain: no look after the drain ended");
        var tries = 0;
        using (new DrainWatch(() => State("VM1"), _ => { Interlocked.Increment(ref tries); return false; }, tick, tick))
            Thread.Sleep(100);
        assert(tries == 1, $"drain: an older server that does not know it is asked once ({tries})");
        var broken = 0;
        using (new DrainWatch(() => { Interlocked.Increment(ref broken); throw new InvalidOperationException("WMI"); }, _ => true, tick))
            SpinWait.SpinUntil(() => broken > 2, 5000);
        assert(broken > 2, "drain: a look that fails is tried again and never ends the drain");
        assert(DrainWatch.Interval >= TimeSpan.FromSeconds(10) && new DrainState(Enumerable.Range(0, 99).Select(i => new DrainRole($"VM{i}", 111)).ToList(),
            Array.Empty<DrainResource>()).Capped().Roles.Count == DrainState.MaxItems, "drain: a look every 10 s at most, 20 names at most");
    }
}
