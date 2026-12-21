using System.Diagnostics;
using OctofleetAgent.Service;

// Wake-ups from the server's long-poll to the agent's polls (AgentWake): a poll runs at once when the
// server says there is work, else after its interval; idle polls wait longer while the long-poll works.

var minute = TimeSpan.FromMinutes(1);

// a wake-up while the poll waits ends the wait at once
AgentWake.Reset();
var sw = Stopwatch.StartNew();
var waiting = AgentWake.WaitAsync("jobs", minute, CancellationToken.None);
await Task.Delay(50);
AgentWake.Wake(new[] { "jobs" });
var woken = await waiting;
Assert(woken && sw.Elapsed < TimeSpan.FromSeconds(5), $"woken while waiting ({sw.ElapsedMilliseconds} ms)");

// a wake-up while the poll is busy is kept for its next wait
AgentWake.Wake(new[] { "live" });
Assert(await AgentWake.WaitAsync("live", minute, CancellationToken.None), "a wake-up before the wait is kept");
Assert(!await AgentWake.WaitAsync("live", TimeSpan.FromMilliseconds(100), CancellationToken.None), "... and used once");

// another kind does not wake it; the interval still ends the wait
sw.Restart();
waiting = AgentWake.WaitAsync("screen", TimeSpan.FromMilliseconds(300), CancellationToken.None);
AgentWake.Wake(new[] { "shell" });
Assert(!await waiting && sw.Elapsed >= TimeSpan.FromMilliseconds(250), "only its own kind wakes a poll; else its interval");
Assert(await AgentWake.WaitAsync("shell", minute, CancellationToken.None), "the other kind's wake-up waits for its own poll");

// stopping the service ends a wait
var cts = new CancellationTokenSource();
waiting = AgentWake.WaitAsync("jobs", minute, cts.Token);
cts.Cancel();
var cancelled = false;
try { await waiting; } catch (OperationCanceledException) { cancelled = true; }
Assert(cancelled, "a stopped service ends the wait");

// idle intervals
AgentWake.Reset();
Assert(AgentWake.Idle(TimeSpan.FromSeconds(30)) == TimeSpan.FromSeconds(30), "without the long-poll: the poll's own interval");
AgentWake.Active = true;
Assert(AgentWake.Idle(TimeSpan.FromSeconds(30)) == AgentWake.IdleInterval, "with the long-poll: idle polls wait 5 minutes");
Assert(AgentWake.Idle(TimeSpan.FromHours(6)) == TimeSpan.FromHours(6), "never shorter than the poll's own interval");

// the server's answer
Assert(AgentWake.ParseAnswer("{\"wake\": [\"jobs\", \"live\"]}")!.SequenceEqual(new[] { "jobs", "live" }), "an answer with work");
Assert(AgentWake.ParseAnswer("{\"wake\": []}")!.Length == 0, "an empty answer (the hold time is over)");
Assert(AgentWake.ParseAnswer("<html>Not Found</html>") == null && AgentWake.ParseAnswer("{\"detail\": \"Not Found\"}") == null,
    "an older server or a proxy page: no answer");
Assert(AgentWake.Kinds.Contains("live") && AgentWake.Kinds.Contains("deployments"), "the agent asks for live and deployments too");
Assert(AgentWake.Kinds.Contains("ad-discovery"), "the agent asks for ad-discovery too (an AD preview starts at once)");

Console.WriteLine(failures == 0 ? "All agent wake tests passed" : $"{failures} agent wake test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
