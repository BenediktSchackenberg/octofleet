using System;
using System.Net.Http;
using System.Net.Http.Json;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service.Screen;

/// <summary>
/// Background service that polls for screen sharing requests and streams frames via helper process.
/// Uses IPC to communicate with OctofleetScreenHelper running in user session.
/// </summary>
public class ScreenStreamService : BackgroundService
{
    private readonly ILogger<ScreenStreamService> _logger;
    private readonly ServiceConfig _config;
    private readonly HttpClient _httpClient;
    private readonly string _nodeId;
    private readonly ScreenHelperManager _helperManager;
    
    private ClientWebSocket? _webSocket;
    private ScreenIpcClient? _ipcClient;
    private CancellationTokenSource? _sessionCts;
    private bool _isStreaming;
    // one stop at a time: a lost connection, the helper and the session's end can all ask for it
    private readonly SemaphoreSlim _stopLock = new(1, 1);
    private static readonly TimeSpan StopStepTimeout = TimeSpan.FromSeconds(2);
    private static readonly TimeSpan HelperStartTimeout = TimeSpan.FromSeconds(60);
    
    private const int PollIntervalSeconds = 5;
    // how long the user has to allow screen sharing (the server keeps the session 90 s from the question on)
    private static readonly TimeSpan ConsentTimeout = TimeSpan.FromSeconds(60);
    private readonly ConnectionProblems _problems;
    
    public ScreenStreamService(ILogger<ScreenStreamService> logger, ServiceConfig config)
    {
        _logger = logger;
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromSeconds(10));
        _nodeId = Environment.MachineName.ToUpperInvariant();
        _problems = new ConnectionProblems(logger, "Screen session check");
        _helperManager = new ScreenHelperManager(logger);
    }
    
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("ScreenStreamService started for node {NodeId}", _nodeId);
        
        // Wait for inventory config
        while (!stoppingToken.IsCancellationRequested && !_config.IsInventoryConfigured)
        {
            await Task.Delay(1000, stoppingToken);
        }
        
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                if (!_isStreaming)
                {
                    // Poll for pending sessions
                    await CheckForPendingSession(stoppingToken);
                }
                
                // longer while the server is not reachable
                if (_isStreaming)
                    await Task.Delay(_problems.Delay(TimeSpan.FromSeconds(PollIntervalSeconds), TimeSpan.FromMinutes(1)), stoppingToken);
                else  // idle: at once when a session is requested (long-poll), else every 5 s (5 min while the long-poll works)
                    await AgentWake.WaitAsync("screen", _problems.Delay(AgentWake.Idle(TimeSpan.FromSeconds(PollIntervalSeconds)), TimeSpan.FromMinutes(1)), stoppingToken);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)  // also the HTTP client's timeout: logged, the loop goes on
            {
                _logger.LogError(ex, "Error in ScreenStreamService loop");
                await Task.Delay(5000, stoppingToken);
            }
        }
        
        await StopStreaming();
        _logger.LogInformation("ScreenStreamService stopped");
    }
    
    private async Task CheckForPendingSession(CancellationToken cancellationToken)
    {
        try
        {
            var url = $"{_config.InventoryApiUrl}/api/v1/screen/pending/{_nodeId}";
            var request = new HttpRequestMessage(HttpMethod.Get, url);
            request.Headers.Add("X-API-Key", _config.InventoryApiKey);
            var response = await _httpClient.SendAsync(request, cancellationToken);
            _problems.Success();
            
            if (!response.IsSuccessStatusCode)
                return;
            
            var json = await response.Content.ReadAsStringAsync(cancellationToken);
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            
            if (!root.GetProperty("pending").GetBoolean())
                return;
            
            var sessionId = root.GetProperty("session_id").GetString()!;
            var quality = root.GetProperty("quality").GetString() ?? "medium";
            var maxFps = root.GetProperty("max_fps").GetInt32();
            var monitorIndex = root.GetProperty("monitor_index").GetInt32();
            // the device notification policy (a newer server): consent required, the notice shown or not
            var policy = Notifications.NotificationPolicy.FromPayload(root);
            
            _logger.LogInformation("Screen session pending: {SessionId}, quality={Quality}, fps={Fps}", 
                sessionId, quality, maxFps);
            
            if (policy?.ScreenShareConsent == true && !await AskConsentAsync(sessionId, policy, cancellationToken))
                return;

            // who views the screen: the sharing card names them (a newer server)
            var viewer = root.TryGetProperty("viewer", out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

            // Start streaming
            await StartStreaming(sessionId, quality, maxFps, monitorIndex, cancellationToken,
                notice: policy?.ScreenShare.Show ?? true, noticeText: policy?.ScreenShare.Text, viewer: viewer);
        }
        catch (Exception ex)
        {
            // server not reachable, connection dropped, timeout: one short warning, not a stack trace
            if (!_problems.Report(ex, cancellationToken))
                _logger.LogError(ex, "Error checking for pending screen session");
        }
    }
    
    /// <summary>
    /// Consent required: asks the signed-on user (the notify helper's toast, Allow / Deny, 60 s) and tells the server
    /// - asking (the session waits for the answer), then allowed or declined (the server closes the session). True
    /// when the user allowed it. Nobody signed on, no answer, or a closed toast: declined - never shared unasked.
    /// </summary>
    private async Task<bool> AskConsentAsync(string sessionId, Notifications.NotificationPolicy policy, CancellationToken ct)
    {
        var coordinator = Notifications.RestartCoordinator.Current;
        await ReportConsentAsync(sessionId, "asking", null, ct);
        var (allow, user) = coordinator == null
            ? (false, null)
            : await coordinator.AskConsentAsync(policy.ScreenShare.Text, ConsentTimeout, ct);
        _logger.LogInformation("Screen session {SessionId}: {Answer} by {User}", sessionId,
            allow ? "allowed" : "not allowed", user ?? "nobody (no answer or no user signed on)");
        await ReportConsentAsync(sessionId, allow ? "allowed" : "declined", user, ct);
        return allow;
    }

    private async Task ReportConsentAsync(string sessionId, string state, string? user, CancellationToken ct)
    {
        try
        {
            var request = new HttpRequestMessage(HttpMethod.Post, $"{_config.InventoryApiUrl}/api/v1/screen/consent/{sessionId}")
            {
                Content = JsonContent.Create(new Dictionary<string, string?> { ["node_id"] = _nodeId, ["state"] = state, ["user"] = user }),
            };
            request.Headers.Add("X-API-Key", _config.InventoryApiKey);
            using var response = await _httpClient.SendAsync(request, ct);
            if (!response.IsSuccessStatusCode)
                _logger.LogWarning("Screen session {SessionId}: consent report {State} answered {Status}", sessionId, state, (int)response.StatusCode);
        }
        catch (Exception ex) when (!ct.IsCancellationRequested)
        {
            _logger.LogWarning("Screen session {SessionId}: consent report {State} not sent ({Error})", sessionId, state, ex.Message);
        }
    }

    private async Task StartStreaming(
        string sessionId, 
        string quality, 
        int maxFps, 
        int monitorIndex,
        CancellationToken cancellationToken,
        bool notice = true,
        string? noticeText = null,
        string? viewer = null)
    {
        if (_isStreaming)
        {
            _logger.LogWarning("Already streaming - ignoring new session request");
            return;
        }
        
        _isStreaming = true;
        _sessionCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var sessionToken = _sessionCts.Token;
        
        try
        {
            // Step 1: Ensure screen helper is running in user session
            _logger.LogInformation("Ensuring screen helper is running...");
            
            if (!await _helperManager.EnsureHelperRunningAsync(sessionToken))
            {
                _logger.LogError("Failed to start screen helper - screen sharing unavailable. " +
                    "This may happen if no user is logged in or the helper executable is missing.");
                _isStreaming = false;
                return;
            }
            
            // Step 2: Connect to helper via named pipe
            _ipcClient = new ScreenIpcClient(_logger);
            
            // Give helper time to start pipe server
            await Task.Delay(500, sessionToken);
            
            // Up to HelperStartTimeout: the first start of a new helper version unpacks its assemblies
            // (~160 MB) and Microsoft Defender scans them; that took longer than the 15 s waited before.
            var connected = false;
            var deadline = DateTime.UtcNow + HelperStartTimeout;
            for (int attempt = 1; !connected && DateTime.UtcNow < deadline; attempt++)
            {
                connected = await _ipcClient.ConnectAsync(2000, sessionToken);
                if (!connected)
                {
                    if (_helperManager.HelperExited)
                    {
                        _logger.LogError("The screen helper ended before it accepted the connection");
                        break;
                    }
                    _logger.LogDebug("IPC connect attempt {Attempt} failed, retrying...", attempt);
                    await Task.Delay(1000, sessionToken);
                }
            }
            
            if (!connected)
            {
                _logger.LogError("Failed to connect to screen helper via IPC");
                _isStreaming = false;
                return;
            }
            
            // Step 3: Connect WebSocket to backend
            var wsUrl = _config.InventoryApiUrl
                .Replace("http://", "ws://")
                .Replace("https://", "wss://");
            wsUrl += $"/api/v1/screen/ws/agent/{sessionId}?api_key={_config.InventoryApiKey}";
            
            _webSocket = new ClientWebSocket();
            await _webSocket.ConnectAsync(new Uri(wsUrl), sessionToken);
            
            _logger.LogInformation("Connected to screen session WebSocket: {SessionId}", sessionId);
            
            // Receive config
            var buffer = new byte[4096];
            var result = await _webSocket.ReceiveAsync(buffer, sessionToken);
            var configJson = Encoding.UTF8.GetString(buffer, 0, result.Count);
            _logger.LogDebug("Received config: {Config}", configJson);
            
            // Send ready
            await SendWebSocketJsonAsync(new { type = "ready" }, sessionToken);
            
            // Step 4: Tell helper to start capturing
            await _ipcClient.StartCaptureAsync(sessionId, quality, maxFps, monitorIndex, sessionToken, notice, noticeText, viewer);
            
            _logger.LogInformation("Screen sharing active - session {SessionId}", sessionId);

            // Keep reading the WebSocket for the whole session: only a running ReceiveAsync answers the
            // server's pings (else it closes the socket after its ping timeout), and the server's stop
            // arrives here. When it ends, the session ends.
            var sessionCts = _sessionCts;  // this session only: a late end must not cancel the next one
            _ = ScreenSessionLink.ReceiveUntilEndAsync(_webSocket, sessionToken).ContinueWith(t =>
            {
                if (sessionToken.IsCancellationRequested)
                    return;
                _logger.LogInformation("Screen session {SessionId} ended by the server ({Reason})", sessionId, t.Result);
                try { sessionCts.Cancel(); }
                catch (ObjectDisposedException) { }
            }, TaskScheduler.Default);
            
            // Step 5: Forward frames from helper to backend
            int consecutiveErrors = 0;
            const int maxConsecutiveErrors = 3;
            
            _ipcClient.OnFrame += async (frame) =>
            {
                if (consecutiveErrors >= maxConsecutiveErrors || sessionToken.IsCancellationRequested)
                {
                    return; // Already stopping, ignore further frames
                }
                
                try
                {
                    var base64 = Convert.ToBase64String(frame.Data);
                    await SendWebSocketJsonAsync(new
                    {
                        type = "frame",
                        data = base64,
                        width = frame.Width,
                        height = frame.Height
                    }, sessionToken);
                    consecutiveErrors = 0; // Reset on success
                }
                catch (Exception ex)
                {
                    consecutiveErrors++;
                    if (consecutiveErrors == 1)
                    {
                        _logger.LogWarning("Error forwarding frame to backend: {Message}", ex.Message);
                    }
                    if (consecutiveErrors >= maxConsecutiveErrors)
                    {
                        _logger.LogError("Too many frame errors ({Count}), stopping screen streaming", consecutiveErrors);
                        CancelSession();
                    }
                }
            };
            
            _ipcClient.OnDisconnected += () =>
            {
                _logger.LogWarning("Screen helper disconnected");
                CancelSession();
            };

            // Stop sharing on the device's sharing card: the server closes the session ("stopped_by_user", audited
            // like a decline), then the agent ends it here
            _ipcClient.OnStopRequested += user => _ = Task.Run(async () =>
            {
                await ReportConsentAsync(sessionId, "stopped", user, CancellationToken.None);
                CancelSession();
            });
            
            // Run receive loop until cancelled or disconnected
            await _ipcClient.RunReceiveLoopAsync(sessionToken);
        }
        catch (OperationCanceledException)
        {
            _logger.LogInformation("Screen streaming cancelled");
        }
        catch (WebSocketException ex)
        {
            _logger.LogWarning("WebSocket error: {Message}", ex.Message);
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error during screen streaming");
        }
        finally
        {
            await StopStreaming();
        }
    }
    
    /// <summary>Ends the running session; StartStreaming's finally then stops it once.</summary>
    private void CancelSession()
    {
        try { _sessionCts?.Cancel(); }
        catch (ObjectDisposedException) { }
    }

    private async Task StopStreaming()
    {
        await _stopLock.WaitAsync();
        try
        {
            await StopStreamingLocked();
        }
        finally
        {
            _stopLock.Release();
        }
    }

    private async Task StopStreamingLocked()
    {
        if (!_isStreaming && _ipcClient == null && _webSocket == null)
        {
            _logger.LogDebug("StopStreaming called but already stopped");
            return;
        }

        _logger.LogInformation("Stopping screen streaming...");
        _isStreaming = false;

        // Cancel the session token to stop all async operations
        if (_sessionCts != null)
        {
            CancelSession();
            _sessionCts.Dispose();
            _sessionCts = null;
        }

        // Tell the helper to stop, but never wait long: a helper blocked on writing frames nobody reads
        // would block this write too. Closing the pipe stops it either way.
        var ipcClient = _ipcClient;
        _ipcClient = null;
        if (ipcClient != null)
        {
            try
            {
                if (!await ScreenSessionLink.WithinAsync(ipcClient.StopCaptureAsync(), StopStepTimeout))
                    _logger.LogWarning("Screen helper did not take the stop in time - closing the pipe");
            }
            catch (Exception ex)
            {
                _logger.LogWarning("Could not send the screen helper stop: {Message}", ex.Message);
            }
            finally
            {
                ipcClient.Dispose();
            }
        }

        // Close the WebSocket; abort it when the close handshake does not finish in time
        var webSocket = _webSocket;
        _webSocket = null;
        if (webSocket != null)
        {
            try
            {
                if (webSocket.State == WebSocketState.Open)
                {
                    var close = webSocket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "Streaming stopped", CancellationToken.None);
                    if (!await ScreenSessionLink.WithinAsync(close, StopStepTimeout))
                        _logger.LogWarning("Screen WebSocket did not close in time - aborting it");
                }
            }
            catch (Exception ex)
            {
                _logger.LogWarning("Could not close the screen WebSocket: {Message}", ex.Message);
            }
            finally
            {
                webSocket.Abort();
                webSocket.Dispose();
            }
        }

        // The helper ends with its session once the pipe is closed. Wait for it, so that the next session
        // starts a new helper instead of picking up one on its way out; one that does not end in time (an
        // older helper, a capture stuck in Windows) is stopped.
        await StopHelperAsync(TimeSpan.FromSeconds(6));

        _logger.LogInformation("Screen streaming stopped - ready for new session");
    }

    private async Task StopHelperAsync(TimeSpan timeout)
    {
        var helpers = System.Diagnostics.Process.GetProcessesByName("OctofleetScreenHelper");
        try
        {
            using var cts = new CancellationTokenSource(timeout);
            foreach (var helper in helpers)
            {
                try { await helper.WaitForExitAsync(cts.Token); }
                catch (OperationCanceledException) { break; }
                catch (Exception) { }  // gone already, or no access
            }
            foreach (var helper in helpers)
            {
                try
                {
                    if (helper.HasExited) continue;
                    _logger.LogWarning("Screen helper (PID {Pid}) did not end with its session - stopping it", helper.Id);
                    helper.Kill();
                    helper.WaitForExit(3000);
                }
                catch (Exception ex)
                {
                    _logger.LogWarning("Could not stop the screen helper: {Message}", ex.Message);
                }
            }
        }
        finally
        {
            foreach (var helper in helpers)
                helper.Dispose();
        }
    }

    private async Task SendWebSocketJsonAsync(object data, CancellationToken cancellationToken)
    {
        if (_webSocket?.State != WebSocketState.Open)
            return;
        
        var json = JsonSerializer.Serialize(data);
        var bytes = Encoding.UTF8.GetBytes(json);
        await _webSocket.SendAsync(bytes, WebSocketMessageType.Text, true, cancellationToken);
    }
}
