using System;
using System.Globalization;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using OctofleetAgent.Service.Notifications;

namespace OctofleetScreenHelper;

/// <summary>
/// The helper's notification role (OctofleetScreenHelper --notify), started by the agent in the signed-on
/// user's session: it waits on its pipe (ToastMessages.PipeName) for the agent and shows what the agent sends -
/// the restart toast, a notice, a consent question - and sends the user's answer back. Same pipe security as the
/// screen helper (SYSTEM, administrators, authenticated users), and the agent checks that the pipe's server is
/// this EXE. No tray icon, no timer while nothing is shown: it waits on the pipe and costs no CPU. It ends when
/// the agent closes the connection (or does not connect within a minute).
/// </summary>
public sealed class NotifyHelperApp : ApplicationContext
{
    private static readonly TimeSpan FirstConnectTimeout = TimeSpan.FromSeconds(60);
    private static readonly TimeSpan WriteTimeout = TimeSpan.FromSeconds(5);

    private readonly CancellationTokenSource _cts = new();
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    // a window handle for the UI thread: commands arrive on the pipe's thread
    private readonly Control _ui = new();
    private readonly ToastText _text = new(CultureInfo.CurrentUICulture);
    private readonly string _user = $"{Environment.UserDomainName}\\{Environment.UserName}";
    private NamedPipeServerStream? _pipe;
    private ToastForm? _toast;

    public NotifyHelperApp()
    {
        _ui.CreateControl();
        _ = _ui.Handle;
        _ = Task.Run(() => RunPipeAsync(_cts.Token));
    }

    private async Task RunPipeAsync(CancellationToken ct)
    {
        try
        {
            var security = new PipeSecurity();
            security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                PipeAccessRights.FullControl, AccessControlType.Allow));
            security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
                PipeAccessRights.FullControl, AccessControlType.Allow));
            security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null),
                PipeAccessRights.FullControl, AccessControlType.Allow));
            _pipe = NamedPipeServerStreamAcl.Create(ToastMessages.PipeName, PipeDirection.InOut, 1,
                PipeTransmissionMode.Message, PipeOptions.Asynchronous, 0, 0, security);

            using (var wait = CancellationTokenSource.CreateLinkedTokenSource(ct))
            {
                wait.CancelAfter(FirstConnectTimeout);
                await _pipe.WaitForConnectionAsync(wait.Token);
            }

            var buffer = new byte[ToastMessages.MaxMessageBytes];
            while (!ct.IsCancellationRequested && _pipe.IsConnected)
            {
                var length = 0;
                do
                {
                    var read = await _pipe.ReadAsync(buffer.AsMemory(length, buffer.Length - length), ct);
                    if (read == 0) return;
                    length += read;
                } while (!_pipe.IsMessageComplete && length < buffer.Length);
                if (!_pipe.IsMessageComplete)
                    return;   // not a message of the agent
                var command = ToastMessages.ParseCommand(buffer.AsSpan(0, length));
                if (command != null)
                    _ui.BeginInvoke(() => Show(command));
            }
        }
        catch (Exception ex) when (ex is OperationCanceledException or IOException or ObjectDisposedException)
        {
            // the agent left, or never came
        }
        finally
        {
            try { _ui.BeginInvoke(ExitThread); } catch { Environment.Exit(0); }
        }
    }

    private void Show(ToastCommand command)
    {
        if (command.Cmd == "close")
        {
            _toast?.CloseByAgent();
            _toast = null;
            return;
        }
        if (_toast == null || _toast.IsDisposed)
        {
            _toast = new ToastForm(_text);
            _toast.Answered += answer => _ = SendAsync(answer with { User = _user });
        }
        switch (command.Cmd)
        {
            case "restart":
                _toast.ShowRestart(command);
                break;
            case "info":
                _toast.ShowInfo(command);
                break;
            case "consent":
                _toast.ShowConsent(command);
                break;
        }
    }

    private async Task SendAsync(ToastAnswer answer)
    {
        var pipe = _pipe;
        if (pipe?.IsConnected != true) return;
        if (!await _writeLock.WaitAsync(WriteTimeout)) return;
        try
        {
            using var timeout = new CancellationTokenSource(WriteTimeout);
            await pipe.WriteAsync(ToastMessages.Serialize(answer), timeout.Token);
        }
        catch (Exception ex) when (ex is IOException or OperationCanceledException or ObjectDisposedException or InvalidOperationException)
        {
            // the agent is gone: the read loop ends the helper
        }
        finally
        {
            _writeLock.Release();
        }
    }

    protected override void ExitThreadCore()
    {
        _toast?.CloseByAgent();
        base.ExitThreadCore();
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _cts.Cancel();
            _pipe?.Dispose();
            _toast?.Dispose();
            _ui.Dispose();
            _cts.Dispose();
        }
        base.Dispose(disposing);
    }
}
