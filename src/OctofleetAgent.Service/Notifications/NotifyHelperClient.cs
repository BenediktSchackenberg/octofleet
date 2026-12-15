using System.IO.Pipes;
using System.Runtime.InteropServices;
using Microsoft.Extensions.Logging;
using OctofleetAgent.Service.Screen;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The agent's end of the notification helpers (OctofleetScreenHelper --notify), one in each signed-on user's
/// session: starts it like the screen helper (CreateProcessAsUser into that session), connects to its pipe
/// (ToastMessages.PipeName of the session) and reads its answers. A helper waits on its pipe without polling and
/// ends when its connection closes, so it costs nothing while no toast is due. The pipe's server must be the helper
/// EXE in that session: no other program may answer the agent.
/// </summary>
public sealed class NotifyHelperClient : IDisposable
{
    private readonly ILogger _logger;
    private readonly object _lock = new();
    private readonly Dictionary<int, Connection> _sessions = new();

    /// <summary>An answer of the user (postpone, restart now, dismissed, consent) and the session it came from</summary>
    public event Action<int, ToastAnswer>? Answer;

    private sealed class Connection
    {
        public required int Session { get; init; }
        public required ScreenHelperManager Manager { get; init; }
        public SemaphoreSlim Gate { get; } = new(1, 1);
        public NamedPipeClientStream? Pipe;
    }

    public NotifyHelperClient(ILogger logger)
    {
        _logger = logger;
    }

    /// <summary>The sessions a user is signed on to and sees, the console first</summary>
    public static IReadOnlyList<int> SignedOnSessions() => ScreenHelperManager.SignedOnSessions();

    /// <summary>The sessions with a connected helper</summary>
    public IReadOnlyList<int> ConnectedSessions()
    {
        lock (_lock)
            return _sessions.Values.Where(c => c.Pipe?.IsConnected == true).Select(c => c.Session).ToList();
    }

    /// <summary>Sends the command to the helper in this session, starting and connecting it first; false when nobody
    /// is signed on there or the helper could not be reached (the caller restarts on time anyway)</summary>
    public async Task<bool> SendAsync(int session, ToastCommand command, CancellationToken ct)
    {
        Connection? connection;
        lock (_lock)
        {
            if (!_sessions.TryGetValue(session, out connection))
                _sessions[session] = connection = new Connection { Session = session, Manager = new ScreenHelperManager(_logger, notify: true) };
        }
        await connection.Gate.WaitAsync(ct);
        try
        {
            if (connection.Pipe?.IsConnected != true && !await ConnectAsync(connection, ct))
                return false;
            var bytes = ToastMessages.Serialize(command);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(5));
            await connection.Pipe!.WriteAsync(bytes, timeout.Token);
            return true;
        }
        catch (Exception ex) when (ex is IOException or OperationCanceledException or ObjectDisposedException or InvalidOperationException)
        {
            if (ct.IsCancellationRequested) throw;
            _logger.LogWarning("Notification helper (session {Session}): sending failed ({Error}); the restart happens on time anyway",
                session, ex.Message);
            Disconnect(session);
            return false;
        }
        finally
        {
            connection.Gate.Release();
        }
    }

    /// <summary>Sends the command to the first signed-on session that takes it (the console first): a notice or a
    /// question for one user. The session it went to; null when nobody is signed on or it could not be shown.</summary>
    public async Task<int?> SendToFirstAsync(ToastCommand command, CancellationToken ct)
    {
        foreach (var session in SignedOnSessions())
            if (await SendAsync(session, command, ct))
                return session;
        return null;
    }

    private async Task<bool> ConnectAsync(Connection connection, CancellationToken ct)
    {
        Disconnect(connection.Session);
        if (!await connection.Manager.EnsureHelperInSessionAsync(connection.Session, ct))
            return false;
        var name = ToastMessages.PipeName(connection.Session);
        for (var attempt = 1; attempt <= 3; attempt++)
        {
            var pipe = new NamedPipeClientStream(".", name, PipeDirection.InOut, PipeOptions.Asynchronous);
            try
            {
                await pipe.ConnectAsync(3000, ct);
                pipe.ReadMode = PipeTransmissionMode.Message;
                if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid)
                    || !connection.Manager.IsHelperProcess((int)pid, connection.Session))
                {
                    _logger.LogWarning("Notification helper: the pipe {Pipe} is held by another program (PID {Pid}); no toast", name, pid);
                    pipe.Dispose();
                    return false;
                }
                connection.Pipe = pipe;
                _ = Task.Run(() => ReadLoopAsync(connection, pipe));
                return true;
            }
            catch (TimeoutException)
            {
                pipe.Dispose();
                await Task.Delay(1000, ct);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                pipe.Dispose();
                _logger.LogWarning("Notification helper: connecting to {Pipe} failed: {Error}", name, ex.Message);
                await Task.Delay(1000, ct);
            }
        }
        _logger.LogWarning("Notification helper: no connection to its pipe {Pipe}; no toast in session {Session}", name, connection.Session);
        return false;
    }

    private async Task ReadLoopAsync(Connection connection, NamedPipeClientStream pipe)
    {
        var buffer = new byte[ToastMessages.MaxMessageBytes];
        try
        {
            while (pipe.IsConnected)
            {
                var length = 0;
                do
                {
                    var read = await pipe.ReadAsync(buffer.AsMemory(length, buffer.Length - length));
                    if (read == 0) return;
                    length += read;
                } while (!pipe.IsMessageComplete && length < buffer.Length);
                if (!pipe.IsMessageComplete)
                {
                    _logger.LogWarning("Notification helper: message too long, connection closed");
                    return;
                }
                var answer = ToastMessages.ParseAnswer(buffer.AsSpan(0, length));
                if (answer != null)
                    Answer?.Invoke(connection.Session, answer);
            }
        }
        catch (Exception ex) when (ex is IOException or ObjectDisposedException or OperationCanceledException)
        {
            // the helper ended (the user signed out) or the agent closed the connection
        }
        finally
        {
            if (ReferenceEquals(connection.Pipe, pipe))
                Disconnect(connection.Session);
        }
    }

    /// <summary>Closes the connection to this session's helper: it takes its toast away and ends</summary>
    public void Disconnect(int session)
    {
        Connection? connection;
        lock (_lock)
            _sessions.TryGetValue(session, out connection);
        if (connection == null)
            return;
        var pipe = Interlocked.Exchange(ref connection.Pipe, null);
        try { pipe?.Dispose(); } catch { }
    }

    /// <summary>Closes the connections to all helpers (the restart was cancelled or happened)</summary>
    public void Disconnect()
    {
        List<int> sessions;
        lock (_lock)
            sessions = _sessions.Keys.ToList();
        foreach (var session in sessions)
            Disconnect(session);
    }

    public void Dispose()
    {
        Disconnect();
        lock (_lock)
        {
            foreach (var connection in _sessions.Values)
                connection.Gate.Dispose();
            _sessions.Clear();
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetNamedPipeServerProcessId(IntPtr pipe, out uint serverProcessId);
}
