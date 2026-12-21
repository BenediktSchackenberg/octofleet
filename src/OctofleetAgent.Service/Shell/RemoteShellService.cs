using System;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service.Shell;

/// <summary>
/// Background service that polls for remote shell requests and manages shell sessions.
/// </summary>
public class RemoteShellService : BackgroundService
{
    private readonly ILogger<RemoteShellService> _logger;
    private readonly ServiceConfig _config;
    private readonly HttpClient _httpClient;
    private readonly string _nodeId;
    
    private ClientWebSocket? _webSocket;
    private IShellProcess? _shellProcess;
    private readonly SemaphoreSlim _sendLock = new(1, 1);
    private CancellationTokenSource? _sessionCts;
    private bool _isSessionActive;
    
    private const int PollIntervalSeconds = 5;
    private readonly ConnectionProblems _problems;
    
    public RemoteShellService(ILogger<RemoteShellService> logger, ServiceConfig config)
    {
        _logger = logger;
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromSeconds(10));
        _nodeId = Environment.MachineName.ToUpperInvariant();
        _problems = new ConnectionProblems(logger, "Shell session check");
    }
    
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("RemoteShellService started for node {NodeId}", _nodeId);
        
        // Wait for inventory config
        while (!stoppingToken.IsCancellationRequested && !_config.IsInventoryConfigured)
        {
            await Task.Delay(1000, stoppingToken);
        }
        
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                if (!_isSessionActive)
                {
                    await CheckForPendingSession(stoppingToken);
                }
                
                // longer while the server is not reachable
                if (_isSessionActive)
                    await Task.Delay(_problems.Delay(TimeSpan.FromSeconds(PollIntervalSeconds), TimeSpan.FromMinutes(1)), stoppingToken);
                else  // idle: at once when a shell is requested (long-poll), else every 5 s (5 min while the long-poll works)
                    await AgentWake.WaitAsync("shell", _problems.Delay(AgentWake.Idle(TimeSpan.FromSeconds(PollIntervalSeconds)), TimeSpan.FromMinutes(1)), stoppingToken);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)  // also the HTTP client's timeout: logged, the loop goes on
            {
                _logger.LogError(ex, "Error in RemoteShellService loop");
                await Task.Delay(5000, stoppingToken);
            }
        }
        
        await StopSession();
        _logger.LogInformation("RemoteShellService stopped");
    }
    
    private async Task CheckForPendingSession(CancellationToken cancellationToken)
    {
        try
        {
            var url = $"{_config.InventoryApiUrl}/api/v1/shell/pending/{_nodeId}";
            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            request.Headers.Add("X-API-Key", _config.InventoryApiKey);
            
            var response = await _httpClient.SendAsync(request, cancellationToken);
            _problems.Success();
            if (!response.IsSuccessStatusCode) return;
            
            var content = await response.Content.ReadAsStringAsync(cancellationToken);
            using var doc = JsonDocument.Parse(content);
            
            var sessionElement = doc.RootElement.GetProperty("session");
            if (sessionElement.ValueKind == JsonValueKind.Null) return;
            
            var sessionId = sessionElement.GetProperty("session_id").GetString()!;
            var shellType = sessionElement.GetProperty("shell_type").GetString() ?? "powershell";
            
            _logger.LogInformation("🖥️ Shell session pending: {SessionId} (type={ShellType})", sessionId, shellType);
            
            // Start the session
            await StartSession(sessionId, shellType, cancellationToken);
        }
        catch (Exception ex)
        {
            // server not reachable, connection dropped, timeout: one short warning, not a stack trace
            if (!_problems.Report(ex, cancellationToken))
                _logger.LogError(ex, "Error checking for pending shell session");
        }
    }
    
    private async Task StartSession(string sessionId, string shellType, CancellationToken cancellationToken)
    {
        if (_isSessionActive)
        {
            _logger.LogWarning("Already have an active shell session");
            return;
        }
        
        _isSessionActive = true;
        _sessionCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var sessionToken = _sessionCts.Token;

        try
        {
            // Connect WebSocket to backend
            var wsUrl = _config.InventoryApiUrl
                .Replace("http://", "ws://")
                .Replace("https://", "wss://");
            wsUrl += $"/api/v1/shell/ws/agent/{sessionId}?api_key={_config.InventoryApiKey}";
            
            _webSocket = new ClientWebSocket();
            await _webSocket.ConnectAsync(new Uri(wsUrl), sessionToken);
            
            _logger.LogInformation("Connected to shell session WebSocket: {SessionId}", sessionId);
            
            // Receive config
            var buffer = new byte[4096];
            var result = await _webSocket.ReceiveAsync(buffer, sessionToken);
            var configJson = Encoding.UTF8.GetString(buffer, 0, result.Count);
            _logger.LogDebug("Received config: {Config}", configJson);
            
            // Start shell process (a pseudo console where Windows has one)
            _shellProcess = StartShellProcess(shellType);
            
            if (_shellProcess == null)
            {
                _logger.LogError("Failed to start shell process");
                return;
            }
            
            // Send ready
            await SendWebSocketJsonAsync(new { type = "ready" }, sessionToken);
            
            _logger.LogInformation("🖥️ Remote shell ACTIVE - session {SessionId}, shell={ShellType}, {Mode}", sessionId, shellType,
                _shellProcess.Mode == ShellMode.PseudoConsole ? "pseudo console" : "redirected streams");
            
            // Start tasks for bidirectional communication
            var readOutputTask = ReadShellOutputAsync(sessionToken);
            var readInputTask = ReadWebSocketInputAsync(sessionToken);
            
            // Wait for either to complete
            await Task.WhenAny(readOutputTask, readInputTask);
        }
        catch (OperationCanceledException)
        {
            _logger.LogInformation("Shell session cancelled");
        }
        catch (WebSocketException ex)
        {
            _logger.LogWarning("WebSocket error: {Message}", ex.Message);
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error during shell session");
        }
        finally
        {
            await StopSession();
        }
    }
    
    private IShellProcess? StartShellProcess(string shellType)
    {
        var (fileName, args) = ShellProtocol.CommandLine(shellType);
        var workingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var mode = ShellProtocol.ChooseMode(OperatingSystem.IsWindows(), Environment.OSVersion.Version.Build, shellType);
        
        if (mode == ShellMode.PseudoConsole && OperatingSystem.IsWindows())
        {
            try
            {
                var shell = ConPtyShell.Start(fileName, args, workingDirectory, ShellProtocol.DefaultCols, ShellProtocol.DefaultRows);
                _logger.LogInformation("Started shell process in a pseudo console: {FileName} (PID={Pid})", fileName, shell.ProcessId);
                return shell;
            }
            catch (Exception ex) when (ex is IOException or EntryPointNotFoundException or DllNotFoundException or System.ComponentModel.Win32Exception or ArgumentException)
            {
                // ConPTY missing or refused: the shell still works, without a console
                _logger.LogWarning("Pseudo console not available ({Message}) - starting the shell with redirected streams", ex.Message);
            }
        }

        try
        {
            var shell = RedirectedShell.Start(fileName, args, workingDirectory);
            _logger.LogInformation("Started shell process: {FileName} (PID={Pid})", fileName, shell.ProcessId);
            return shell;
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Failed to start shell process: {FileName}", fileName);
            return null;
        }
    }
    
    private async Task ReadShellOutputAsync(CancellationToken cancellationToken)
    {
        var shell = _shellProcess;
        if (shell == null) return;
        
        try
        {
            var pump = shell.PumpOutputAsync(output => SendOutputAsync(output, cancellationToken), cancellationToken);
            var exitCode = await shell.WaitForExitAsync(cancellationToken);
            // the last output first (a pseudo console's ends when the console closes: wait briefly)
            await Task.WhenAny(pump, Task.Delay(TimeSpan.FromSeconds(1), cancellationToken));
            
            // Send exit code
            await SendWebSocketJsonAsync(new { type = "exit", code = exitCode }, cancellationToken);
            
            _logger.LogInformation("Shell process exited with code {ExitCode}", exitCode);
        }
        catch (OperationCanceledException)
        {
            // Expected
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error reading shell output");
        }
    }
    
    private async Task ReadWebSocketInputAsync(CancellationToken cancellationToken)
    {
        var shell = _shellProcess;
        if (_webSocket == null || shell == null) return;
        
        try
        {
            var buffer = new byte[16 * 1024];
            var assembler = new MessageAssembler();
            
            while (!cancellationToken.IsCancellationRequested && 
                   _webSocket.State == WebSocketState.Open)
            {
                var result = await _webSocket.ReceiveAsync(buffer, cancellationToken);
                
                if (result.MessageType == WebSocketMessageType.Close)
                {
                    _logger.LogInformation("WebSocket closed by server");
                    break;
                }
                
                // a message can come in several frames (a long paste); a bad one is skipped, never ends the session
                var json = assembler.Add(buffer.AsSpan(0, result.Count), result.EndOfMessage, out var complete);
                if (!complete)
                    continue;
                var message = json == null ? null : ShellProtocol.Parse(json);
                if (message == null)
                {
                    _logger.LogWarning("Ignored a shell message that is not valid JSON or too large");
                    continue;
                }
                
                switch (message.Type)
                {
                    case "input":
                        if (!string.IsNullOrEmpty(message.Data))
                            await shell.WriteInputAsync(message.Data, cancellationToken);
                        break;
                        
                    case "resize":
                        var size = ShellProtocol.ResizeTo(message);
                        if (size == null)
                            _logger.LogDebug("Ignored a resize without a valid size");
                        else if (!shell.Resize(size.Value.Cols, size.Value.Rows))
                            _logger.LogDebug("Resize to {Cols}x{Rows} not supported without a pseudo console", size.Value.Cols, size.Value.Rows);
                        break;
                        
                    case "stop":
                        _logger.LogInformation("Stop command received");
                        return;
                }
            }
        }
        catch (OperationCanceledException)
        {
            // Expected
        }
        catch (WebSocketException ex)
        {
            _logger.LogWarning("WebSocket error while reading input: {Message}", ex.Message);
        }
        catch (IOException ex)
        {
            _logger.LogInformation("Shell input closed: {Message}", ex.Message);   // the shell has ended
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error reading WebSocket input");
        }
    }
    
    private async Task SendOutputAsync(string output, CancellationToken cancellationToken)
    {
        if (_webSocket?.State != WebSocketState.Open) return;
        
        try
        {
            await SendWebSocketJsonAsync(new { type = "output", data = output }, cancellationToken);
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Failed to send output: {Message}", ex.Message);
        }
    }
    
    private async Task StopSession()
    {
        if (!_isSessionActive && _shellProcess == null && _webSocket == null)
        {
            return;
        }
        
        _logger.LogInformation("Stopping shell session...");
        _isSessionActive = false;
        
        // Cancel session token
        if (_sessionCts != null)
        {
            try { _sessionCts.Cancel(); } catch { }
            _sessionCts.Dispose();
            _sessionCts = null;
        }
        
        // End the shell and every process it started (pseudo console: its job object and conhost)
        if (_shellProcess != null)
        {
            try
            {
                _shellProcess.Dispose();
                _logger.LogDebug("Shell process ended");
            }
            catch (Exception ex)
            {
                _logger.LogWarning("Error ending shell process: {Message}", ex.Message);
            }
            _shellProcess = null;
        }
        
        // Close WebSocket
        if (_webSocket != null)
        {
            if (_webSocket.State == WebSocketState.Open)
            {
                try
                {
                    await _webSocket.CloseAsync(
                        WebSocketCloseStatus.NormalClosure,
                        "Session stopped",
                        CancellationToken.None);
                }
                catch { }
            }
            _webSocket.Dispose();
            _webSocket = null;
        }
        
        _logger.LogInformation("Shell session stopped - ready for new session");
    }
    
    private async Task SendWebSocketJsonAsync(object data, CancellationToken cancellationToken)
    {
        if (_webSocket?.State != WebSocketState.Open)
            return;
        
        var json = JsonSerializer.Serialize(data);
        var bytes = Encoding.UTF8.GetBytes(json);
        // output, ready and exit come from different tasks; a websocket takes one send at a time
        await _sendLock.WaitAsync(cancellationToken);
        try
        {
            var socket = _webSocket;
            if (socket?.State == WebSocketState.Open)
                await socket.SendAsync(bytes, WebSocketMessageType.Text, true, cancellationToken);
        }
        finally
        {
            _sendLock.Release();
        }
    }
}
