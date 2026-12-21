using System.Net;
using System.Net.Sockets;
using System.Text.RegularExpressions;
using OctofleetAgent.Service;

// The agent's background loops and the server not answering. On 2026-12-21 a hung server stopped every Windows agent:
// a loop let the HTTP client's timeout (TaskCanceledException, an OperationCanceledException) out of ExecuteAsync,
// and .NET's default StopHost ended the service cleanly - exit code 0, so its recovery actions never restarted it.

// ---------------------------------------------------------------------------------------- the watch (AgentFaultGuard)
using var listener = new TcpListener(IPAddress.Loopback, 0); // accepts, never answers
listener.Start();
var port = ((IPEndPoint)listener.LocalEndpoint).Port;
using var slow = new HttpClient { Timeout = TimeSpan.FromMilliseconds(200) };

using (var stopping = new CancellationTokenSource())
{
    var faults = new List<(string Name, Exception Error)>();
    var timedOut = Task.Run(async () => { await slow.GetAsync($"http://127.0.0.1:{port}/"); });
    var failed = Task.Run(() => throw new InvalidOperationException("broken"));
    var finished = Task.CompletedTask; // a loop with nothing to do any more (e.g. registration done)
    await AgentLoopWatch.WatchAsync(new[] { ("Timeout", timedOut), ("Error", failed), ("Done", finished) }, stopping.Token,
        (name, ex) => faults.Add((name, ex))).WaitAsync(TimeSpan.FromSeconds(20));
    Assert(faults.Count == 2 && faults.Any(f => f.Name == "Timeout" && f.Error is TaskCanceledException)
           && faults.Any(f => f.Name == "Error" && f.Error is InvalidOperationException),
        "a loop ended by the server's timeout or by an error is a fault (the agent restarts); a loop that just ends is not");
}

using (var stopping = new CancellationTokenSource())
{
    var faults = 0;
    var loop = Task.Delay(Timeout.Infinite, stopping.Token);
    var broken = new TaskCompletionSource();
    var watch = AgentLoopWatch.WatchAsync(new[] { ("Stopped", loop), ("ThrowsWhileStopping", broken.Task) }, stopping.Token,
        (_, _) => faults++);
    stopping.Cancel();
    broken.SetException(new InvalidOperationException("during shutdown"));
    await watch.WaitAsync(TimeSpan.FromSeconds(20));
    Assert(faults == 0, "while the agent stops, a loop's end (cancelled or not) is no fault");
}

// ---------------------------------------------------------------------------------------- the loops' own catch rules
var source = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "../../../../../src/OctofleetAgent.Service"));
var files = Directory.GetFiles(source, "*.cs", SearchOption.AllDirectories)
    .Where(f => !f.Contains($"{Path.DirectorySeparatorChar}obj{Path.DirectorySeparatorChar}")
                && !f.Contains($"{Path.DirectorySeparatorChar}bin{Path.DirectorySeparatorChar}")).ToList();
Assert(files.Count > 50, $"agent sources found ({files.Count} in {source})");

// `when (ex is not OperationCanceledException)` alone lets the HTTP client's timeout through: filter on the token
var letThrough = files.SelectMany(f => File.ReadLines(f).Select((line, i) => (f, i, line)))
    .Where(x => Regex.IsMatch(x.line, @"when\s*\(\s*\w+\s+is\s+not\s+OperationCanceledException\s*\)"))
    .Select(x => $"{Path.GetRelativePath(source, x.f)}:{x.i + 1}").ToList();
Assert(letThrough.Count == 0, "no catch filter `ex is not OperationCanceledException` without the stopping token" +
    (letThrough.Count > 0 ? ": " + string.Join(", ", letThrough) : ""));

// a poll loop must not end on any OperationCanceledException: only on its own stop
var loopEnders = new List<string>();
foreach (var f in files)
{
    var text = File.ReadAllText(f);
    if (!text.Contains("while (!stoppingToken.IsCancellationRequested)")) continue;
    foreach (Match m in Regex.Matches(text, @"catch \(OperationCanceledException\)\s*\{\s*break;\s*\}"))
    {
        var tryStart = text.LastIndexOf("try", m.Index, StringComparison.Ordinal);
        var tryBlock = tryStart < 0 ? "" : text[tryStart..m.Index];
        // a request made with the agent's stopping token can also end by its own timeout; waiting on the token alone
        // (Task.Delay) and work on a token of its own (a connection's, a local time limit) cannot
        var awaits = Regex.Matches(tryBlock, @"await\s+[^;]+;").Select(a => a.Value)
            .Where(a => a.Contains("stoppingToken") && !Regex.IsMatch(a, @"^await\s+Task\.Delay\([^;]*stoppingToken\);$")).ToList();
        if (awaits.Count > 0)
            loopEnders.Add($"{Path.GetRelativePath(source, f)}:{text[..m.Index].Count(c => c == '\n') + 1}");
    }
}
Assert(loopEnders.Count == 0, "no poll loop that ends on a timeout (`catch (OperationCanceledException) { break; }` around a request)" +
    (loopEnders.Count > 0 ? ": " + string.Join(", ", loopEnders) : ""));

Console.WriteLine(failures == 0 ? "All agent fault guard tests passed" : $"{failures} agent fault guard test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
