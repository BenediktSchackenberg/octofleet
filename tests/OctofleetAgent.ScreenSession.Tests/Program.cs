using System.Diagnostics;
using System.Net.WebSockets;
using System.Text;
using OctofleetAgent.Service.Screen;

// The agent's reading of a screen session's WebSocket (ScreenSessionLink): it must read for the whole
// session (only a running receive answers the server's pings) and end on the server's stop or close.

static FakeSocket Socket(params (string Text, bool End)[] parts)
{
    var s = new FakeSocket();
    foreach (var (text, end) in parts) s.Add(Encoding.UTF8.GetBytes(text), WebSocketMessageType.Text, end);
    return s;
}

var none = CancellationToken.None;

// the server's stop ends the session; the config before it is read and ignored
var ws = Socket(("{\"type\":\"config\",\"quality\":\"medium\"}", true), ("{\"type\":\"stop\"}", true));
Assert(await ScreenSessionLink.ReceiveUntilEndAsync(ws, none) == "stop", "stop after config");

// {"type":"closed"} too
Assert(await ScreenSessionLink.ReceiveUntilEndAsync(Socket(("{\"type\":\"closed\",\"reason\":\"x\"}", true)), none) == "stop", "closed message");

// a stop split over two frames is put together
Assert(await ScreenSessionLink.ReceiveUntilEndAsync(Socket(("{\"ty", false), ("pe\":\"stop\"}", true)), none) == "stop", "split message");

// the server closing the socket ends it
ws = new FakeSocket();
ws.Add(Array.Empty<byte>(), WebSocketMessageType.Close, true);
Assert(await ScreenSessionLink.ReceiveUntilEndAsync(ws, none) == "closed", "close frame");

// malformed JSON, other types, binary and oversized messages are skipped - reading goes on
ws = Socket(("not json", true), ("[1,2]", true), ("{\"type\":5}", true), ("{\"type\":\"ping\"}", true));
ws.Add(new byte[] { 1, 2, 3 }, WebSocketMessageType.Binary, true);
var big = new string('x', 40 * 1024);
ws.Add(Encoding.UTF8.GetBytes("{\"type\":\"stop\",\"pad\":\"" + big), WebSocketMessageType.Text, false);
ws.Add(Encoding.UTF8.GetBytes(big + "\"}"), WebSocketMessageType.Text, true);  // > 64 KB in all: skipped
ws.Add(Encoding.UTF8.GetBytes("{\"type\":\"stop\"}"), WebSocketMessageType.Text, true);
Assert(await ScreenSessionLink.ReceiveUntilEndAsync(ws, none) == "stop" && ws.Remaining == 0, "skips what it cannot use, then the stop");

// a broken connection ends it with the reason, never an exception
ws = Socket(("{\"type\":\"config\"}", true));
ws.FailWith = new WebSocketException("The remote party closed the WebSocket connection without completing the close handshake.");
var reason = await ScreenSessionLink.ReceiveUntilEndAsync(ws, none);
Assert(reason.StartsWith("error: The remote party"), $"broken connection ({reason})");

// ending the session ends the reading
var cts = new CancellationTokenSource();
ws = new FakeSocket();  // nothing more arrives: the receive waits
var reading = ScreenSessionLink.ReceiveUntilEndAsync(ws, cts.Token);
await Task.Delay(50);
Assert(!reading.IsCompleted, "keeps reading while nothing arrives");
cts.Cancel();
Assert(await reading == "cancelled", "cancelled");

// IsStop
Assert(ScreenSessionLink.IsStop("{\"type\":\"stop\"}") && !ScreenSessionLink.IsStop("{\"type\":\"frame\"}") && !ScreenSessionLink.IsStop("") && !ScreenSessionLink.IsStop("\"stop\""), "IsStop");

// a stop step that never finishes is given up after its time, a failing one does not throw
var sw = Stopwatch.StartNew();
Assert(!await ScreenSessionLink.WithinAsync(new TaskCompletionSource().Task, TimeSpan.FromMilliseconds(200)) && sw.Elapsed < TimeSpan.FromSeconds(2), "hanging step given up");
Assert(await ScreenSessionLink.WithinAsync(Task.FromException(new IOException("pipe broken")), TimeSpan.FromSeconds(1)), "failed step counts as done, no exception");
Assert(await ScreenSessionLink.WithinAsync(Task.CompletedTask, TimeSpan.FromSeconds(1)), "finished step");

Console.WriteLine($"ScreenSession tests: {passed} passed");
return 0;

partial class Program
{
    static int passed;
    static void Assert(bool ok, string what)
    {
        if (!ok) { Console.Error.WriteLine("FAILED: " + what); Environment.Exit(1); }
        passed++;
        Console.WriteLine("ok - " + what);
    }
}

/// <summary>A WebSocket that hands out queued frames, then waits (or fails) like a quiet connection.</summary>
sealed class FakeSocket : WebSocket
{
    private readonly Queue<(byte[] Data, WebSocketMessageType Type, bool End)> _frames = new();
    private int _offset;
    public Exception? FailWith;
    public int Remaining => _frames.Count;
    public void Add(byte[] data, WebSocketMessageType type, bool end) => _frames.Enqueue((data, type, end));

    public override async Task<WebSocketReceiveResult> ReceiveAsync(ArraySegment<byte> buffer, CancellationToken cancellationToken)
    {
        if (_frames.Count == 0)
        {
            if (FailWith != null) throw FailWith;
            await Task.Delay(Timeout.Infinite, cancellationToken);
        }
        var (data, type, end) = _frames.Peek();
        if (type == WebSocketMessageType.Close) { _frames.Dequeue(); return new WebSocketReceiveResult(0, type, true, WebSocketCloseStatus.NormalClosure, "bye"); }
        var n = Math.Min(buffer.Count, data.Length - _offset);
        Array.Copy(data, _offset, buffer.Array!, buffer.Offset, n);
        _offset += n;
        var last = _offset >= data.Length;
        if (last) { _frames.Dequeue(); _offset = 0; }
        return new WebSocketReceiveResult(n, type, last && end);
    }

    public override WebSocketCloseStatus? CloseStatus => null;
    public override string? CloseStatusDescription => null;
    public override WebSocketState State => WebSocketState.Open;
    public override string? SubProtocol => null;
    public override void Abort() { }
    public override Task CloseAsync(WebSocketCloseStatus closeStatus, string? statusDescription, CancellationToken cancellationToken) => Task.CompletedTask;
    public override Task CloseOutputAsync(WebSocketCloseStatus closeStatus, string? statusDescription, CancellationToken cancellationToken) => Task.CompletedTask;
    public override void Dispose() { }
    public override Task SendAsync(ArraySegment<byte> buffer, WebSocketMessageType messageType, bool endOfMessage, CancellationToken cancellationToken) => Task.CompletedTask;
}
