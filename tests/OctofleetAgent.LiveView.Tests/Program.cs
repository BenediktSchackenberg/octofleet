using OctofleetAgent.Service;

// The live view's Agent tab: the newest lines of Agent.log (AgentLogTail), in both log formats,
// newest first, with the time in UTC, the level from the line's type and the component.

var cmtrace = string.Join("\r\n", new[]
{
    "<![LOG[Octofleet Windows Agent 0.8.27 starting]LOG]!><time=\"15:26:04.561-060\" date=\"11-28-2026\" component=\"Agent\" context=\"\" type=\"1\" thread=\"1\" file=\"NodeWorker\">",
    "<![LOG[Windows Update search failed: 0x80240438\r\n   at WUApiLib.IUpdateSearcher.Search(String criteria)]LOG]!><time=\"15:27:10.002-060\" date=\"11-28-2026\" component=\"Updates\" context=\"\" type=\"3\" thread=\"7\" file=\"PatchScanner\">",
    "<![LOG[Inventory push slow: 12 s]LOG]!><time=\"15:28:00.000-060\" date=\"11-28-2026\" component=\"Inventory\" context=\"\" type=\"2\" thread=\"5\" file=\"InventoryScheduler\">",
    "",
});
var lines = AgentLogTail.Parse(cmtrace, 50);
Assert(lines.Count == 3, $"CMTrace: 3 entries (got {lines.Count})");
Assert(lines[0].Component == "Inventory" && lines[0].Level == "Warning", "CMTrace: newest first, type 2 is a warning");
Assert(lines[1].Level == "Error" && lines[1].Message.Contains("0x80240438") && lines[1].Message.Contains("IUpdateSearcher"),
    "CMTrace: type 3 is an error; a message over several lines (exception) stays whole");
Assert(lines[2].Time == new DateTimeOffset(2026, 11, 28, 14, 26, 4, 561, TimeSpan.Zero),
    "CMTrace: local 15:26:04.561 with bias -060 (UTC+1) is 14:26:04.561 UTC");
Assert(AgentLogTail.Parse(cmtrace, 2).Count == 2, "at most the asked number of entries");

var text = string.Join("\n", new[]
{
    "2026-11-28 15:26:04.561 +01:00 [INF] [Agent] Octofleet Windows Agent starting",
    "2026-11-28 15:27:10.002 +01:00 [ERR] [Updates] Windows Update search failed",
    "   at WUApiLib.IUpdateSearcher.Search(String criteria)",
    "2026-11-28 15:28:00.000 +01:00 [WRN] [Inventory] Inventory push slow",
});
var plain = AgentLogTail.Parse(text, 50);
Assert(plain.Count == 3 && plain[0].Level == "Warning" && plain[1].Level == "Error" && plain[2].Component == "Agent",
    "Text format: levels and components, newest first");
Assert(plain[2].Time.UtcDateTime == new DateTime(2026, 11, 28, 14, 26, 4, 561, DateTimeKind.Utc), "Text format: time in UTC");

Assert(AgentLogTail.Parse("not a log line\nanother", 50).Count == 0, "lines in neither format are skipped");
var longMessage = new string('x', 900);
Assert(AgentLogTail.Parse($"<![LOG[{longMessage}]LOG]!><time=\"10:00:00.000+000\" date=\"11-28-2026\" component=\"Agent\" context=\"\" type=\"1\" thread=\"1\" file=\"\">", 1)[0].Message.Length == 503,
    "a message is cut at 500 characters");

var file = Path.GetTempFileName();
try
{
    // a big file: only its end is read, the cut first line is skipped
    File.WriteAllText(file, string.Concat(Enumerable.Repeat(cmtrace, 2000)));
    var tail = AgentLogTail.Read(file, 50);
    Assert(tail.Count == 50 && tail[0].Component == "Inventory", $"Read: the newest 50 of a {new FileInfo(file).Length / 1024} KB file");
    Assert(AgentLogTail.Read(Path.Combine(Path.GetTempPath(), "no-such-agent.log"), 50).Count == 0, "Read: no file, no entries");
}
finally { File.Delete(file); }

// CPU and memory between reports: average and maximum of the samples, the CPU busy share
var window = new OctofleetAgent.Service.MetricWindow();
Assert(window.TakeAndReset() is null, "no samples: nothing to report (the report reads once)");
foreach (var v in new[] { 10.0, 12.0, 95.0, 11.0, double.NaN, double.PositiveInfinity }) window.Add(v);
var taken = window.TakeAndReset();
Assert(taken is { } w && Math.Abs(w.Avg - 32.0) < 1e-9 && w.Max == 95.0 && w.Count == 4,
    "average and maximum of the samples; a spike between two reports stays in the maximum; NaN/infinity ignored");
Assert(window.TakeAndReset() is null, "taken: the window starts empty again");
Parallel.For(0, 8, _ => { for (var i = 0; i < 1000; i++) window.Add(i % 100); });
Assert(window.TakeAndReset() is { Count: 8000, Max: 99.0 }, "samples from several threads all count");
Assert(OctofleetAgent.Service.SystemSampler.Busy(idleDelta: 750, kernelDelta: 900, userDelta: 100) == 25.0,
    "busy = (kernel + user - idle) / (kernel + user); kernel time includes idle time");
Assert(OctofleetAgent.Service.SystemSampler.Busy(0, 0, 0) is null && OctofleetAgent.Service.SystemSampler.Busy(-1, 10, 10) is null,
    "no time passed, or a counter that went back: no value");
Assert(OctofleetAgent.Service.SystemSampler.Busy(0, 50, 50) == 100.0 && OctofleetAgent.Service.SystemSampler.Busy(100, 100, 0) == 0.0,
    "fully busy and fully idle");

Console.WriteLine(failures == 0 ? "All live view tests passed" : $"{failures} live view test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
