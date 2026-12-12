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
/// the restart card, a notice, a consent question - and sends the user's answer back. Same pipe security as the
/// screen helper (SYSTEM, administrators, authenticated users), and the agent checks that the pipe's server is
/// this EXE. While a restart is planned it shows an Octofleet tray icon ("Restart at 11:52 - deadline ..."); a
/// click asks the agent for the card with the current plan (ConfigMgr Software Center: reopen what is planned).
/// No timer while nothing is shown: it waits on the pipe and costs no CPU. It ends - the tray icon with it - when
/// the agent closes the connection (the restart was cancelled or happened), or does not connect within a minute.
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
    // while a restart is planned: the tray icon to reopen the card
    private NotifyIcon? _tray;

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
        if (command.Cmd is "restart" or "plan" && command.RestartAt is { } at && command.Deadline is { } deadline)
            UpdateTray(_text.TrayText(at, deadline, command.LeftToUser, DateTimeOffset.Now));
        if (command.Cmd == "plan")
            return;   // the plan changed (a postpone): the tray icon's text only, the card stays closed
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

    /// <summary>The tray icon while a restart is planned: its text says when; a click reopens the card</summary>
    private void UpdateTray(string text)
    {
        if (_tray == null)
        {
            _tray = new NotifyIcon { Icon = LoadIcon(), Visible = true };
            // a click (left or right; no menu) asks the agent for the card with the current plan
            _tray.MouseClick += (_, _) => _ = SendAsync(new ToastAnswer { Type = "reopen", User = _user });
        }
        _tray.Text = text.Length > 127 ? text[..127] : text;
    }

    private static System.Drawing.Icon LoadIcon()
    {
        try
        {
            using var stream = typeof(NotifyHelperApp).Assembly.GetManifestResourceStream("OctofleetScreenHelper.Assets.octofleet.ico");
            if (stream != null)
                return new System.Drawing.Icon(stream);
        }
        catch (Exception ex) when (ex is ArgumentException or IOException) { }
        return System.Drawing.SystemIcons.Application;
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
        // the plan is gone (cancelled, restarted) or the agent left: no tray icon left behind
        if (_tray != null)
            _tray.Visible = false;
        base.ExitThreadCore();
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _cts.Cancel();
            _pipe?.Dispose();
            _toast?.Dispose();
            if (_tray != null)
            {
                _tray.Visible = false;
                _tray.Dispose();
            }
            _ui.Dispose();
            _cts.Dispose();
        }
        base.Dispose(disposing);
    }
}
