using System.IO.Compression;
using System.Text.Json;
using System.Text.RegularExpressions;
using OctofleetAgent.Service.Cluster;
using OctofleetAgent.Service.Cluster.Logs;
using OctofleetAgent.Service.Cluster.Steps;

namespace OctofleetAgent.ClusterSteps.Tests;

/// <summary>C8-18: the cluster logs collection - its commands only read (a scan, like "pretend cannot change anything"),
/// the time limit and the size cap with a fake PowerShell runner and clock, the manifest, the background start, the
/// wiring in JobPoller. Invented names only.</summary>
public static class ClusterLogTests
{
    private static readonly string[] ReadVerbs = { "Get", "Select", "ConvertTo", "ForEach" };

    /// <summary>What in a command could change something: every cmdlet that is not a read, Out-* other than Out-Null,
    /// Get-ClusterLog writing anywhere but the folder, a .NET call other than the date parse</summary>
    public static List<string> Changing(string command, string folder)
    {
        var found = new List<string>();
        foreach (Match m in Regex.Matches(command, @"\b([A-Z][A-Za-z]+)-([A-Z][A-Za-z]+)\b"))
        {
            var cmdlet = m.Value;
            if (cmdlet == "Out-Null" || cmdlet.StartsWith("Microsoft-Windows", StringComparison.Ordinal) || cmdlet is "Windows-FailoverClustering"
                or "Windows-Health" or "Windows-StorageSpaces" or "StorageSpaces-Driver" or "VMMS-Admin" or "High-Availability" or "Worker-Admin")
                continue;
            if (!ReadVerbs.Contains(m.Groups[1].Value))
                found.Add(cmdlet);
        }
        foreach (Match m in Regex.Matches(command, @"Get-ClusterLog\b[^|]*"))
            if (!m.Value.Contains("-Destination " + ClusterLogCommands.Quote(folder) + " ", StringComparison.Ordinal))
                found.Add("Get-ClusterLog outside the folder");
        foreach (Match m in Regex.Matches(command, @"\[[A-Za-z0-9.]+\]::[A-Za-z]+"))
            if (m.Value is not ("[datetime]::Parse" or "[cultureinfo]::InvariantCulture"))
                found.Add(m.Value);
        foreach (var bad in new[] { "Invoke", "iex", " -Force", "Remove", "Set-", "& ", "Start-", "Stop-", "Restart" })
            if (command.Contains(bad, StringComparison.OrdinalIgnoreCase))
                found.Add(bad.Trim());
        return found;
    }

    private sealed class FakeRunner : ILogCommandRunner
    {
        public required string Folder { get; init; }
        public required Action<TimeSpan> Advance { get; init; }
        public Func<string, byte[]> Output { get; set; } = _ => "[]"u8.ToArray();
        public TimeSpan Takes { get; set; } = TimeSpan.FromSeconds(2);
        public int ExitCode { get; set; }
        public List<(string Command, TimeSpan Timeout)> Calls { get; } = new();

        public LogCommandResult Run(string command, string? outputFile, long maxBytes, TimeSpan timeout, CancellationToken ct)
        {
            Calls.Add((command, timeout));
            if (Takes > timeout)
            {
                Advance(timeout);
                return new LogCommandResult(-1, 0, false, null, TimedOut: true);
            }
            Advance(Takes);
            var bytes = Output(command);
            var path = outputFile ?? Path.Combine(Folder, Regex.Match(command, @"-Node '([^']+)'").Groups[1].Value + "_cluster.log");
            var keep = (int)Math.Min(bytes.Length, maxBytes);
            File.WriteAllBytes(path, bytes[..keep]);
            return new LogCommandResult(ExitCode, keep, keep < bytes.Length, ExitCode == 0 ? null : "Get-ClusterLog : access denied");
        }
    }

    private static string Payload(int limit = 600, long cap = 20L * 1024 * 1024, string? stepAt = "2026-12-19T21:09:00Z",
        params string[] nodes) =>
        JsonSerializer.Serialize(new
        {
            runId = "run-18", clusterId = "c-1", affected = "S2N3", coreOwner = "S2N1",
            nodes = nodes.Length == 0 ? new[] { "S2N3", "S2N1" } : nodes,
            stepStartedAt = stepAt, runStartedAt = "2026-12-19T21:00:00Z", timeLimitSeconds = limit, maxZipBytes = cap,
        });

    public static void Run(Action<bool, string> assert, string repo)
    {
        var root = Path.Combine(Path.GetTempPath(), "octofleet-cluster-logs-tests-" + Guid.NewGuid().ToString("N"));
        try
        {
            Tests(assert, repo, root);
        }
        finally
        {
            if (Directory.Exists(root))
                Directory.Delete(root, true);
        }
    }

    private static void Tests(Action<bool, string> assert, string repo, string root)
    {
        var now = new DateTimeOffset(2026, 12, 19, 21, 21, 0, TimeSpan.Zero);
        var folder = Path.Combine(root, "c1");
        var request = ClusterLogRequest.Parse(Payload(), out _)!;

        // === the commands only read ===
        var plan = ClusterLogCommands.Plan(request, folder, "S2N2", now);
        var hits = plan.SelectMany(p => Changing(p.Command, folder).Select(h => $"{p.Name}: {h}")).ToList();
        assert(hits.Count == 0, $"cluster logs: every command only reads ({(hits.Count == 0 ? "none found" : string.Join(", ", hits))})");
        assert(Changing(PowerShellLogRunner.Utf8Output, folder).SequenceEqual(new[] { "[Console]::OutputEncoding", "[System.Text.UTF8Encoding]::new" })
            && PowerShellLogRunner.Utf8Output == "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); ",
            "cluster logs: the runner's own prefix only sets its output to UTF-8");
        // the scan finds what changes (a planted command each)
        foreach (var planted in new[] { "Suspend-ClusterNode -Name 'S2N1'", "Get-VirtualDisk | Repair-VirtualDisk", "Remove-Item 'C:\\x'",
                     "Get-ClusterLog -Node 'S2N1' -Destination 'C:\\Windows' -TimeSpan 5 | Out-Null", "Get-Date | Out-File 'x'",
                     "[System.IO.File]::Delete('x')", "Get-Process | Stop-Process", "iex 'x'" })
            assert(Changing(planted, folder).Count > 0, $"cluster logs scan: a planted changing command is found ({planted})");
        assert(plan.Count(p => p.WritesItself) == 2 && plan.Where(p => p.WritesItself).All(p => p.Command.StartsWith("Get-ClusterLog -Node ", StringComparison.Ordinal)
            && p.Command.Contains($"-Destination '{folder}' -TimeSpan 17 -UseLocalTime", StringComparison.Ordinal)),
            "cluster logs: Get-ClusterLog for the affected node and the core group owner, into the own folder, the step's minutes + 5 (12 + 5)");
        assert(plan.Count(p => p.Name.StartsWith("events:", StringComparison.Ordinal)) == 13
            && plan.Where(p => p.Name.StartsWith("events:", StringComparison.Ordinal)).All(p => p.Command.Contains("'2026-12-19T20:55:00.0000000Z'", StringComparison.Ordinal))
            && plan.Count(p => p.Command.Contains("-ComputerName 'S2N3'", StringComparison.Ordinal)) == 6
            && plan.Single(p => p.Command.Contains("LogName = 'System'", StringComparison.Ordinal)).Command.Contains("ProviderName = 'Microsoft-Windows-FailoverClustering'", StringComparison.Ordinal)
            && plan.Count(p => p.Command.Contains("LogName = 'Microsoft-Windows-Hyper-V-", StringComparison.Ordinal)) == 6
            && ClusterLogCommands.EventLogs.All(l => plan.Count(p => p.Command.Contains($"LogName = '{l}'", StringComparison.Ordinal)) == 2),
            "cluster logs: the six event logs (three of Hyper-V) since the run started (5 min before), of this node and of the affected node, and the cluster's events of the System log");
        assert(new[] { "storage_jobs", "virtual_disks", "physical_disks", "storage_scale_units", "cluster_state" }.All(n => plan.Any(p => p.Name == n))
            && plan.Single(p => p.Name == "physical_disks").Command.Contains("@{n='Node';e={$node}}", StringComparison.Ordinal)
            && plan.Single(p => p.Name == "physical_disks").Command.Contains("OperationalStatus", StringComparison.Ordinal),
            "cluster logs: storage jobs, virtual disks, physical disks with node and OperationalStatus, scale units, cluster nodes/groups/resources");
        var local = ClusterLogCommands.Plan(request, folder, "s2n3.contoso.example", now);
        assert(local.All(p => !p.Command.Contains("-ComputerName", StringComparison.Ordinal)), "cluster logs: on the affected node itself its events are read locally only");
        var odd = ClusterLogRequest.Parse(Payload(nodes: new[] { "S2N1", "N'X; Stop-Computer", "s2n1" }), out _)!;
        var oddPlan = ClusterLogCommands.Plan(odd, folder, "S2N2", now);
        assert(oddPlan.Count(p => p.WritesItself) == 1 && oddPlan.All(p => !p.Command.Contains("Stop-Computer", StringComparison.Ordinal)),
            "cluster logs: a name that is no cluster node name is never put into a command; the same node once");
        assert(ClusterLogCommands.ClusterLogMinutes(null, null, now) == 60 && ClusterLogCommands.ClusterLogMinutes(now.AddDays(-3), null, now) == 1440
            && ClusterLogCommands.ClusterLogMinutes(null, now.AddMinutes(-30), now) == 35 && ClusterLogCommands.ClusterLogMinutes(now.AddMinutes(1), null, now) == 5,
            "cluster logs: -TimeSpan from the step's start (else the run's, else 60), + 5, at most a day");
        var bounds = ClusterLogRequest.Parse(Payload(limit: 99999, cap: 999L * 1024 * 1024), out _)!;
        assert(bounds.TimeLimitSeconds == 1800 && bounds.MaxZipBytes == 20L * 1024 * 1024 && ClusterLogRequest.Parse("{}", out var e1) == null && e1 != null
            && ClusterLogRequest.Parse("not json", out var e2) == null && e2 != null,
            "cluster logs: the agent's own bounds (30 min, 20 MB) whatever the server sends; a payload without runId refused");

        // === a collection with a fake PowerShell and clock ===
        var clock = now;
        ClusterLogCollector Collector(FakeRunner r, List<string>? logs = null) =>
            new(r, () => clock, (level, line) => logs?.Add($"[{level}] {line}"));
        var runner = new FakeRunner { Folder = folder, Advance = t => clock += t, Output = c => System.Text.Encoding.UTF8.GetBytes("[] " + c.Length) };
        var logs = new List<string>();
        var result = Collector(runner, logs).Collect(Payload(), folder, "S2N2", "0.12.3.0", CancellationToken.None);
        var names = Entries(result.Zip!);
        assert(result.Zip != null && names.Contains("manifest.json") && names.Contains("S2N3_cluster.log") && names.Contains("S2N1_cluster.log")
            && names.Contains("cluster_state.json") && names.Count == result.Manifest.Parts.Count + 1 && !result.Manifest.Truncated && result.Manifest.Note == null,
            $"cluster logs: every part in the zip with the manifest ({string.Join(", ", names)})");
        var inZip = JsonDocument.Parse(Read(result.Zip!, "manifest.json")).RootElement;
        assert(inZip.GetProperty("runId").GetString() == "run-18" && inZip.GetProperty("collector").GetString() == "S2N2"
            && inZip.GetProperty("clusterLogMinutes").GetInt32() == 17 && inZip.GetProperty("parts").GetArrayLength() == result.Manifest.Parts.Count
            && inZip.GetProperty("parts")[0].GetProperty("command").GetString()!.StartsWith("Get-ClusterLog", StringComparison.Ordinal)
            && inZip.GetProperty("agentVersion").GetString() == "0.12.3.0",
            "cluster logs: manifest.json says the run, the collector, the minutes and per part its command");
        assert(logs.Count(l => l.Contains("Cluster logs run-18: ", StringComparison.Ordinal)) == result.Manifest.Parts.Count + 1,
            "cluster logs: one log line per part and one for the zip");

        // the time limit: each part 100 s - what does not fit is left out and said so; no part gets more than what is left
        clock = now;
        var slow = new FakeRunner { Folder = Path.Combine(root, "c2"), Advance = t => clock += t, Takes = TimeSpan.FromSeconds(100) };
        var timed = Collector(slow).Collect(Payload(), slow.Folder, "S2N2", null, CancellationToken.None);
        var skipped = timed.Manifest.Parts.Where(p => p.Skipped != null).ToList();
        assert(slow.Calls.Count == 6 && skipped.Count == timed.Manifest.Parts.Count - 6 && skipped.All(p => p.Skipped!.Contains("time limit (600 s)", StringComparison.Ordinal))
            && timed.Manifest.Truncated && timed.Manifest.Note!.Contains("the time limit (600 s) was reached", StringComparison.Ordinal)
            && clock - now <= TimeSpan.FromSeconds(600) && timed.Zip != null && timed.Manifest.Parts.Count(p => p.TimedOut) == 1,
            $"cluster logs: the time limit (each part 100 s: 5 done, the 6th stopped at what is left) [{slow.Calls.Count} calls, {skipped.Count} of {timed.Manifest.Parts.Count} skipped, note {timed.Manifest.Note}] - the rest left out and named in the manifest ({(clock - now).TotalSeconds} s)");
        clock = now;
        var hang = new FakeRunner { Folder = Path.Combine(root, "c3"), Advance = t => clock += t, Takes = TimeSpan.FromHours(1) };
        var hung = Collector(hang).Collect(Payload(), hang.Folder, "S2N2", null, CancellationToken.None);
        assert(hang.Calls.All(c => c.Timeout <= ClusterLogCommands.ClusterLogLimit) && hung.Manifest.Parts.First().TimedOut
            && hung.Manifest.Parts.First().Error!.StartsWith("did not finish within 300 s", StringComparison.Ordinal)
            && clock - now <= TimeSpan.FromSeconds(600 - 30) && hung.Zip != null,
            "cluster logs: a hanging command is stopped at its own limit, the whole within the time limit less the zip's reserve");

        // the size cap: incompressible parts - the biggest is cut (keeping its end) until the zip fits; said in the manifest
        clock = now;
        var random = new Random(18);
        byte[] Noise(int n) { var b = new byte[n]; random.NextBytes(b); return b; }
        var big = new Dictionary<string, byte[]>();
        var heavy = new FakeRunner
        {
            Folder = Path.Combine(root, "c4"), Advance = t => clock += t,
            Output = c => c.StartsWith("Get-ClusterLog -Node 'S2N3'", StringComparison.Ordinal) ? big["S2N3"] = Noise(1_500_000)
                : c.StartsWith("Get-ClusterLog", StringComparison.Ordinal) ? Noise(600_000) : "[]"u8.ToArray(),
        };
        var capped = Collector(heavy).Collect(Payload(cap: 1024 * 1024), heavy.Folder, "S2N2", null, CancellationToken.None);
        var cut = capped.Manifest.Parts.Single(p => p.Name == "cluster_log:S2N3");
        var kept = ReadBytes(capped.Zip!, "S2N3_cluster.log");
        assert(capped.Zip!.Length <= 1024 * 1024 && cut.Truncated && cut.OriginalBytes == 1_500_000 && cut.Bytes == kept.Length && kept.Length < 1_500_000
            && kept.AsSpan().SequenceEqual(big["S2N3"].AsSpan(1_500_000 - kept.Length)) && capped.Manifest.Truncated
            && capped.Manifest.Note!.Contains("cluster_log:S2N3: cut for the 1.0 MB cap, kept its last", StringComparison.Ordinal),
            $"cluster logs: the size cap - the biggest part cut first, its end kept, said in the manifest ({capped.Zip.Length} bytes; {capped.Manifest.Note})");
        var capManifest = JsonDocument.Parse(Read(capped.Zip, "manifest.json")).RootElement;
        assert(capManifest.GetProperty("truncated").GetBoolean() && capManifest.GetProperty("note").GetString() == capped.Manifest.Note,
            "cluster logs: the manifest inside the zip says what was cut");
        // the last resort: nothing fits - every part left out, the manifest stays
        var lastFolder = Path.Combine(root, "c5");
        Directory.CreateDirectory(lastFolder);
        File.WriteAllBytes(Path.Combine(lastFolder, "a.log"), Noise(200_000));
        var lastManifest = new ClusterLogManifest { RunId = "run-18", Parts = { new ManifestPart { Name = "a", File = "a.log", Bytes = 200_000 } } };
        var last = new ClusterLogCollector(heavy, () => clock, (_, _) => { }).Zip(lastFolder, lastManifest, 200, new List<string>());
        assert(Entries(last).SequenceEqual(new[] { "manifest.json" }) && lastManifest.Parts[0].Truncated && lastManifest.Parts[0].OriginalBytes == 200_000
            && lastManifest.Note!.Contains("every part left out", StringComparison.Ordinal),
            "cluster logs: when no cut fits, every part is left out and the manifest says so");
        // the output cap of a part
        clock = now;
        var huge = new FakeRunner { Folder = Path.Combine(root, "c6"), Advance = t => clock += t, Output = _ => new byte[16] };
        var hugeResult = new ClusterLogCollector(new CapRunner(huge), () => clock, (_, _) => { }).Collect(Payload(), huge.Folder, "S2N2", null, CancellationToken.None);
        assert(hugeResult.Manifest.Parts.Where(p => p.ExitCode != null).All(p => p.OutputCut) && hugeResult.Manifest.Note!.Contains("the output was cut at 200.0 MB", StringComparison.Ordinal),
            "cluster logs: a part's output longer than its cap is cut and said so");

        // PowerShell locked down / a failed read: the part says why, the rest goes on
        clock = now;
        var locked = new FakeRunner { Folder = Path.Combine(root, "c7"), Advance = t => clock += t, ExitCode = ClusterActions.LanguageModeExit };
        var lockedResult = Collector(locked).Collect(Payload(), locked.Folder, "S2N2", null, CancellationToken.None);
        assert(lockedResult.Manifest.Parts.Where(p => p.ExitCode != null).All(p => p.Error!.StartsWith("PowerShell is not in FullLanguage mode", StringComparison.Ordinal))
            && locked.Calls.Count == lockedResult.Manifest.Parts.Count && lockedResult.Zip != null,
            "cluster logs: Constrained Language Mode (exit 97) named per part; the zip still has the manifest");
        clock = now;
        var denied = new FakeRunner { Folder = Path.Combine(root, "c8"), Advance = t => clock += t, ExitCode = 1 };
        assert(Collector(denied).Collect(Payload(), denied.Folder, "S2N2", null, CancellationToken.None).Manifest.Parts.First().Error == "Get-ClusterLog : access denied",
            "cluster logs: a failed command keeps its error text");
        // a part whose own timeout cancels it (an OperationCanceledException, the agent not stopping): that part's error, the
        // rest goes on (lab 2026-12-21, same rule as the agent loops)
        clock = now;
        var cancelsItself = new FakeRunner { Folder = Path.Combine(root, "c10"), Advance = t => clock += t };
        var firstCall = true;
        var own = new ClusterLogCollector(new ThrowingRunner(cancelsItself, () => { if (!firstCall) return false; firstCall = false; return true; }), () => clock, (_, _) => { })
            .Collect(Payload(), cancelsItself.Folder, "S2N2", null, CancellationToken.None);
        assert(own.Manifest.Parts.First().Error!.StartsWith("OperationCanceledException", StringComparison.Ordinal)
            && own.Manifest.Parts.Skip(1).Where(p => p.ExitCode != null).All(p => p.Error == null) && cancelsItself.Calls.Count == own.Manifest.Parts.Count - 1
            && own.Zip != null, "cluster logs: a part cancelled by its own timeout is that part's error; the other parts are still collected");
        using (var stopping = new CancellationTokenSource())
        {
            stopping.Cancel();
            var threw = false;
            try { new ClusterLogCollector(new ThrowingRunner(cancelsItself, () => true), () => clock, (_, _) => { }).Collect(Payload(), Path.Combine(root, "c11"), "S2N2", null, stopping.Token); }
            catch (OperationCanceledException) { threw = true; }
            assert(threw, "cluster logs: the agent stopping still ends the collection");
        }
        var bad = Collector(runner).Collect("{\"x\":1}", Path.Combine(root, "c9"), "S2N2", null, CancellationToken.None);
        assert(bad.Zip == null && bad.Manifest.Error == "the payload has no runId", "cluster logs: an unreadable payload - no zip, the reason");

        // === in the background, one at a time ===
        var jobs = new ClusterLogJobs();
        var gate = new TaskCompletionSource();
        var watch = System.Diagnostics.Stopwatch.StartNew();
        var first = jobs.TryStart("job A", () => gate.Task, out _);
        var second = jobs.TryStart("job B", () => Task.CompletedTask, out var busy);
        assert(first && watch.ElapsedMilliseconds < 1000 && !second && busy == "job A" && jobs.Busy == "job A",
            "cluster logs: the start returns at once (the poller goes on); a second one while one runs is refused");
        gate.SetResult();
        jobs.Current.Wait(5000);
        assert(jobs.Busy == null && jobs.TryStart("job C", () => Task.CompletedTask, out _), "cluster logs: after it ended the next one starts");

        // === the wiring ===
        var poller = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs"));
        assert(poller.IndexOf("await StartClusterLogsAsync(baseUrl, job, ct);", StringComparison.Ordinal) is > 0 and var at
            && at < poller.IndexOf("job.PreScript", StringComparison.Ordinal) && poller.Contains("bundle = result.Bundle,", StringComparison.Ordinal)
            && poller.Contains("_logs.TryStart(", StringComparison.Ordinal),
            "JobPoller: cluster_logs has its own path (no pre/post script, no script runner), in the background, the zip with the result");
        assert(!ClusterBackgroundStep.Changing.Contains(ClusterLogCollector.CommandType),
            "cluster logs: not held while a cluster step waits in the background (read-only)");
        var report = JsonSerializer.Serialize(new ClusterReport(), new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
        assert(report.Contains("\"logsVersion\":2", StringComparison.Ordinal) && ClusterLogProtocol.Version == 2,
            "cluster logs: the agent reports logsVersion 2 with its cluster membership");
        var zipBytes = new byte[] { 1, 2, 3 };
        var bundle = ClusterLogBundle.Of(zipBytes);
        assert(bundle.Base64 == "AQID" && bundle.Sha256 == "039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81",
            "cluster logs: the bundle - base64 and its SHA-256 (lower-case hex)");
        var source = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/Cluster/Logs/ClusterLogCollector.cs"));
        var apis = new[] { "SystemRestart", "RestartCall", "ClusterStepExecutor", "InvokeMethod", "Registry", "SetValue(", "PowerShell.Create", ".Run(command" }
            .Where(a => source.Contains(a, StringComparison.Ordinal)).ToList();
        assert(apis.Count == 0, $"ClusterLogCollector.cs: no restart, step, WMI method or registry API ({(apis.Count == 0 ? "none found" : string.Join(", ", apis))})");
    }

    private sealed class ThrowingRunner(FakeRunner inner, Func<bool> throwNow) : ILogCommandRunner
    {
        public LogCommandResult Run(string command, string? outputFile, long maxBytes, TimeSpan timeout, CancellationToken ct)
        {
            if (throwNow())
                throw new OperationCanceledException("the part's own time limit");
            return inner.Run(command, outputFile, maxBytes, timeout, ct);
        }
    }

    private sealed class CapRunner(FakeRunner inner) : ILogCommandRunner
    {
        public LogCommandResult Run(string command, string? outputFile, long maxBytes, TimeSpan timeout, CancellationToken ct)
        {
            var r = inner.Run(command, outputFile, maxBytes, timeout, ct);
            return r with { Cut = maxBytes == ClusterLogCollector.PartMaxBytes };
        }
    }

    private static List<string> Entries(byte[] zip)
    {
        using var archive = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read);
        return archive.Entries.Select(e => e.FullName).ToList();
    }

    private static string Read(byte[] zip, string name) => System.Text.Encoding.UTF8.GetString(ReadBytes(zip, name));

    private static byte[] ReadBytes(byte[] zip, string name)
    {
        using var archive = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read);
        using var stream = archive.GetEntry(name)!.Open();
        using var copy = new MemoryStream();
        stream.CopyTo(copy);
        return copy.ToArray();
    }
}
