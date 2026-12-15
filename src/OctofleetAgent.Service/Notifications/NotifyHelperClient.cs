using System.IO.Pipes;
using System.Runtime.InteropServices;
using Microsoft.Extensions.Logging;
using OctofleetAgent.Service.Screen;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The agent's end of the notification helper (OctofleetScreenHelper --notify in the signed-on user's session):
/// starts it like the screen helper (CreateProcessAsUser into the active session), connects to its pipe and
/// reads its answers. The helper waits on the pipe without polling and ends when this connection closes, so
/// it costs nothing while no toast is due. The pipe's server must be the helper EXE: no other program in the
/// session may answer the agent.
/// </summary>
public sealed class NotifyHelperClient : IDisposable
{
    private readonly ILogger _logger;
    private readonly ScreenHelperManager _manager;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private NamedPipeClientStream? _pipe;

    /// <summary>An answer of the user (postpone, restart now, dismissed, consent)</summary>
    public event Action<ToastAnswer>? Answer;

    public NotifyHelperClient(ILogger logger)
    {
        _logger = logger;
        _manager = new ScreenHelperManager(logger, notify: true);
    }

    public bool Connected => _pipe?.IsConnected == true;

    /// <summary>Sends the command to the helper, starting and connecting it first; false when nobody is signed in
    /// or the helper could not be reached (the caller restarts on time anyway)</summary>
    public async Task<bool> SendAsync(ToastCommand command, CancellationToken ct)
    {
        await _gate.WaitAsync(ct);
        try
        {
            if (!Connected && !await ConnectAsync(ct))
                return false;
            var bytes = ToastMessages.Serialize(command);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(5));
            await _pipe!.WriteAsync(bytes, timeout.Token);
            return true;
        }
        catch (Exception ex) when (ex is IOException or OperationCanceledException or ObjectDisposedException or InvalidOperationException)
        {
            if (ct.IsCancellationRequested) throw;
            _logger.LogWarning("Notification helper: sending failed ({Error}); the restart happens on time anyway", ex.Message);
            Disconnect();
            return false;
        }
        finally
        {
            _gate.Release();
        }
    }

    private async Task<bool> ConnectAsync(CancellationToken ct)
    {
        Disconnect();
        if (!await _manager.EnsureHelperRunningAsync(ct))
            return false;
        for (var attempt = 1; attempt <= 3; attempt++)
        {
            var pipe = new NamedPipeClientStream(".", ToastMessages.PipeName, PipeDirection.InOut, PipeOptions.Asynchronous);
            try
            {
                await pipe.ConnectAsync(3000, ct);
                pipe.ReadMode = PipeTransmissionMode.Message;
                if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid) || !_manager.IsHelperProcess((int)pid))
                {
                    _logger.LogWarning("Notification helper: the pipe {Pipe} is held by another program (PID {Pid}); no toast",
                        ToastMessages.PipeName, pid);
                    pipe.Dispose();
                    return false;
                }
                _pipe = pipe;
                _ = Task.Run(() => ReadLoopAsync(pipe));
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
                _logger.LogWarning("Notification helper: connecting failed: {Error}", ex.Message);
                await Task.Delay(1000, ct);
            }
        }
        _logger.LogWarning("Notification helper: no connection to its pipe; no toast");
        return false;
    }

    private async Task ReadLoopAsync(NamedPipeClientStream pipe)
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
                    Answer?.Invoke(answer);
            }
        }
        catch (Exception ex) when (ex is IOException or ObjectDisposedException or OperationCanceledException)
        {
            // the helper ended (the user signed out) or the agent closed the connection
        }
        finally
        {
            if (ReferenceEquals(_pipe, pipe))
                Disconnect();
        }
    }

    /// <summary>Closes the connection: the helper takes its toast away and ends</summary>
    public void Disconnect()
    {
        var pipe = Interlocked.Exchange(ref _pipe, null);
        try { pipe?.Dispose(); } catch { }
    }

    public void Dispose()
    {
        Disconnect();
        _gate.Dispose();
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetNamedPipeServerProcessId(IntPtr pipe, out uint serverProcessId);
}
