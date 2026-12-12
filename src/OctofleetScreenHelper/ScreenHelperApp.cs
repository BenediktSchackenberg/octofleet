using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using OctofleetAgent.Service.Notifications;

namespace OctofleetScreenHelper;

/// <summary>
/// Screen helper application - runs in user session, provides screen capture via named pipe IPC.
/// </summary>
public class ScreenHelperApp : ApplicationContext
{
    private readonly NotifyIcon _trayIcon;
    private readonly ContextMenuStrip _contextMenu;
    private readonly CancellationTokenSource _cts = new();
    
    private NamedPipeServerStream? _pipeServer;
    private bool _isStreaming;
    private int _framesSent;
    private Task? _pipeTask;
    private Task? _streamTask;
    // frames and answers are written from two loops; one write at a time, none longer than WriteTimeout
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private static readonly TimeSpan WriteTimeout = TimeSpan.FromSeconds(5);
    // one helper per screen session: it ends when the agent leaves, or when no agent comes
    private static readonly TimeSpan FirstConnectTimeout = TimeSpan.FromSeconds(60);
    
    // Capture settings (set by service)
    private int _quality = 50;
    private int _maxWidth = 1920;
    private int _maxHeight = 1080;
    private int _monitorIndex = 0;
    private int _targetFps = 10;
    private bool _notice = true;
    private string? _noticeText;
    private string? _currentSessionId;
    // the sharing card (the restart card's style): who views the screen, since when, Stop sharing - in place of
    // the old English tray balloon (ConfigMgr remote control: session notification indicator)
    private readonly Control _ui = new();
    private readonly ToastText _text = new(CultureInfo.CurrentUICulture);
    private readonly string _user = $"{Environment.UserDomainName}\\{Environment.UserName}";
    private ToastForm? _card;
    private string? _viewer;
    private DateTimeOffset _since;
    
    public ScreenHelperApp()
    {
        // a window handle on the UI thread: the card is shown from the streaming task
        _ui.CreateControl();
        _ = _ui.Handle;
        // Create context menu
        _contextMenu = new ContextMenuStrip();
        _contextMenu.Items.Add("Status: Idle", null, null);
        _contextMenu.Items.Add("-");
        _contextMenu.Items.Add("Exit", null, OnExit);
        
        // Load custom icon
        Icon trayIcon = SystemIcons.Application;
        try
        {
            // Try to load from embedded resource
            var assembly = System.Reflection.Assembly.GetExecutingAssembly();
            var stream = assembly.GetManifestResourceStream("OctofleetScreenHelper.Assets.octofleet.ico");
            if (stream != null)
            {
                trayIcon = new Icon(stream);
            }
        }
        catch { }
        
        // Create tray icon
        _trayIcon = new NotifyIcon
        {
            Icon = trayIcon,
            Text = "Octofleet Screen Helper",
            Visible = true,
            ContextMenuStrip = _contextMenu
        };
        
        // while the screen is shared with the notice on: the sharing card again, else the status
        _trayIcon.DoubleClick += (s, e) =>
        {
            if (_isStreaming && _notice) ShowSharingCard(); else ShowStatus();
        };
        
        // Start pipe server
        _pipeTask = Task.Run(() => RunPipeServerAsync(_cts.Token));
        
        UpdateStatus("Ready - waiting for connection");
    }
    
    private async Task RunPipeServerAsync(CancellationToken cancellationToken)
    {
        // Use fixed pipe name - must match ScreenIpcClient
        var pipeName = "octofleet-screen";
        var started = System.Diagnostics.Stopwatch.StartNew();
        
        while (!cancellationToken.IsCancellationRequested && started.Elapsed < FirstConnectTimeout)
        {
            try
            {
                UpdateStatus("Waiting for service connection...");
                
                // Create pipe with security that allows SYSTEM and Administrators to connect
                var pipeSecurity = new PipeSecurity();
                pipeSecurity.AddAccessRule(new PipeAccessRule(
                    new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                    PipeAccessRights.FullControl,
                    AccessControlType.Allow));
                pipeSecurity.AddAccessRule(new PipeAccessRule(
                    new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
                    PipeAccessRights.FullControl,
                    AccessControlType.Allow));
                pipeSecurity.AddAccessRule(new PipeAccessRule(
                    new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null),
                    PipeAccessRights.FullControl,
                    AccessControlType.Allow));
                
                _pipeServer = NamedPipeServerStreamAcl.Create(
                    pipeName,
                    PipeDirection.InOut,
                    1,
                    PipeTransmissionMode.Message,
                    PipeOptions.Asynchronous,
                    0, 0,
                    pipeSecurity);
                
                using (var wait = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken))
                {
                    wait.CancelAfter(FirstConnectTimeout);
                    try
                    {
                        await _pipeServer.WaitForConnectionAsync(wait.Token);
                    }
                    catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
                    {
                        UpdateStatus("No service connection - exiting");
                        break;
                    }
                }
                UpdateStatus("Service connected");
                
                // Handle commands from service; when the service leaves, the helper's work is done
                await HandleServiceConnectionAsync(cancellationToken);
                break;
            }
            catch (OperationCanceledException)
            {
                break;
            }
            catch (Exception ex)
            {
                UpdateStatus($"Error: {ex.Message}");
                await Task.Delay(2000, cancellationToken);
            }
            finally
            {
                _pipeServer?.Dispose();
                _pipeServer = null;
            }
        }
        ExitHelper();
    }
    
    private async Task HandleServiceConnectionAsync(CancellationToken cancellationToken)
    {
        if (_pipeServer == null) return;
        
        var buffer = new byte[4096];
        
        while (!cancellationToken.IsCancellationRequested && _pipeServer.IsConnected)
        {
            try
            {
                var bytesRead = await _pipeServer.ReadAsync(buffer, 0, buffer.Length, cancellationToken);
                if (bytesRead == 0)
                {
                    // Connection closed
                    break;
                }
                
                var json = Encoding.UTF8.GetString(buffer, 0, bytesRead);
                await HandleCommandAsync(json, cancellationToken);
            }
            catch (IOException)
            {
                // Pipe broken
                break;
            }
        }
        
        StopStreaming();
        if (_streamTask != null)
            await Task.WhenAny(_streamTask, Task.Delay(WriteTimeout));
        UpdateStatus("Service disconnected");
    }
    
    private async Task HandleCommandAsync(string json, CancellationToken cancellationToken)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            var cmd = root.GetProperty("cmd").GetString();
            
            switch (cmd)
            {
                case "start":
                    _currentSessionId = root.GetProperty("sessionId").GetString();
                    _quality = root.TryGetProperty("quality", out var q) ? GetQualityValue(q.GetString()) : 50;
                    _targetFps = root.TryGetProperty("fps", out var f) ? f.GetInt32() : 10;
                    _monitorIndex = root.TryGetProperty("monitor", out var m) ? m.GetInt32() : 0;
                    _maxWidth = root.TryGetProperty("maxWidth", out var mw) ? mw.GetInt32() : 1920;
                    _maxHeight = root.TryGetProperty("maxHeight", out var mh) ? mh.GetInt32() : 1080;
                    // an older agent sends neither: the notice as before
                    _notice = !root.TryGetProperty("notice", out var nb) || nb.ValueKind != JsonValueKind.False;
                    _noticeText = root.TryGetProperty("noticeText", out var nt) && nt.ValueKind == JsonValueKind.String
                        && !string.IsNullOrWhiteSpace(nt.GetString()) ? nt.GetString() : null;
                    // the console user who views the screen (a newer agent and server)
                    _viewer = root.TryGetProperty("viewer", out var vw) && vw.ValueKind == JsonValueKind.String ? vw.GetString() : null;
                    
                    if (_streamTask is { IsCompleted: false })
                    {
                        await SendResponseAsync(new { type = "error", message = "Already streaming" });
                        break;
                    }
                    // in the background: the command loop must keep reading, or the agent's stop
                    // (and the end of the connection) would never be seen while frames are sent
                    _streamTask = Task.Run(() => StartStreamingAsync(cancellationToken));
                    break;
                    
                case "stop":
                    StopStreaming();
                    await SendResponseAsync(new { type = "stopped" });
                    break;
                    
                case "get_monitors":
                    var monitors = GetMonitorInfo();
                    await SendResponseAsync(new { type = "monitors", monitors });
                    break;
                    
                case "ping":
                    await SendResponseAsync(new { type = "pong" });
                    break;
            }
        }
        catch (Exception ex)
        {
            await SendResponseAsync(new { type = "error", message = ex.Message });
        }
    }
    
    private int GetQualityValue(string? quality) => quality switch
    {
        "low" => 30,
        "medium" => 50,
        "high" => 75,
        _ => 50
    };
    
    private async Task StartStreamingAsync(CancellationToken cancellationToken)
    {
        if (_isStreaming)
        {
            await SendResponseAsync(new { type = "error", message = "Already streaming" });
            return;
        }
        
        _isStreaming = true;
        _framesSent = 0;
        UpdateStatus($"🖥️ STREAMING (Session: {_currentSessionId?.Substring(0, 8)}...)");
        _since = DateTimeOffset.Now;
        if (_notice)
            OnUi(ShowSharingCard);
        
        var frameDelayMs = 1000 / _targetFps;
        var stopwatch = System.Diagnostics.Stopwatch.StartNew();
        
        try
        {
            while (!cancellationToken.IsCancellationRequested && _isStreaming && _pipeServer?.IsConnected == true)
            {
                stopwatch.Restart();
                
                var frame = CaptureFrame();
                if (frame != null)
                {
                    // the image's own size: the page sizes its canvas by it (the limits drew a 1280x1024
                    // screen into a 1920x1080 canvas, with a black band)
                    await SendResponseAsync(new
                    {
                        type = "frame",
                        data = Convert.ToBase64String(frame.Value.Data),
                        width = frame.Value.Width,
                        height = frame.Value.Height
                    });
                    _framesSent++;
                    
                    if (_framesSent % 100 == 0)
                    {
                        UpdateStatus($"🖥️ STREAMING ({_framesSent} frames)");
                    }
                }
                
                // Maintain frame rate
                var elapsed = (int)stopwatch.ElapsedMilliseconds;
                if (elapsed < frameDelayMs)
                {
                    await Task.Delay(frameDelayMs - elapsed, cancellationToken);
                }
            }
        }
        finally
        {
            StopStreaming();
        }
    }
    
    private void StopStreaming()
    {
        if (!_isStreaming) return;
        
        _isStreaming = false;
        UpdateStatus($"Stopped after {_framesSent} frames");
        OnUi(() =>
        {
            _card?.CloseByAgent();
            _card = null;
        });
        _currentSessionId = null;
    }
    
    private (byte[] Data, int Width, int Height)? CaptureFrame()
    {
        try
        {
            var screens = Screen.AllScreens;
            if (screens.Length == 0) return null;
            
            var screen = _monitorIndex < screens.Length ? screens[_monitorIndex] : Screen.PrimaryScreen;
            if (screen == null) return null;
            
            var bounds = screen.Bounds;
            
            // Calculate scaled dimensions
            int targetWidth = bounds.Width;
            int targetHeight = bounds.Height;
            
            if (bounds.Width > _maxWidth || bounds.Height > _maxHeight)
            {
                float scaleX = (float)_maxWidth / bounds.Width;
                float scaleY = (float)_maxHeight / bounds.Height;
                float scale = Math.Min(scaleX, scaleY);
                
                targetWidth = (int)(bounds.Width * scale);
                targetHeight = (int)(bounds.Height * scale);
            }
            
            // Capture screen
            using var bitmap = new Bitmap(bounds.Width, bounds.Height, PixelFormat.Format24bppRgb);
            using (var graphics = Graphics.FromImage(bitmap))
            {
                graphics.CopyFromScreen(bounds.Location, Point.Empty, bounds.Size);
            }
            
            // Scale if needed
            Bitmap outputBitmap = bitmap;
            bool needsDispose = false;
            
            if (targetWidth != bounds.Width || targetHeight != bounds.Height)
            {
                outputBitmap = new Bitmap(targetWidth, targetHeight);
                needsDispose = true;
                using (var graphics = Graphics.FromImage(outputBitmap))
                {
                    graphics.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.Bilinear;
                    graphics.DrawImage(bitmap, 0, 0, targetWidth, targetHeight);
                }
            }
            
            try
            {
                // Convert to JPEG
                using var ms = new MemoryStream();
                var jpegEncoder = ImageCodecInfo.GetImageEncoders()
                    .FirstOrDefault(c => c.FormatID == ImageFormat.Jpeg.Guid);
                
                if (jpegEncoder != null)
                {
                    var encoderParams = new EncoderParameters(1);
                    encoderParams.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, _quality);
                    outputBitmap.Save(ms, jpegEncoder, encoderParams);
                }
                else
                {
                    outputBitmap.Save(ms, ImageFormat.Jpeg);
                }
                
                return (ms.ToArray(), targetWidth, targetHeight);
            }
            finally
            {
                if (needsDispose)
                {
                    outputBitmap.Dispose();
                }
            }
        }
        catch
        {
            return null;
        }
    }
    
    private object[] GetMonitorInfo()
    {
        return Screen.AllScreens.Select((screen, index) => new
        {
            index,
            name = screen.DeviceName,
            width = screen.Bounds.Width,
            height = screen.Bounds.Height,
            isPrimary = screen.Primary
        }).ToArray<object>();
    }
    
    private async Task SendResponseAsync(object data)
    {
        var pipe = _pipeServer;
        if (pipe?.IsConnected != true) return;

        var bytes = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(data));
        if (!await _writeLock.WaitAsync(WriteTimeout))
        {
            DropConnection(pipe);
            return;
        }
        try
        {
            // the agent reads every message; one it does not read within WriteTimeout means it is gone
            using var timeout = new CancellationTokenSource(WriteTimeout);
            await pipe.WriteAsync(bytes, timeout.Token);
        }
        catch (OperationCanceledException)
        {
            DropConnection(pipe);
        }
        catch (Exception ex) when (ex is IOException or ObjectDisposedException or InvalidOperationException)
        {
            // Pipe broken, will be handled by read loop
        }
        finally
        {
            _writeLock.Release();
        }
    }

    /// <summary>Ends the connection to the agent: the read loop ends, and with it the helper.</summary>
    private void DropConnection(NamedPipeServerStream pipe)
    {
        UpdateStatus("Service does not read - disconnecting");
        try { pipe.Disconnect(); } catch { }
    }

    /// <summary>The session is over: stop, remove the tray icon and end the process.</summary>
    private void ExitHelper()
    {
        StopStreaming();
        try { _trayIcon.Visible = false; } catch { }
        Application.Exit();
        // should the message loop not end (Application.Exit from this thread), end the process anyway
        _ = Task.Delay(TimeSpan.FromSeconds(5)).ContinueWith(_ => Environment.Exit(0));
    }
    
    private void UpdateStatus(string status)
    {
        if (_trayIcon.ContextMenuStrip?.InvokeRequired == true)
        {
            _trayIcon.ContextMenuStrip.Invoke(() => UpdateStatus(status));
            return;
        }
        
        _trayIcon.Text = $"Octofleet Screen Helper\n{status}";
        if (_contextMenu.Items.Count > 0)
        {
            _contextMenu.Items[0].Text = $"Status: {status}";
        }
    }
    
    private void OnUi(Action action)
    {
        try
        {
            if (_ui.IsHandleCreated && !_ui.IsDisposed)
                _ui.BeginInvoke(action);
        }
        catch (InvalidOperationException) { }   // the helper is ending
    }

    /// <summary>The sharing card: who views the screen, since when, Stop sharing (the X only hides it; a double
    /// click on the tray icon shows it again)</summary>
    private void ShowSharingCard()
    {
        if (!_isStreaming)
            return;
        if (_card == null || _card.IsDisposed)
        {
            _card = new ToastForm(_text);
            _card.Answered += answer =>
            {
                if (answer.Type == "stop_sharing")
                    _ = StopSharingByUserAsync();
            };
        }
        _card.ShowSharing(new ToastCommand { Cmd = "sharing", Viewer = _viewer, Since = _since, Text = _noticeText });
    }

    /// <summary>Stop sharing on the card: frames stop at once; the agent ends the session and reports it (audited
    /// like a decline)</summary>
    private async Task StopSharingByUserAsync()
    {
        await SendResponseAsync(new { type = "stop_requested", user = _user });
        StopStreaming();
    }
    
    private void ShowStatus()
    {
        var status = _isStreaming 
            ? $"Currently streaming (Session: {_currentSessionId})\nFrames sent: {_framesSent}"
            : "Not streaming";
        
        MessageBox.Show(status, "Octofleet Screen Helper", MessageBoxButtons.OK, MessageBoxIcon.Information);
    }
    
    private void OnExit(object? sender, EventArgs e)
    {
        StopStreaming();
        _cts.Cancel();
        _trayIcon.Visible = false;
        Application.Exit();
    }
    
    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _cts.Cancel();
            _pipeServer?.Dispose();
            _trayIcon.Dispose();
            _contextMenu.Dispose();
            _card?.Dispose();
            _ui.Dispose();
            _cts.Dispose();
        }
        base.Dispose(disposing);
    }
}
