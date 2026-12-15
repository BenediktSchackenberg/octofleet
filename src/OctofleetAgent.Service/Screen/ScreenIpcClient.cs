using System;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service.Screen;

/// <summary>
/// Named pipe client for communicating with OctofleetScreenHelper running in user session.
/// </summary>
public class ScreenIpcClient : IDisposable
{
    private readonly ILogger _logger;
    private readonly string _pipeName;
    private NamedPipeClientStream? _pipeClient;
    private bool _disposed;
    // reused for every read; a frame is put together from as many reads as it needs (PipeMessages)
    private readonly byte[] _readBuffer = new byte[64 * 1024];
    
    public event Func<ScreenFrame, Task>? OnFrame;
    public event Action<string>? OnError;
    public event Action? OnDisconnected;
    /// <summary>The signed-on user chose Stop sharing on the sharing card (DOMAIN\user)</summary>
    public event Action<string?>? OnStopRequested;
    
    public bool IsConnected => _pipeClient?.IsConnected == true;
    
    public ScreenIpcClient(ILogger logger, string? username = null)
    {
        _logger = logger;
        // Use fixed pipe name - simpler and avoids username detection issues
        _pipeName = "octofleet-screen";
        _logger.LogInformation("Screen IPC pipe name: {PipeName}", _pipeName);
    }
    
    /// <summary>
    /// Connect to the screen helper.
    /// </summary>
    public async Task<bool> ConnectAsync(int timeoutMs = 5000, CancellationToken cancellationToken = default)
    {
        try
        {
            _pipeClient = new NamedPipeClientStream(
                ".",
                _pipeName,
                PipeDirection.InOut,
                PipeOptions.Asynchronous);
            
            await _pipeClient.ConnectAsync(timeoutMs, cancellationToken);
            // the helper writes one message per frame: read them as messages, not as a byte stream
            if (OperatingSystem.IsWindows())
                _pipeClient.ReadMode = PipeTransmissionMode.Message;
            _logger.LogInformation("Connected to screen helper via pipe: {PipeName}", _pipeName);
            return true;
        }
        catch (TimeoutException)
        {
            _logger.LogWarning("Timeout connecting to screen helper - helper may not be running");
            return false;
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Failed to connect to screen helper");
            return false;
        }
    }
    
    /// <summary>
    /// Start screen capture streaming.
    /// </summary>
    public async Task StartCaptureAsync(
        string sessionId,
        string quality = "medium",
        int fps = 10,
        int monitorIndex = 0,
        CancellationToken cancellationToken = default,
        bool notice = true,
        string? noticeText = null,
        string? viewer = null)
    {
        await SendCommandAsync(new
        {
            cmd = "start",
            sessionId,
            // device notifications: the sharing card ("Your screen is being shared", who views it, Stop sharing),
            // hidden when the policy says so
            notice,
            noticeText,
            viewer,
            quality,
            fps,
            monitor = monitorIndex,
            maxWidth = quality switch { "low" => 1280, "medium" => 1920, "high" => 2560, _ => 1920 },
            maxHeight = quality switch { "low" => 720, "medium" => 1080, "high" => 1440, _ => 1080 }
        }, cancellationToken);
    }
    
    /// <summary>
    /// Stop screen capture streaming.
    /// </summary>
    public async Task StopCaptureAsync(CancellationToken cancellationToken = default)
    {
        await SendCommandAsync(new { cmd = "stop" }, cancellationToken);
    }
    
    /// <summary>
    /// Get available monitors.
    /// </summary>
    public async Task<MonitorInfo[]?> GetMonitorsAsync(CancellationToken cancellationToken = default)
    {
        await SendCommandAsync(new { cmd = "get_monitors" }, cancellationToken);
        
        var response = await ReadResponseAsync(cancellationToken);
        if (response == null) return null;
        
        using var doc = JsonDocument.Parse(response);
        var root = doc.RootElement;
        
        if (root.GetProperty("type").GetString() != "monitors")
            return null;
        
        var monitors = root.GetProperty("monitors");
        var result = new List<MonitorInfo>();
        
        foreach (var m in monitors.EnumerateArray())
        {
            result.Add(new MonitorInfo
            {
                Index = m.GetProperty("index").GetInt32(),
                Name = m.GetProperty("name").GetString() ?? "",
                Width = m.GetProperty("width").GetInt32(),
                Height = m.GetProperty("height").GetInt32(),
                IsPrimary = m.GetProperty("isPrimary").GetBoolean()
            });
        }
        
        return result.ToArray();
    }
    
    /// <summary>
    /// Run the receive loop - processes frames and forwards them.
    /// </summary>
    public async Task RunReceiveLoopAsync(CancellationToken cancellationToken)
    {
        while (!cancellationToken.IsCancellationRequested && IsConnected)
        {
            try
            {
                var response = await ReadResponseAsync(cancellationToken);
                if (response == null)
                {
                    _logger.LogWarning("Screen helper disconnected");
                    OnDisconnected?.Invoke();
                    break;
                }
                if (response.Length == 0)
                {
                    _logger.LogWarning("Dropped a screen helper message larger than {Max} bytes", PipeMessages.MaxMessageBytes);
                    continue;
                }
                
                using var doc = JsonDocument.Parse(response);
                var root = doc.RootElement;
                var type = root.GetProperty("type").GetString();
                
                switch (type)
                {
                    case "frame":
                        var frame = new ScreenFrame
                        {
                            Data = Convert.FromBase64String(root.GetProperty("data").GetString()!),
                            Width = root.GetProperty("width").GetInt32(),
                            Height = root.GetProperty("height").GetInt32()
                        };
                        if (OnFrame != null)
                        {
                            await OnFrame(frame);
                        }
                        break;
                        
                    case "error":
                        var message = root.GetProperty("message").GetString();
                        _logger.LogError("Screen helper error: {Message}", message);
                        OnError?.Invoke(message ?? "Unknown error");
                        break;
                        
                    case "stopped":
                        _logger.LogInformation("Screen helper stopped streaming");
                        break;

                    case "stop_requested":
                        var user = root.TryGetProperty("user", out var u) && u.ValueKind == JsonValueKind.String ? u.GetString() : null;
                        _logger.LogInformation("Screen sharing stopped by the signed-on user {User}", user ?? "?");
                        OnStopRequested?.Invoke(user);
                        break;
                }
            }
            catch (OperationCanceledException)
            {
                break;
            }
            catch (IOException)
            {
                _logger.LogWarning("Screen helper pipe broken");
                OnDisconnected?.Invoke();
                break;
            }
            catch (Exception ex)
            {
                _logger.LogError(ex, "Error processing screen helper response");
            }
        }
    }
    
    private async Task SendCommandAsync(object command, CancellationToken cancellationToken)
    {
        if (_pipeClient?.IsConnected != true)
            throw new InvalidOperationException("Not connected to screen helper");
        
        var json = JsonSerializer.Serialize(command);
        var bytes = Encoding.UTF8.GetBytes(json);
        
        await _pipeClient.WriteAsync(bytes, 0, bytes.Length, cancellationToken);
        await _pipeClient.FlushAsync(cancellationToken);
    }
    
    private async Task<string?> ReadResponseAsync(CancellationToken cancellationToken)
    {
        if (_pipeClient?.IsConnected != true)
            return null;
        
        var pipe = _pipeClient;
        // a whole message, however many reads it takes (one read returned part of a frame, or two)
        var message = await PipeMessages.ReadMessageAsync(pipe,
            () => !OperatingSystem.IsWindows() || pipe.IsMessageComplete, _readBuffer, PipeMessages.MaxMessageBytes,
            cancellationToken);
        return message == null ? null : Encoding.UTF8.GetString(message);
    }
    
    /// <summary>
    /// Get the username of the currently active interactive session.
    /// </summary>
    private static string? GetActiveUsername()
    {
        // Try to get username from explorer.exe process (runs in user session)
        try
        {
            var explorer = System.Diagnostics.Process.GetProcessesByName("explorer").FirstOrDefault();
            if (explorer != null)
            {
                // This requires elevation, but the service should have it
                return GetProcessOwner(explorer.Id);
            }
        }
        catch { }
        
        return null;
    }
    
    private static string? GetProcessOwner(int processId)
    {
        // Simplified - in production would use WMI or native APIs
        return null;
    }
    
    public void Dispose()
    {
        if (!_disposed)
        {
            _disposed = true;
            _pipeClient?.Dispose();
            _pipeClient = null;
        }
    }
}

public class ScreenFrame
{
    public byte[] Data { get; set; } = Array.Empty<byte>();
    public int Width { get; set; }
    public int Height { get; set; }
}
