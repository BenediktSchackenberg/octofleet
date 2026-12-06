using System.Net;
using System.Net.Sockets;
using Microsoft.Extensions.Logging;
using OctofleetAgent.Service;

// Connection problems with the Octofleet server: which exceptions count, and how they are logged

// Which exceptions are connection problems
Assert(AgentHttp.IsTransient(new HttpRequestException("refused", new SocketException(10061))), "server not reachable");
Assert(AgentHttp.IsTransient(new HttpRequestException("bad gateway", null, HttpStatusCode.BadGateway)), "5xx answer");
Assert(!AgentHttp.IsTransient(new HttpRequestException("unauthorized", null, HttpStatusCode.Unauthorized)), "4xx answer is not");
Assert(AgentHttp.IsTransient(new HttpRequestException("busy", null, HttpStatusCode.TooManyRequests)), "429 (server busy) is");
Assert(AgentHttp.IsRetryable(HttpStatusCode.ServiceUnavailable) && AgentHttp.IsRetryable(HttpStatusCode.RequestTimeout)
    && !AgentHttp.IsRetryable(HttpStatusCode.BadRequest) && !AgentHttp.IsRetryable(HttpStatusCode.Unauthorized), "retryable answers");
Assert(AgentHttp.IsTransient(new TaskCanceledException("HttpClient.Timeout")), "timeout");
Assert(AgentHttp.IsTransient(new IOException("aborted", new SocketException(10053))), "connection dropped");
Assert(!AgentHttp.IsTransient(new InvalidOperationException("bug")), "an error in the agent is not");
using (var stopping = new CancellationTokenSource())
{
    stopping.Cancel();
    Assert(!AgentHttp.IsTransient(new TaskCanceledException(), stopping.Token), "the agent stopping is not");
}
var socket = new SocketException(10053);
var reason = AgentHttp.Reason(new HttpRequestException("An error occurred while sending the request.",
    new IOException("Unable to read data.", socket)));
Assert(reason == $"An error occurred while sending the request. {socket.Message}".ReplaceLineEndings(" ").Trim(), "reason: outer and innermost message");
var refusedSocket = new SocketException(10061);
var refusedHttp = new HttpRequestException($"{refusedSocket.Message} (server:8080)", refusedSocket);
Assert(AgentHttp.Reason(refusedHttp) == refusedHttp.Message, "reason: the inner message is not repeated");
Assert(!AgentHttp.Reason(new IOException("line one\r\nline two")).Contains('\n'), "reason: on one line");

// Logging: the first failure at once, then at most once per interval, the recovery once
var log = new ListLogger();
var now = new DateTime(2026, 11, 15, 18, 0, 0);
var problems = new ConnectionProblems(log, "Screen session check", TimeSpan.FromMinutes(5), () => now);
var refused = new HttpRequestException("No connection could be made because the target machine actively refused it.");
Assert(problems.Report(refused), "reported");
Assert(log.Lines.Count == 1 && log.Lines[0].StartsWith("Warning: Screen session check failed: No connection") && log.Lines[0].Contains("(attempt 1, failing since 18:00:00)"),
    "first failure: one warning line");
for (var i = 0; i < 59; i++) { now = now.AddSeconds(5); problems.Report(refused); }
Assert(log.Lines.Count == 1, "further failures within 5 minutes: nothing");
now = now.AddSeconds(5);
problems.Report(refused);
Assert(log.Lines.Count == 2 && log.Lines[1].Contains("(attempt 61, failing since 18:00:00)"), "after 5 minutes: one line with the count");
Assert(problems.Failures == 61, "failures counted");
problems.Success();
Assert(log.Lines.Count == 3 && log.Lines[2] == "Information: Screen session check works again (failed attempts: 61, failing since 18:00:00)", "recovery logged once");
problems.Success();
Assert(log.Lines.Count == 3 && problems.Failures == 0, "success without failures: nothing");
Assert(!problems.Report(new InvalidOperationException("bug")) && log.Lines.Count == 3, "other exceptions are left to the caller");

// Wait before the next attempt
var poll = TimeSpan.FromMilliseconds(500);
Assert(problems.Delay(poll, TimeSpan.FromSeconds(30)) == poll, "normal interval while it works");
problems.Report(refused);
Assert(problems.Delay(poll, TimeSpan.FromSeconds(30)) == TimeSpan.FromSeconds(1), "doubles after a failure");
for (var i = 0; i < 20; i++) problems.Report(refused);
Assert(problems.Delay(poll, TimeSpan.FromSeconds(30)) == TimeSpan.FromSeconds(30), "up to the maximum");

// Security event uploads: a refused batch is retried 3 times, then split, and single refused events dropped
{
    var clock = new DateTime(2026, 12, 1, 18, 0, 0, DateTimeKind.Utc);
    var upLog = new ListLogger();
    int transport = 0, successes = 0;
    var uploader = new EventBatchUploader(upLog, "Uploading test events", 8, _ => transport++, () => successes++, () => clock);
    var queue = new Queue<object>(Enumerable.Range(1, 8).Select(i => (object)new Dictionary<string, object?> { ["n"] = i }));
    List<object> Take(int max) { var b = new List<object>(); while (b.Count < max && queue.Count > 0) b.Add(queue.Dequeue()); return b; }
    var sent = new List<int[]>();
    // The server refuses (500) every batch that contains event 5
    Task<HttpStatusCode> Server(string json)
    {
        var ids = System.Text.Json.JsonDocument.Parse(json).RootElement.GetProperty("events").EnumerateArray()
            .Select(e => e.GetProperty("n").GetInt32()).ToArray();
        sent.Add(ids);
        return Task.FromResult(ids.Contains(5) ? HttpStatusCode.InternalServerError : HttpStatusCode.OK);
    }
    async Task FlushFor(TimeSpan span) { var end = clock + span; while (clock < end) { await uploader.FlushAsync(Take, Server); clock = clock.AddSeconds(5); } }

    await uploader.FlushAsync(Take, Server);
    Assert(sent.Count == 1 && sent[0].Length == 8 && uploader.HasPending, "a refused batch is kept");
    await uploader.FlushAsync(Take, Server);
    Assert(sent.Count == 1, "not sent again before the pause is over");
    clock = clock.AddSeconds(5); await uploader.FlushAsync(Take, Server);
    clock = clock.AddSeconds(10); await uploader.FlushAsync(Take, Server);
    Assert(sent.Count == 3, "nothing in between");
    clock = clock.AddSeconds(20); await uploader.FlushAsync(Take, Server);
    Assert(sent.Take(4).All(b => b.Length == 8), "the same batch 3 more times, after 5, 10 and 20 s");
    // after the 4th refusal: halves [1-4] ok, [5-8] refused -> [5,6] refused -> [5] dropped, [6] ok, [7,8] ok
    var parts = sent.Skip(4).Select(b => string.Join(",", b)).ToArray();
    Assert(string.Join(" | ", parts) == "1,2,3,4 | 5,6,7,8 | 5,6 | 5 | 6 | 7,8", $"split in halves until the refused event is alone ({string.Join(" | ", parts)})");
    Assert(uploader.Dropped == 1 && !uploader.HasPending, "only the refused event is dropped and counted");
    Assert(upLog.Lines.Count(l => l.StartsWith("Warning") && l.Contains("refused 1 event(s) even when sent alone (HTTP 500)")) == 1, "the drop is logged once");
    Assert(successes == 3 && transport == 0, "the other events arrive, in their order");

    // A second refused event within the hour: counted, not logged again
    queue = new Queue<object>(new object[] { new Dictionary<string, object?> { ["n"] = 5 } });
    await FlushFor(TimeSpan.FromMinutes(2));
    Assert(uploader.Dropped == 2 && upLog.Lines.Count(l => l.StartsWith("Warning")) == 1, "further drops within the hour: counted, not logged");

    // Transport errors and 429/503: kept without limit, with a growing pause
    var transportUploader = new EventBatchUploader(upLog, "Uploading test events", 8, _ => transport++, () => successes++, () => clock);
    queue = new Queue<object>(new object[] { new Dictionary<string, object?> { ["n"] = 1 } });
    int attempts = 0;
    Task<HttpStatusCode> Down(string json) { attempts++; return attempts % 2 == 0 ? Task.FromResult(HttpStatusCode.ServiceUnavailable) : throw new HttpRequestException("refused", new SocketException(10061)); }
    for (var i = 0; i < 2000; i++) { await transportUploader.FlushAsync(Take, Down); clock = clock.AddSeconds(5); }
    Assert(transportUploader.HasPending && transportUploader.Dropped == 0, "never dropped while the server is unreachable or busy");
    Assert(attempts > 20 && attempts < 60, $"the pause grows up to 5 minutes ({attempts} attempts in 2000 flushes)");
    Assert(transportUploader.NotBefore - clock <= TimeSpan.FromMinutes(5), "at most 5 minutes");
    await Task.Delay(0);
    clock = transportUploader.NotBefore;
    await transportUploader.FlushAsync(Take, json => Task.FromResult(HttpStatusCode.OK));
    Assert(!transportUploader.HasPending && transportUploader.Dropped == 0, "sent once the server answers");

    // A 400 for a batch of one: retried 3 times, then dropped
    var badUploader = new EventBatchUploader(upLog, "Uploading test events", 8, now: () => clock);
    queue = new Queue<object>(new object[] { new Dictionary<string, object?> { ["n"] = 1 } });
    int badAttempts = 0;
    for (var i = 0; i < 40; i++) { await badUploader.FlushAsync(Take, json => { badAttempts++; return Task.FromResult(HttpStatusCode.BadRequest); }); clock = clock.AddSeconds(5); }
    Assert(badAttempts == 4 && badUploader.Dropped == 1 && !badUploader.HasPending, "a refused single event: 1 + 3 attempts, then dropped");

    // NUL characters are not sent (anywhere in the event, also nested)
    var json = EventBatchUploader.Serialize(new object[] { new Dictionary<string, object?>
    {
        ["event_type"] = "process.start",
        ["process"] = new { name = "bad\0name.exe", command_line = "a\0b" },
        ["metadata"] = new Dictionary<string, object?> { ["text"] = "x\0" },
    } });
    Assert(!json.Contains("\\u0000") && json.Contains("badname.exe") && json.Contains("\"ab\"") && json.Contains("\"x\""), "NUL characters are stripped before serialising");
}

// Update search upload (PatchScanner): the agent stopping is no error and not retried; a timeout is
// a warning and is tried again
{
    var noWait = new List<TimeSpan>();
    Task NoDelay(TimeSpan t, CancellationToken c) { noWait.Add(t); c.ThrowIfCancellationRequested(); return Task.CompletedTask; }
    var retries = new[] { TimeSpan.FromMinutes(1), TimeSpan.FromMinutes(5), TimeSpan.FromMinutes(15) };

    // The service stops while the POST is under way: a real HttpClient whose request waits for the server
    using (var stopping = new CancellationTokenSource())
    {
        var stopLog = new ListLogger();
        var sends = 0;
        using var client = new HttpClient(new StubHandler(async (_, c) => { await Task.Delay(Timeout.Infinite, c); return new HttpResponseMessage(HttpStatusCode.OK); }))
            { Timeout = TimeSpan.FromMinutes(5) };
        var upload = ScanResultUpload.SendAsync(c => { sends++; return client.SendAsync(new HttpRequestMessage(HttpMethod.Post, "http://server/api/v1/patches/scan-results"), c); },
            stopLog, stopping.Token, retries, NoDelay);
        var started = DateTime.UtcNow;
        stopping.CancelAfter(50);
        var result = await upload;
        Assert(result == ScanUploadResult.Interrupted, "stop during the upload: interrupted");
        Assert(DateTime.UtcNow - started < TimeSpan.FromSeconds(5), "the stop is not delayed");
        Assert(sends == 1 && noWait.Count == 0, "not retried");
        Assert(stopLog.Lines.Count == 1 && stopLog.Lines[0] == "Information: Scan upload interrupted by shutdown; the next scan reports again (2 minutes after the agent starts)",
            "one information line, no error: " + string.Join(" | ", stopLog.Lines));
    }

    // A real timeout (HttpClient.Timeout, the agent keeps running): a warning, then tried again and sent
    {
        var timeoutLog = new ListLogger();
        var calls = 0;
        using var client = new HttpClient(new StubHandler(async (_, c) =>
        {
            if (++calls == 1) await Task.Delay(Timeout.Infinite, c);
            return new HttpResponseMessage(HttpStatusCode.OK);
        })) { Timeout = TimeSpan.FromMilliseconds(100) };
        noWait.Clear();
        var result = await ScanResultUpload.SendAsync(c => client.SendAsync(new HttpRequestMessage(HttpMethod.Post, "http://server/x"), c),
            timeoutLog, CancellationToken.None, retries, NoDelay);
        Assert(result == ScanUploadResult.Sent && calls == 2, "timeout: tried again and sent");
        Assert(noWait.SequenceEqual(new[] { TimeSpan.FromMinutes(1) }), "after 1 minute");
        Assert(timeoutLog.Lines.Count == 1 && timeoutLog.Lines[0].StartsWith("Warning: Reporting the update search failed:")
            && timeoutLog.Lines[0].Contains("trying again in 1 min (attempt 1 of 4)"), "one warning, no error: " + string.Join(" | ", timeoutLog.Lines));
    }

    // The server stays away: 1 + 3 attempts (1, 5, 15 min apart), then given up with a warning
    {
        var downLog = new ListLogger();
        var calls = 0;
        noWait.Clear();
        var result = await ScanResultUpload.SendAsync(c => { calls++; throw new HttpRequestException("refused", new System.Net.Sockets.SocketException(10061)); },
            downLog, CancellationToken.None, retries, NoDelay);
        Assert(result == ScanUploadResult.Failed && calls == 4 && noWait.SequenceEqual(retries), "unreachable: 4 attempts, then failed");
        Assert(downLog.Lines.Count == 4 && downLog.Lines.All(l => l.StartsWith("Warning: ")) && downLog.Lines[3].Contains("gave up after 4 attempts"),
            "warnings only");
    }

    // 503 is tried again, 400 is not
    {
        var codes = new Queue<HttpStatusCode>(new[] { HttpStatusCode.ServiceUnavailable, HttpStatusCode.BadRequest });
        var codeLog = new ListLogger();
        noWait.Clear();
        var result = await ScanResultUpload.SendAsync(c => Task.FromResult(new HttpResponseMessage(codes.Dequeue()) { Content = new StringContent("no") }),
            codeLog, CancellationToken.None, retries, NoDelay);
        Assert(result == ScanUploadResult.Rejected && codes.Count == 0 && noWait.Count == 1, "503 retried, 400 refused without a retry");
        Assert(codeLog.Lines.Last() == "Warning: Failed to report patches: BadRequest - no", "the refusal with the server's answer");
    }

    // The agent stops while it waits for the next attempt: interrupted at once
    using (var stopping = new CancellationTokenSource())
    {
        var waitLog = new ListLogger();
        var result = await ScanResultUpload.SendAsync(c => throw new TaskCanceledException("HttpClient.Timeout"),
            waitLog, stopping.Token, retries, (t, c) => { stopping.Cancel(); return Task.Delay(t, c); });
        Assert(result == ScanUploadResult.Interrupted && waitLog.Lines.Last().StartsWith("Information: Scan upload interrupted by shutdown"),
            "stop during the wait: interrupted, no error");
    }

    // No retries (on-demand scan job): one attempt, then failed
    {
        var onceLog = new ListLogger();
        var calls = 0;
        var result = await ScanResultUpload.SendAsync(c => { calls++; throw new TaskCanceledException("HttpClient.Timeout"); },
            onceLog, CancellationToken.None, Array.Empty<TimeSpan>(), NoDelay);
        Assert(result == ScanUploadResult.Failed && calls == 1, "without retry delays: one attempt");
    }
}

Console.WriteLine("Connection handling tests passed");

static void Assert(bool condition, string message)
{
    if (!condition) throw new Exception($"FAILED: {message}");
    Console.WriteLine($"ok - {message}");
}

sealed class ListLogger : ILogger
{
    public List<string> Lines { get; } = new();
    public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;
    public bool IsEnabled(LogLevel logLevel) => true;
    public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter)
        => Lines.Add($"{logLevel}: {formatter(state, exception)}");
}

sealed class StubHandler : HttpMessageHandler
{
    private readonly Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> _answer;
    public StubHandler(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> answer) => _answer = answer;
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        => _answer(request, cancellationToken);
}
