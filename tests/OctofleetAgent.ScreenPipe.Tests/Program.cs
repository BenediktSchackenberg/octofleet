using System.Text;
using OctofleetAgent.Service.Screen;

// Remote -> Screen: the service read the helper's frames with one read of up to 1 MB, which returns part of
// a frame or two frames together; the JSON did not parse and the frame was lost. PipeMessages reads until
// the pipe marks the end of the message. The stream below hands out its data in chunks of a given size and
// marks message ends like a Windows message-mode pipe does (IsMessageComplete after the last chunk).

var failures = 0;
var buffer = new byte[64 * 1024];

// a 300 KB frame comes in many reads and is put together
var frame = Json("frame", 300_000);
var pipe = new MessagePipe(new[] { frame }, chunk: 4096);
var got = await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, PipeMessages.MaxMessageBytes, default);
Assert(got != null && got.SequenceEqual(frame), $"a 300 KB frame read in {pipe.Reads} reads is whole");

// two frames written back to back are two messages, not one string with two JSON values
var a = Json("a", 70_000); var b = Json("b", 90_000);
pipe = new MessagePipe(new[] { a, b }, chunk: 100_000);
var first = await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, PipeMessages.MaxMessageBytes, default);
var second = await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, PipeMessages.MaxMessageBytes, default);
Assert(first!.SequenceEqual(a) && second!.SequenceEqual(b), "two frames back to back stay two messages");

// a frame larger than the old 1 MB read ("high" quality) is whole too
var big = Json("big", 1_500_000);
pipe = new MessagePipe(new[] { big }, chunk: 65536);
got = await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, PipeMessages.MaxMessageBytes, default);
Assert(got!.Length == big.Length, "a 1.5 MB frame is whole");

// a message over the limit is dropped (empty), the next one is read normally; memory stays bounded
pipe = new MessagePipe(new[] { Json("huge", 200_000), Json("next", 10) }, chunk: 8192);
got = await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, 100_000, default);
var next = await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, 100_000, default);
Assert(got != null && got.Length == 0, "a message over the limit is dropped");
Assert(next != null && Encoding.UTF8.GetString(next).Contains("\"next\""), "... and the next message comes normally");

// the helper goes away: null, also in the middle of a message
pipe = new MessagePipe(Array.Empty<byte[]>(), chunk: 10);
Assert(await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, 1000, default) == null, "a closed pipe gives null");
pipe = new MessagePipe(new[] { Json("cut", 5000) }, chunk: 1000, cutAfter: 2000);
Assert(await PipeMessages.ReadMessageAsync(pipe, () => pipe.IsMessageComplete, buffer, PipeMessages.MaxMessageBytes, default) == null, "a pipe closed in the middle of a frame gives null, not half a frame");

// stopping the session ends a waiting read
var cts = new CancellationTokenSource();
var never = new MessagePipe(Array.Empty<byte[]>(), chunk: 10, block: true);
var waiting = PipeMessages.ReadMessageAsync(never, () => never.IsMessageComplete, buffer, 1000, cts.Token);
cts.Cancel();
var cancelled = false;
try { await waiting; } catch (OperationCanceledException) { cancelled = true; }
Assert(cancelled, "a stopped session ends the read");

Console.WriteLine(failures == 0 ? "All screen pipe tests passed" : $"{failures} screen pipe test(s) failed");
return failures == 0 ? 0 : 1;

static byte[] Json(string name, int size) =>
    Encoding.UTF8.GetBytes($"{{\"type\":\"frame\",\"name\":\"{name}\",\"data\":\"{new string('A', size)}\",\"width\":1280,\"height\":1024}}");

void Assert(bool ok, string what)
{
    Console.WriteLine($"{(ok ? "ok  " : "FAIL")} {what}");
    if (!ok) failures++;
}

/// <summary>Hands out messages in chunks; IsMessageComplete is true after a message's last chunk.</summary>
sealed class MessagePipe : Stream
{
    private readonly Queue<byte[]> _messages;
    private readonly int _chunk;
    private readonly int _cutAfter;
    private readonly bool _block;
    private byte[]? _current;
    private int _pos;
    private int _total;
    public bool IsMessageComplete { get; private set; } = true;
    public int Reads { get; private set; }

    public MessagePipe(IEnumerable<byte[]> messages, int chunk, int cutAfter = int.MaxValue, bool block = false)
    {
        _messages = new Queue<byte[]>(messages); _chunk = chunk; _cutAfter = cutAfter; _block = block;
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        if (_block)
            await Task.Delay(Timeout.Infinite, cancellationToken);
        Reads++;
        if (_current == null || _pos >= _current.Length)
        {
            if (_messages.Count == 0) return 0;
            _current = _messages.Dequeue(); _pos = 0;
        }
        if (_total >= _cutAfter) return 0;
        var n = Math.Min(Math.Min(_chunk, buffer.Length), _current.Length - _pos);
        _current.AsMemory(_pos, n).CopyTo(buffer);
        _pos += n; _total += n;
        IsMessageComplete = _pos >= _current.Length;
        return n;
    }

    public override int Read(byte[] buffer, int offset, int count) => ReadAsync(buffer.AsMemory(offset, count)).AsTask().GetAwaiter().GetResult();
    public override bool CanRead => true;
    public override bool CanSeek => false;
    public override bool CanWrite => false;
    public override long Length => throw new NotSupportedException();
    public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
    public override void Flush() { }
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
}
