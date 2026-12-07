using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;
using OctofleetAgent.Service.Inventory;

namespace OctofleetAgent.Service;

/// <summary>
/// Polls the Inventory API for pending jobs and executes them.
/// Runs as a background service parallel to the Gateway connection.
/// </summary>
public class JobPoller : BackgroundService
{
    private readonly ILogger<JobPoller> _logger;
    // Update search and installation log to Updates.log (logger names map to components, see LogComponents)
    private readonly ILogger _patchScanLogger;
    private readonly ILogger _patchInstallLogger;
    private readonly ServiceConfig _config;
    private readonly HttpClient _httpClient;
    private readonly ConnectionProblems _problems;
    // A timed-out job leaves Windows servicing running in the background. Do not start another
    // installation until that work and the follow-up search have finished.
    private readonly SemaphoreSlim _patchInstallGate = new(1, 1);
    
    // Polling settings
    private const int DefaultPollIntervalMs = 30000;  // 30 seconds
    private const int ErrorBackoffMs = 60000;         // 1 minute on error
    private const int MaxRetries = 3;                 // Retry failed jobs 3 times
    
    // E3-10: Exponential backoff tracking
    private int _consecutiveErrors = 0;
    private const int MaxBackoffMinutes = 15;

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        PropertyNameCaseInsensitive = true
    };

    public JobPoller(ILogger<JobPoller> logger, ILoggerFactory loggerFactory, ServiceConfig config)
    {
        _logger = logger;
        _patchScanLogger = loggerFactory.CreateLogger<PatchScanner>();
        _patchInstallLogger = loggerFactory.CreateLogger(typeof(PatchInstaller).FullName!);
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromSeconds(30));
        _problems = new ConnectionProblems(logger, "Job check");
        
        // Add API key header if configured
        if (!string.IsNullOrEmpty(config.InventoryApiKey))
        {
            _httpClient.DefaultRequestHeaders.Add("X-API-Key", config.InventoryApiKey);
        }
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("JobPoller starting...");

        // Wait for inventory config to be ready (not gateway - jobs use HTTP API)
        while (!stoppingToken.IsCancellationRequested)
        {
            var config = ServiceConfig.Load();
            
            if (!string.IsNullOrEmpty(config.InventoryApiUrl) && !string.IsNullOrEmpty(config.InventoryApiKey))
            {
                break;
            }
            
            _logger.LogDebug("Waiting for inventory configuration...");
            await Task.Delay(5000, stoppingToken);
        }

        // Get nodeId (same format as NodeWorker)
        var nodeId = $"win-{Environment.MachineName.ToLowerInvariant()}";
        _logger.LogInformation("JobPoller configured for node: {NodeId}", nodeId);

        // Main polling loop
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                var config = ServiceConfig.Load();
                var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
                
                if (string.IsNullOrEmpty(baseUrl))
                {
                    await Task.Delay(DefaultPollIntervalMs, stoppingToken);
                    continue;
                }

                // Poll for pending jobs
                var pendingJobs = await GetPendingJobsAsync(baseUrl, nodeId, stoppingToken);
                
                // E3-10: Reset backoff on successful poll
                _consecutiveErrors = 0;
                
                if (pendingJobs.Count > 0)
                {
                    _logger.LogInformation("Found {Count} pending jobs", pendingJobs.Count);
                    
                    foreach (var job in pendingJobs)
                    {
                        if (stoppingToken.IsCancellationRequested) break;
                        await ExecuteJobAsync(baseUrl, job, stoppingToken);
                    }
                }

                // at once when the long-poll says there is a job; else the interval (5 min while the long-poll works)
                await AgentWake.WaitAsync("jobs", AgentWake.Idle(TimeSpan.FromMilliseconds(DefaultPollIntervalMs)), stoppingToken);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)
            {
                // E3-10: Exponential backoff on errors
                _consecutiveErrors++;
                var backoffMinutes = Math.Min(Math.Pow(2, _consecutiveErrors - 1), MaxBackoffMinutes);
                var backoffMs = (int)(backoffMinutes * 60 * 1000);
                
                if (_problems.Report(ex, stoppingToken))
                    _logger.LogInformation("Job polling backs off for {Minutes} minute(s) (attempt {Attempt})", backoffMinutes, _consecutiveErrors);
                else
                    _logger.LogError(ex, "Job polling error (attempt {Attempt}), backing off for {Minutes} minute(s)...",
                        _consecutiveErrors, backoffMinutes);
                    
                await Task.Delay(backoffMs, stoppingToken);
            }
        }

        _logger.LogInformation("JobPoller stopped.");
    }

    private async Task<List<PendingJob>> GetPendingJobsAsync(string baseUrl, string nodeId, CancellationToken ct)
    {
        var url = $"{baseUrl}/api/v1/jobs/pending/{nodeId}";
        
        try
        {
            var response = await _httpClient.GetAsync(url, ct);
            ConsoleUI.LastJobPoll = DateTime.Now;
            _problems.Success();
            
            if (!response.IsSuccessStatusCode)
            {
                _logger.LogWarning("Failed to get pending jobs: {StatusCode}", response.StatusCode);
                return new List<PendingJob>();
            }

            var content = await response.Content.ReadAsStringAsync(ct);
            ConsoleUI.AddBytesReceived(System.Text.Encoding.UTF8.GetByteCount(content));
            var result = JsonSerializer.Deserialize<PendingJobsResponse>(content, JsonOptions);
            
            return result?.Jobs ?? new List<PendingJob>();
        }
        catch (HttpRequestException ex)
        {
            ConsoleUI.AddError();
            if (!_problems.Report(ex, ct))
                _logger.LogWarning("HTTP error getting pending jobs: {Message}", ex.Message);
            return new List<PendingJob>();
        }
    }

    private async Task ExecuteJobAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        // Mark job as started. A run cancelled after this agent fetched it is skipped: no result is sent,
        // so it stays cancelled (servers that keep a cancel answer "cancelled", older ones "running").
        if (await StartJobAsync(baseUrl, job.InstanceId, ct))
        {
            _logger.LogInformation("Job {InstanceId} ({JobName}) was cancelled before it started: skipped",
                job.InstanceId, job.JobName);
            return;
        }

        // logged after the answer, so a skipped run does not log "Executing"
        _logger.LogInformation("Executing job: {JobName} (instance: {InstanceId}, attempt: {Attempt}/{MaxAttempts})",
            job.JobName, job.InstanceId, job.Attempt, job.MaxAttempts);

        var result = new JobResult
        {
            InstanceId = job.InstanceId,
            StartedAt = DateTime.UtcNow
        };

        var stdout = new System.Text.StringBuilder();
        var stderr = new System.Text.StringBuilder();

        try
        {
            // E3-08: Execute Pre-Script if defined
            if (!string.IsNullOrWhiteSpace(job.PreScript))
            {
                _logger.LogInformation("Executing pre-script for job {InstanceId}", job.InstanceId);
                stdout.AppendLine("=== PRE-SCRIPT ===");
                
                var preResult = await ExecuteScriptContentAsync(job.PreScript, job.TimeoutSeconds / 4, ct);
                stdout.AppendLine(preResult.Stdout);
                stderr.AppendLine(preResult.Stderr);
                
                if (preResult.ExitCode != 0)
                {
                    _logger.LogWarning("Pre-script failed with exit code {ExitCode}", preResult.ExitCode);
                    result.ExitCode = preResult.ExitCode;
                    result.Success = false;
                    result.Stdout = stdout.ToString();
                    result.Stderr = $"Pre-script failed: {stderr}";
                    result.CompletedAt = DateTime.UtcNow;
                    await ReportJobResultAsync(baseUrl, result, ct);
                    return;
                }
            }

            // Execute main command
            stdout.AppendLine("=== MAIN COMMAND ===");
            var commandResult = await ExecuteCommandAsync(baseUrl, job.CommandType, job.CommandPayload, job.TimeoutSeconds, ct);
            
            result.ExitCode = commandResult.ExitCode;
            stdout.AppendLine(commandResult.Stdout);
            stderr.AppendLine(commandResult.Stderr);
            result.Success = commandResult.ExitCode == 0 || commandResult.ExitCode == 3010; // 3010 = reboot required

            // E3-08: Execute Post-Script if main command succeeded
            if (result.Success && !string.IsNullOrWhiteSpace(job.PostScript))
            {
                _logger.LogInformation("Executing post-script for job {InstanceId}", job.InstanceId);
                stdout.AppendLine("=== POST-SCRIPT ===");
                
                var postResult = await ExecuteScriptContentAsync(job.PostScript, job.TimeoutSeconds / 4, ct);
                stdout.AppendLine(postResult.Stdout);
                stderr.AppendLine(postResult.Stderr);
                
                if (postResult.ExitCode != 0)
                {
                    _logger.LogWarning("Post-script failed with exit code {ExitCode}, but main command succeeded", postResult.ExitCode);
                    // Post-script failure is logged but doesn't fail the job
                }
            }

            result.Stdout = stdout.ToString();
            result.Stderr = stderr.ToString();
            result.CompletedAt = DateTime.UtcNow;

            _logger.LogInformation("Job {InstanceId} completed with exit code: {ExitCode}", 
                job.InstanceId, result.ExitCode);

            // E3-09: Handle reboot if required
            if (job.RequiresReboot || commandResult.ExitCode == 3010)
            {
                _logger.LogInformation("Job requires reboot, scheduling in {Delay} seconds", job.RebootDelaySeconds);
                result.Stdout += $"\n=== REBOOT SCHEDULED in {job.RebootDelaySeconds}s ===";
                
                // Schedule reboot (non-blocking)
                _ = ScheduleRebootAsync(job.RebootDelaySeconds, ct);
            }
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Job {InstanceId} failed", job.InstanceId);
            
            result.Success = false;
            result.Stderr = ex.Message;
            result.ExitCode = -1;
            result.CompletedAt = DateTime.UtcNow;
        }

        // Report result back to API
        await ReportJobResultAsync(baseUrl, result, ct);
    }

    // E3-08: Helper for executing inline script content
    private async Task<CommandResult> ExecuteScriptContentAsync(string scriptContent, int timeoutSeconds, CancellationToken ct)
    {
        var psi = new ProcessStartInfo
        {
            FileName = "powershell.exe",
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true
        };
        
        psi.ArgumentList.Add("-NoProfile");
        psi.ArgumentList.Add("-NonInteractive");
        psi.ArgumentList.Add("-Command");
        psi.ArgumentList.Add(scriptContent);

        using var process = Process.Start(psi);
        if (process == null)
        {
            return new CommandResult { ExitCode = -1, Stderr = "Failed to start PowerShell" };
        }

        var timeout = TimeSpan.FromSeconds(timeoutSeconds > 0 ? timeoutSeconds : 60);
        using var timeoutCts = new CancellationTokenSource(timeout);
        using var linkedCts = CancellationTokenSource.CreateLinkedTokenSource(ct, timeoutCts.Token);

        try
        {
            var stdout = await process.StandardOutput.ReadToEndAsync(linkedCts.Token);
            var stderr = await process.StandardError.ReadToEndAsync(linkedCts.Token);
            await process.WaitForExitAsync(linkedCts.Token);

            return new CommandResult
            {
                ExitCode = process.ExitCode,
                Stdout = stdout,
                Stderr = stderr
            };
        }
        catch (OperationCanceledException)
        {
            try { process.Kill(); } catch { }
            return new CommandResult { ExitCode = -1, Stderr = "Script timed out" };
        }
    }

    // E3-09: Schedule system reboot
    private async Task ScheduleRebootAsync(int delaySeconds, CancellationToken ct)
    {
        try
        {
            // shutdown /r /t <seconds> /c "Octofleet scheduled reboot"
            var psi = new ProcessStartInfo
            {
                FileName = "shutdown.exe",
                UseShellExecute = false,
                CreateNoWindow = true
            };
            psi.ArgumentList.Add("/r");
            psi.ArgumentList.Add("/t");
            psi.ArgumentList.Add(delaySeconds.ToString());
            psi.ArgumentList.Add("/c");
            psi.ArgumentList.Add("Octofleet Agent: Scheduled reboot after job completion");

            using var process = Process.Start(psi);
            if (process != null)
            {
                await process.WaitForExitAsync(ct);
                _logger.LogInformation("Reboot scheduled, exit code: {ExitCode}", process.ExitCode);
            }
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Failed to schedule reboot");
        }
    }

    private async Task<CommandResult> ExecuteCommandAsync(string baseUrl, string commandType, string commandPayload, int timeoutSeconds, CancellationToken ct)
    {
        var result = new CommandResult();
        
        // Parse command payload
        JsonElement payload;
        try
        {
            payload = JsonDocument.Parse(commandPayload).RootElement;
        }
        catch
        {
            // Simple string command
            payload = JsonDocument.Parse($"{{\"command\": [\"{commandPayload}\"]}}").RootElement;
        }

        switch (commandType?.ToLowerInvariant())
        {
            case "script":
            case "command":
            case "powershell":
                return await ExecuteScriptAsync(payload, commandType, timeoutSeconds, ct);
                
            case "msi":
                return await ExecuteMsiAsync(payload, timeoutSeconds, ct);
            
            case "restart-agent":
                return await ExecuteRestartAgentAsync(ct);

            case "inventory":
                return await ExecuteInventoryPushAsync(timeoutSeconds);
            
            case "uninstall-agent":
                return await ExecuteUninstallAgentAsync(baseUrl, payload, ct);
            
            case "service_reconcile":
                return await ExecuteServiceReconcileAsync(payload, timeoutSeconds, ct);

            case "patch_install":
                return await ExecutePatchInstallAsync(payload, ct);

            case "patch_scan":
                return await ExecutePatchScanAsync(payload, ct);

            case "reboot":
                return ExecuteReboot(payload);
                
            default:
                // Default to script/command execution
                return await ExecuteScriptAsync(payload, "command", timeoutSeconds, ct);
        }
    }

    private async Task<CommandResult> ExecuteScriptAsync(JsonElement payload, string type, int timeoutSeconds, CancellationToken ct)
    {
        var command = new List<string>();
        
        // Parse command array
        if (payload.TryGetProperty("command", out var cmdProp))
        {
            if (cmdProp.ValueKind == JsonValueKind.Array)
            {
                foreach (var item in cmdProp.EnumerateArray())
                {
                    if (item.GetString() is string s)
                        command.Add(s);
                }
            }
            else if (cmdProp.ValueKind == JsonValueKind.String)
            {
                // Single command string - wrap in PowerShell
                var cmdString = cmdProp.GetString();
                command.Add("powershell.exe");
                command.Add("-NoProfile");
                command.Add("-NonInteractive");
                command.Add("-Command");
                command.Add(cmdString ?? "");
            }
        }

        // Check for script property (inline script content)
        if (command.Count == 0 && payload.TryGetProperty("script", out var scriptProp))
        {
            var script = scriptProp.GetString();
            command.Add("powershell.exe");
            command.Add("-NoProfile");
            command.Add("-NonInteractive");
            command.Add("-Command");
            command.Add(script ?? "");
        }

        if (command.Count == 0)
        {
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = "No command specified"
            };
        }

        // Force PowerShell wrapper for "powershell" type
        if (type == "powershell" && !command[0].Contains("powershell", StringComparison.OrdinalIgnoreCase))
        {
            var originalCmd = string.Join(" ", command);
            command.Clear();
            command.Add("powershell.exe");
            command.Add("-NoProfile");
            command.Add("-NonInteractive");
            command.Add("-Command");
            command.Add(originalCmd);
        }

        var psi = new ProcessStartInfo
        {
            FileName = command[0],
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true
        };

        for (int i = 1; i < command.Count; i++)
            psi.ArgumentList.Add(command[i]);

        using var process = Process.Start(psi);
        if (process == null)
        {
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = "Failed to start process"
            };
        }

        var timeout = TimeSpan.FromSeconds(timeoutSeconds > 0 ? timeoutSeconds : 300);
        using var timeoutCts = new CancellationTokenSource(timeout);
        using var linkedCts = CancellationTokenSource.CreateLinkedTokenSource(ct, timeoutCts.Token);

        try
        {
            var stdout = await process.StandardOutput.ReadToEndAsync(linkedCts.Token);
            var stderr = await process.StandardError.ReadToEndAsync(linkedCts.Token);
            await process.WaitForExitAsync(linkedCts.Token);

            return new CommandResult
            {
                ExitCode = process.ExitCode,
                Stdout = stdout,
                Stderr = stderr
            };
        }
        catch (OperationCanceledException) when (timeoutCts.IsCancellationRequested)
        {
            try { process.Kill(); } catch { }
            
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = $"Process timed out after {timeout.TotalSeconds}s"
            };
        }
    }

    private async Task<CommandResult> ExecuteMsiAsync(JsonElement payload, int timeoutSeconds, CancellationToken ct)
    {
        // Extract MSI parameters
        string? msiPath = null;
        string? productCode = null;
        bool uninstall = false;
        var additionalArgs = new List<string>();

        if (payload.TryGetProperty("path", out var pathProp))
            msiPath = pathProp.GetString();
            
        if (payload.TryGetProperty("productCode", out var pcProp))
            productCode = pcProp.GetString();
            
        if (payload.TryGetProperty("uninstall", out var uninstallProp))
            uninstall = uninstallProp.GetBoolean();
            
        if (payload.TryGetProperty("args", out var argsProp) && argsProp.ValueKind == JsonValueKind.Array)
        {
            foreach (var arg in argsProp.EnumerateArray())
            {
                if (arg.GetString() is string s)
                    additionalArgs.Add(s);
            }
        }

        // Build msiexec command
        var args = new List<string>();
        
        if (uninstall)
        {
            args.Add("/x");
            args.Add(productCode ?? msiPath ?? "");
        }
        else
        {
            args.Add("/i");
            args.Add(msiPath ?? "");
        }
        
        // Always quiet + no restart
        args.Add("/qn");
        args.Add("/norestart");
        args.AddRange(additionalArgs);

        var psi = new ProcessStartInfo
        {
            FileName = "msiexec.exe",
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true
        };

        foreach (var arg in args)
            psi.ArgumentList.Add(arg);

        _logger.LogInformation("Executing MSI: msiexec {Args}", string.Join(" ", args));

        using var process = Process.Start(psi);
        if (process == null)
        {
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = "Failed to start msiexec"
            };
        }

        var timeout = TimeSpan.FromSeconds(timeoutSeconds > 0 ? timeoutSeconds : 600); // 10 min default for MSI
        using var timeoutCts = new CancellationTokenSource(timeout);
        using var linkedCts = CancellationTokenSource.CreateLinkedTokenSource(ct, timeoutCts.Token);

        try
        {
            var stdout = await process.StandardOutput.ReadToEndAsync(linkedCts.Token);
            var stderr = await process.StandardError.ReadToEndAsync(linkedCts.Token);
            await process.WaitForExitAsync(linkedCts.Token);

            return new CommandResult
            {
                ExitCode = process.ExitCode,
                Stdout = stdout,
                Stderr = stderr
            };
        }
        catch (OperationCanceledException) when (timeoutCts.IsCancellationRequested)
        {
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = $"MSI installation timed out after {timeout.TotalSeconds}s"
            };
        }
    }

    /// <summary>
    /// Restarts the Octofleet Agent service by spawning an external process
    /// that will restart the service after this process exits.
    /// </summary>
    /// <summary>
    /// Collect and push the full inventory now (the node page's "Collect inventory"), instead of
    /// waiting for the next scheduled push. Before, the job fell through to script execution and
    /// failed with "No command specified".
    /// </summary>
    private async Task<CommandResult> ExecuteInventoryPushAsync(int timeoutSeconds)
    {
        _logger.LogInformation("Inventory push requested by a job");
        // Jobs run one after another: a collection that hangs (e.g. a WMI provider or PowerShell
        // call that never returns) must not block the job loop - including the restart-agent job
        // that would fix it. After the job's timeout the job fails; the collection itself cannot be
        // cancelled and finishes (or not) in the background.
        var limit = TimeSpan.FromSeconds(timeoutSeconds > 0 ? timeoutSeconds : 300);
        var push = InventoryPusher.CollectAndPushAllAsync(_config);
        if (await Task.WhenAny(push, Task.Delay(limit)) != push)
        {
            _ = push.ContinueWith(t => _logger.LogWarning(t.Exception, "Inventory push of a timed-out job ended late"),
                TaskContinuationOptions.OnlyOnFaulted);
            _logger.LogWarning("Inventory push did not finish within {Seconds} s", limit.TotalSeconds);
            return new CommandResult
            {
                ExitCode = 1,
                Stderr = $"Inventory collection did not finish within {limit.TotalSeconds:0} s " +
                         "(a WMI query or PowerShell call may hang on this machine)",
            };
        }
        var result = await push;
        return new CommandResult
        {
            ExitCode = result.Success ? 0 : 1,
            Stdout = result.Success ? result.Summary : "",
            Stderr = result.Success ? "" : result.Summary,
        };
    }

    /// <summary>
    /// The console's reboot job (see <see cref="RebootRequest"/>): shutdown.exe schedules the restart,
    /// so it survives an agent restart and Windows warns the logged-on users. A reboot that is already
    /// scheduled (e.g. after an update installation) is replaced by this one.
    /// </summary>
    private CommandResult ExecuteReboot(JsonElement payload)
    {
        var request = RebootRequest.Parse(payload, DateTimeOffset.UtcNow, out var error);
        if (request == null)
            return new CommandResult { ExitCode = 1, Stderr = error ?? "Invalid reboot request" };

        var output = new List<string>();
        if (!request.Cancel)
        {
            var users = LoggedOnUsers.Get();
            if (users is { Count: > 0 })
                output.Add("Logged-on users: " + string.Join(", ", users.Select(u => u.session == null ? u.user : $"{u.user} ({u.session})")));
        }

        ProcessRunner.Result? Shutdown(IEnumerable<string> args)
        {
            var psi = new ProcessStartInfo("shutdown.exe");
            foreach (var arg in args) psi.ArgumentList.Add(arg);
            return ProcessRunner.Run(psi, TimeSpan.FromSeconds(30));
        }

        try
        {
            var result = Shutdown(request.ShutdownArguments());
            if (request.Cancel)
            {
                // 1116: no shutdown was in progress - nothing to withdraw
                var ok = result is { ExitCode: 0 or 1116 };
                _logger.LogInformation("Reboot cancel requested by a job: exit code {ExitCode}", result?.ExitCode);
                return new CommandResult
                {
                    ExitCode = ok ? 0 : 1,
                    Stdout = result?.ExitCode == 1116 ? "No reboot was scheduled" : ok ? "Reboot cancelled" : "",
                    Stderr = ok ? "" : $"Cancelling the reboot failed (exit code {result?.ExitCode}): {result?.Stderr.Trim()}",
                };
            }
            if (result?.ExitCode == RebootRequest.AlreadyScheduled)
            {
                Shutdown(new[] { "/a" });
                output.Add("Replaced the reboot that was already scheduled");
                result = Shutdown(request.ShutdownArguments());
            }
            if (result is not { ExitCode: 0 })
            {
                _logger.LogWarning("Scheduling the reboot failed: exit code {ExitCode}", result?.ExitCode);
                return new CommandResult
                {
                    ExitCode = 1,
                    Stdout = string.Join("\n", output),
                    Stderr = $"Scheduling the reboot failed (exit code {result?.ExitCode}): {result?.Stderr.Trim()}",
                };
            }
            var at = DateTimeOffset.UtcNow.AddSeconds(request.DelaySeconds);
            _logger.LogInformation("Reboot scheduled by a job for {At:u} (in {Seconds} s)", at, request.DelaySeconds);
            output.Add($"Reboot scheduled for {at:yyyy-MM-dd HH:mm} UTC (in {Math.Max(1, (request.DelaySeconds + 59) / 60)} min)");
            return new CommandResult { ExitCode = 0, Stdout = string.Join("\n", output) };
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "Reboot job failed");
            return new CommandResult { ExitCode = 1, Stdout = string.Join("\n", output), Stderr = ex.Message };
        }
    }

    private async Task<CommandResult> ExecuteRestartAgentAsync(CancellationToken ct)
    {
        _logger.LogInformation("Agent restart requested - spawning restart script...");
        
        // The service that runs this executable: older installs registered it as
        // "Octofleet Agent", new installs as OctofleetNodeAgent
        var exePath = (Environment.ProcessPath ?? "").Replace("'", "''");
        
        // Create a PowerShell script that will restart the service
        // The script runs in the background and waits for the service to stop before restarting
        var restartScript = $@"
Start-Sleep -Seconds 2
$exe = '{exePath}'
$name = 'OctofleetNodeAgent'
foreach ($s in Get-CimInstance Win32_Service -ErrorAction SilentlyContinue) {{
    $path = ""$($s.PathName)"".Trim()
    if ($path.StartsWith('""')) {{
        $end = $path.IndexOf('""', 1)
        if ($end -gt 0) {{ $path = $path.Substring(1, $end - 1) }}
    }}
    if ($path -ieq $exe) {{ $name = $s.Name; break }}
}}
$svc = Get-Service -Name $name -ErrorAction SilentlyContinue
if ($svc) {{
    Stop-Service -Name $name -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    Start-Service -Name $name -ErrorAction SilentlyContinue
}}
";
        
        // Write script to temp file
        var scriptPath = Path.Combine(Path.GetTempPath(), $"octofleet-restart-{Guid.NewGuid():N}.ps1");
        await File.WriteAllTextAsync(scriptPath, restartScript, ct);
        
        // Start the script detached (it will outlive this process)
        var psi = new ProcessStartInfo
        {
            FileName = "powershell.exe",
            Arguments = $"-ExecutionPolicy Bypass -WindowStyle Hidden -File \"{scriptPath}\"",
            UseShellExecute = true,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden
        };
        
        try
        {
            Process.Start(psi);
            _logger.LogInformation("Restart script spawned. Agent will restart in ~5 seconds.");
            
            // Give script time to start, then signal success
            await Task.Delay(500, ct);
            
            return new CommandResult
            {
                ExitCode = 0,
                Stdout = "Agent restart initiated. Service will restart in approximately 5 seconds."
            };
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Failed to spawn restart script");
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = $"Failed to initiate restart: {ex.Message}"
            };
        }
    }

    /// <summary>
    /// Removes the agent from this machine (#160): starts the embedded Uninstall-OctofleetAgent.ps1
    /// detached with a delay, so this job can still report its result before the service stops.
    /// </summary>
    private async Task<CommandResult> ExecuteUninstallAgentAsync(string baseUrl, JsonElement payload, CancellationToken ct)
    {
        var delaySeconds = 10;
        if (payload.ValueKind == JsonValueKind.Object && payload.TryGetProperty("delaySeconds", out var delayProp)
            && delayProp.TryGetInt32(out var requested) && requested is >= 5 and <= 300)
        {
            delaySeconds = requested;
        }

        _logger.LogWarning("Agent uninstall requested - removing the agent in {Delay} seconds", delaySeconds);
        try
        {
            if (payload.ValueKind != JsonValueKind.Object ||
                !payload.TryGetProperty("confirmationNodeId", out var nodeProp) ||
                !Guid.TryParse(nodeProp.GetString(), out var nodeUuid) ||
                !payload.TryGetProperty("confirmationToken", out var tokenProp) ||
                string.IsNullOrWhiteSpace(tokenProp.GetString()))
            {
                throw new InvalidOperationException("Uninstall confirmation data is missing");
            }
            var confirmationToken = tokenProp.GetString()!;
            await using var resource = typeof(JobPoller).Assembly.GetManifestResourceStream("Uninstall-OctofleetAgent.ps1")
                ?? throw new InvalidOperationException("Uninstall script is missing from the agent build");
            var tempDir = Path.GetTempPath();
            var scriptPath = Path.Combine(tempDir, $"octofleet-uninstall-{Guid.NewGuid():N}.ps1");
            await using (var file = File.Create(scriptPath))
            {
                await resource.CopyToAsync(file, ct);
            }

            var installPath = Path.GetDirectoryName(Environment.ProcessPath) ?? @"C:\Program Files\Octofleet";
            var logFile = Path.Combine(tempDir, "octofleet-uninstall.log");
            var psi = new ProcessStartInfo
            {
                FileName = "powershell.exe",
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };
            foreach (var arg in new[] { "-NoProfile", "-ExecutionPolicy", "Bypass", "-NonInteractive",
                                       "-File", scriptPath, "-InstallPath", installPath,
                                       "-DelaySeconds", delaySeconds.ToString(), "-LogFile", logFile })
            {
                psi.ArgumentList.Add(arg);
            }
            psi.Environment["OCTOFLEET_REMOVAL_URL"] = $"{baseUrl}/api/v1/nodes/{nodeUuid:D}/uninstall/complete";
            psi.Environment["OCTOFLEET_REMOVAL_TOKEN"] = confirmationToken;
            psi.Environment["OCTOFLEET_REMOVAL_API_KEY"] = ServiceConfig.Load().InventoryApiKey
                ?? throw new InvalidOperationException("Agent API key is missing");
            _ = Process.Start(psi) ?? throw new InvalidOperationException("Could not start uninstall process");

            return new CommandResult
            {
                ExitCode = 0,
                Stdout = $"Agent uninstall started; the agent will be removed in {delaySeconds} seconds (log: {logFile})."
            };
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Failed to start the agent uninstall");
            return new CommandResult { ExitCode = -1, Stderr = $"Failed to start the agent uninstall: {ex.Message}" };
        }
    }

    /// <summary>Tells the server the run starts; true when the server answers that it was cancelled
    /// (see <see cref="JobStartAnswer"/>). An error or no answer runs the job, as before.</summary>
    private async Task<bool> StartJobAsync(string baseUrl, string instanceId, CancellationToken ct)
    {
        var url = $"{baseUrl}/api/v1/jobs/instances/{instanceId}/start";
        
        try
        {
            var response = await _httpClient.PostAsync(url, null, ct);
            
            if (!response.IsSuccessStatusCode)
            {
                _logger.LogWarning("Failed to update job status (start): {StatusCode}", response.StatusCode);
                return false;
            }
            return JobStartAnswer.IsCancelled(await response.Content.ReadAsStringAsync(ct));
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Error updating job status (start): {Message}", ex.Message);
            return false;
        }
    }

    private async Task ReportJobResultAsync(string baseUrl, JobResult result, CancellationToken ct)
    {
        var url = $"{baseUrl}/api/v1/jobs/instances/{result.InstanceId}/result";
        
        try
        {
            var payload = new
            {
                success = result.Success,
                exitCode = result.ExitCode,
                stdout = result.Stdout ?? "",
                stderr = result.Stderr ?? "",
                startedAt = result.StartedAt?.ToString("o"),
                completedAt = result.CompletedAt?.ToString("o")
            };

            var response = await _httpClient.PostAsJsonAsync(url, payload, JsonOptions, ct);
            
            if (!response.IsSuccessStatusCode)
            {
                _logger.LogWarning("Failed to report job result: {StatusCode}", response.StatusCode);
            }
            else
            {
                _logger.LogInformation("Job result reported: {InstanceId} (success: {Success})", 
                    result.InstanceId, result.Success);
            }
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error reporting job result for {InstanceId}", result.InstanceId);
        }
    }

    /// <summary>
    /// Execute service reconciliation: install packages, deploy configs, start services
    /// </summary>
    private async Task<CommandResult> ExecuteServiceReconcileAsync(JsonElement payload, int timeoutSeconds, CancellationToken ct)
    {
        var output = new System.Text.StringBuilder();
        var errors = new System.Text.StringBuilder();
        var exitCode = 0;

        try
        {
            var serviceName = payload.TryGetProperty("serviceName", out var sn) ? sn.GetString() : "unknown";
            var role = payload.TryGetProperty("role", out var r) ? r.GetString() : "default";
            
            output.AppendLine($"=== Reconciling Service: {serviceName} (role: {role}) ===");
            output.AppendLine();

            // Step 1: Install packages
            if (payload.TryGetProperty("packages", out var packages))
            {
                output.AppendLine("--- Step 1: Installing packages ---");
                
                // Check for windows-specific packages
                string[]? pkgList = null;
                if (packages.TryGetProperty("windows", out var winPkgs))
                {
                    pkgList = winPkgs.EnumerateArray().Select(p => p.GetString() ?? "").ToArray();
                }
                else if (packages.ValueKind == JsonValueKind.Array)
                {
                    pkgList = packages.EnumerateArray().Select(p => p.GetString() ?? "").ToArray();
                }

                if (pkgList != null)
                {
                    foreach (var pkg in pkgList.Where(p => !string.IsNullOrEmpty(p)))
                    {
                        output.AppendLine($"Installing: {pkg}");
                        
                        // Try chocolatey first, then winget
                        var chocoResult = await RunProcessAsync("choco", $"install {pkg} -y --no-progress", timeoutSeconds, ct);
                        
                        if (chocoResult.ExitCode == 0)
                        {
                            output.AppendLine($"Installed via choco: {pkg}");
                        }
                        else
                        {
                            // Fallback to winget
                            var wingetResult = await RunProcessAsync("winget", $"install --id {pkg} --silent --accept-package-agreements --accept-source-agreements", timeoutSeconds, ct);
                            
                            if (wingetResult.ExitCode == 0)
                            {
                                output.AppendLine($"Installed via winget: {pkg}");
                            }
                            else
                            {
                                output.AppendLine($"Warning: Could not install {pkg}");
                                errors.AppendLine($"Package install failed: {pkg}");
                            }
                        }
                    }
                }
                output.AppendLine();
            }

            // Step 2: Apply configuration files
            if (payload.TryGetProperty("configFiles", out var configFiles) && configFiles.ValueKind == JsonValueKind.Array)
            {
                output.AppendLine("--- Step 2: Applying configuration ---");
                
                foreach (var configFile in configFiles.EnumerateArray())
                {
                    var path = configFile.TryGetProperty("path", out var p) ? p.GetString() : null;
                    var content = configFile.TryGetProperty("content", out var c) ? c.GetString() : null;
                    
                    if (!string.IsNullOrEmpty(path) && !string.IsNullOrEmpty(content))
                    {
                        // Render template variables
                        if (payload.TryGetProperty("configValues", out var configValues))
                        {
                            content = RenderTemplate(content, configValues);
                            path = RenderTemplate(path, configValues);
                        }
                        
                        output.AppendLine($"Writing config: {path}");
                        
                        try
                        {
                            var dir = Path.GetDirectoryName(path);
                            if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
                            {
                                Directory.CreateDirectory(dir);
                            }
                            await File.WriteAllTextAsync(path, content, ct);
                            output.AppendLine($"Config written: {path}");
                        }
                        catch (Exception ex)
                        {
                            errors.AppendLine($"Failed to write config {path}: {ex.Message}");
                            exitCode = 1;
                        }
                    }
                }
                output.AppendLine();
            }

            // Step 3: Start/Enable service
            if (payload.TryGetProperty("services", out var services))
            {
                output.AppendLine("--- Step 3: Starting service ---");
                
                var winService = services.TryGetProperty("windows", out var ws) ? ws.GetString() : null;
                
                if (!string.IsNullOrEmpty(winService))
                {
                    // Try to start Windows service
                    var startResult = await RunProcessAsync("powershell", $"-Command \"Start-Service -Name '{winService}' -ErrorAction SilentlyContinue; Set-Service -Name '{winService}' -StartupType Automatic -ErrorAction SilentlyContinue\"", 60, ct);
                    
                    if (startResult.ExitCode == 0)
                    {
                        output.AppendLine($"{winService} service started and enabled");
                    }
                    else
                    {
                        output.AppendLine($"Note: Service {winService} may need manual configuration");
                    }
                }
                output.AppendLine();
            }

            // Step 4: Health check
            if (payload.TryGetProperty("healthCheck", out var healthCheck))
            {
                output.AppendLine("--- Step 4: Health check ---");
                
                var checkType = healthCheck.TryGetProperty("type", out var t) ? t.GetString() : "http";
                var port = healthCheck.TryGetProperty("port", out var pt) ? pt.GetString() ?? "80" : "80";
                var path = healthCheck.TryGetProperty("path", out var pa) ? pa.GetString() ?? "/" : "/";
                var expectedStatus = healthCheck.TryGetProperty("expectedStatus", out var es) ? es.GetInt32() : 200;
                
                // Render port if it's a template
                if (payload.TryGetProperty("configValues", out var cv))
                {
                    port = RenderTemplate(port, cv);
                }
                
                if (checkType == "http")
                {
                    try
                    {
                        using var client = AgentHttp.Create(TimeSpan.FromSeconds(10));
                        var response = await client.GetAsync($"http://localhost:{port}{path}", ct);
                        
                        if ((int)response.StatusCode == expectedStatus)
                        {
                            output.AppendLine($"Health: healthy (HTTP {(int)response.StatusCode})");
                        }
                        else
                        {
                            output.AppendLine($"Health: unhealthy (HTTP {(int)response.StatusCode}, expected {expectedStatus})");
                        }
                    }
                    catch (Exception ex)
                    {
                        output.AppendLine($"Health: unreachable ({ex.Message})");
                    }
                }
            }

            output.AppendLine();
            output.AppendLine("=== Reconciliation complete ===");
        }
        catch (Exception ex)
        {
            errors.AppendLine($"Reconciliation error: {ex.Message}");
            exitCode = 1;
        }

        return new CommandResult
        {
            ExitCode = exitCode,
            Stdout = output.ToString(),
            Stderr = errors.ToString()
        };
    }

    /// <summary>
    /// Simple template rendering for {{key}} placeholders
    /// </summary>
    private string RenderTemplate(string template, JsonElement values)
    {
        var result = template;
        
        if (values.ValueKind == JsonValueKind.Object)
        {
            foreach (var prop in values.EnumerateObject())
            {
                result = result.Replace($"{{{{{prop.Name}}}}}", prop.Value.ToString());
                result = result.Replace($"{{{{{prop.Name}|default:", $"{{{{{prop.Name}|default:"); // Keep defaults
            }
        }
        
        // Handle defaults: {{key|default:value}}
        var defaultPattern = new System.Text.RegularExpressions.Regex(@"\{\{(\w+)\|default:([^}]+)\}\}");
        result = defaultPattern.Replace(result, m => m.Groups[2].Value);
        
        return result;
    }

    /// <summary>
    /// Execute a patch_install job via WUA COM API.
    /// </summary>
    /// <summary>
    /// Trigger an on-demand Windows Update scan and submit results to backend.
    /// </summary>
    private async Task<CommandResult> ExecutePatchScanAsync(JsonElement payload, CancellationToken ct)
    {
        try
        {
            // "Include drivers this time" (one node, by hand): this search lists drivers although a policy
            // or the node's setting excludes them - never past a blocked online access (UpdateSearchPolicy)
            bool includeDrivers = IncludeDrivers(payload);
            _logger.LogInformation("On-demand patch scan triggered via job{Drivers}", includeDrivers ? " (drivers included this time)" : "");
            var scanner = new PatchScanner(_patchScanLogger, _config);
            await scanner.RunOnDemandScanAsync(ct, includeDrivers);
            return new CommandResult { ExitCode = 0, Stdout = "Patch scan completed and results submitted." };
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "On-demand patch scan failed");
            return new CommandResult { ExitCode = 1, Stdout = $"Patch scan failed: {ex.Message}" };
        }
    }

    /// <summary>A patch_scan / patch_install payload's "include_drivers": true</summary>
    private static bool IncludeDrivers(JsonElement payload) =>
        payload.ValueKind == JsonValueKind.Object && payload.TryGetProperty("include_drivers", out var v) && v.ValueKind == JsonValueKind.True;

    private async Task<CommandResult> ExecutePatchInstallAsync(JsonElement payload, CancellationToken ct)
    {
        var kbIds = new List<string>();
        string rebootPolicy = "no_reboot";
        string? rebootScheduleTime = null;

        if (payload.TryGetProperty("kb_ids", out var kbArr) && kbArr.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in kbArr.EnumerateArray())
                if (item.GetString() is string s) kbIds.Add(s);
        }

        if (payload.TryGetProperty("reboot_policy", out var rp))
            rebootPolicy = rp.GetString() ?? "no_reboot";

        if (payload.TryGetProperty("reboot_schedule_time", out var rst))
            rebootScheduleTime = rst.GetString();

        // The page's list was older than 6 h: search first (the fresh list goes to the server), then install
        bool searchFirst = payload.TryGetProperty("search_first", out var sf) && sf.ValueKind == JsonValueKind.True;
        // UpdateID per KB as the server knows it from the last search: finds an update a newer one replaced
        var updateIds = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (payload.TryGetProperty("update_ids", out var ids) && ids.ValueKind == JsonValueKind.Object)
            foreach (var p in ids.EnumerateObject())
                if (p.Value.ValueKind == JsonValueKind.String && p.Value.GetString() is string id && id.Length > 0)
                    updateIds[p.Name] = id;

        bool includeDrivers = IncludeDrivers(payload);
        if (kbIds.Count == 0 && payload.TryGetProperty("skipped", out var skippedInfo) && skippedInfo.ValueKind == JsonValueKind.Object)
        {
            // The server left every update of this installation out for this node (drivers excluded by
            // the node's setting, superseded updates): nothing to do, not an error
            return new CommandResult { ExitCode = 0, Stdout = $"Nothing to install on this node: {skippedInfo.GetRawText()}" };
        }
        if (kbIds.Count == 0)
        {
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = "No kb_ids specified in patch_install payload"
            };
        }

        // Time limit: the payload's timeout, else PatchInstaller.InstallTimeout (30 min). An installation
        // that takes longer is NOT stopped - killing TrustedInstaller/TiWorker can corrupt the component
        // store. The job reports it as still running (with the servicing processes) and frees the job
        // loop; the installation finishes in the background, then the reboot policy, search and
        // inventory follow as usual.
        var limit = payload.TryGetProperty("timeout", out var to) && to.TryGetInt32(out var seconds) && seconds > 0
            ? TimeSpan.FromSeconds(seconds) : PatchInstaller.InstallTimeout;
        if (!await _patchInstallGate.WaitAsync(0, ct))
            return new CommandResult { ExitCode = 1, Stderr = "Another patch installation is still running on this node." };
        var install = Task.Run(async () =>
        {
            try
            {
                string? searchBefore = null;
                if (searchFirst)
                {
                    try
                    {
                        await new PatchScanner(_patchScanLogger, _config).RunOnDemandScanAsync(CancellationToken.None, includeDrivers);
                        searchBefore = "succeeded";
                    }
                    catch (Exception ex)
                    {
                        // The installation searches again itself; a failed report of the list does not stop it
                        _logger.LogWarning("Update search before the installation failed: {Error}", ex.Message);
                        searchBefore = $"failed: {ex.Message}";
                    }
                }
                var r = await PatchInstaller.InstallPatchesAsync(kbIds, rebootPolicy, rebootScheduleTime, _patchInstallLogger,
                    CancellationToken.None, updateIds, includeDrivers);
                r.SearchBefore = searchBefore;

                // Keep the guard until the follow-up search has refreshed the update list.
                try
                {
                    await new PatchScanner(_patchScanLogger, _config).RunOnDemandScanAsync(CancellationToken.None);
                    r.SearchAfter = "succeeded";
                }
                catch (Exception ex)
                {
                    _logger.LogWarning(ex, "Update search after the installation failed");
                    r.SearchAfter = $"failed: {ex.Message}";
                }
                _ = Task.Run(async () =>
                {
                    try { await InventoryPusher.CollectAndPushAllAsync(_config); }
                    catch (Exception ex) { _logger.LogWarning(ex, "Inventory push after the installation failed"); }
                });
                return r;
            }
            finally
            {
                _patchInstallGate.Release();
            }
        });

        try
        {
            if (await Task.WhenAny(install, Task.Delay(limit, ct)) != install)
            {
                _ = install.ContinueWith(t => _logger.LogInformation(
                    "Patch installation finished after the job's time limit: {Result}",
                    t.IsCompletedSuccessfully ? t.Result.ToJson() : t.Exception?.GetBaseException().Message));
                var running = ServicingProcesses();
                _logger.LogWarning("Patch installation still running after {Minutes} min; servicing processes: {Processes}",
                    (int)limit.TotalMinutes, running);
                return new CommandResult
                {
                    ExitCode = 1,
                    Stderr = $"The installation is still running after {(int)limit.TotalMinutes} min and was not interrupted " +
                             $"(servicing processes: {running}). It finishes in the background; the update search " +
                             "afterwards shows the result."
                };
            }
            var result = await install;

            return new CommandResult
            {
                ExitCode = result.Success ? 0 : 1,
                Stdout = result.ToJson(),
                Stderr = result.ErrorMessage ?? ""
            };
        }
        catch (Exception ex)
        {
            return new CommandResult
            {
                ExitCode = -1,
                Stderr = $"PatchInstaller exception: {ex.Message}"
            };
        }
    }

    /// <summary>
    /// The Windows servicing processes that are running (TrustedInstaller, TiWorker, dism, dismhost),
    /// with PID and runtime - reported when an installation takes longer than its time limit. They are
    /// never stopped: that can corrupt the component store.
    /// </summary>
    private static string ServicingProcesses()
    {
        var parts = new List<string>();
        foreach (var name in new[] { "TrustedInstaller", "TiWorker", "dismhost", "dism" })
        {
            foreach (var p in Process.GetProcessesByName(name))
            {
                using (p)
                {
                    try { parts.Add($"{name} (PID {p.Id}, {(int)(DateTime.Now - p.StartTime).TotalMinutes} min)"); }
                    catch { parts.Add($"{name} (PID {p.Id})"); }
                }
            }
        }
        return parts.Count > 0 ? string.Join(", ", parts) : "none";
    }

    /// <summary>
    /// Run a process and capture output
    /// </summary>
    private async Task<CommandResult> RunProcessAsync(string fileName, string arguments, int timeoutSeconds, CancellationToken ct)
    {
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = fileName,
                Arguments = arguments,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true
            };

            using var process = Process.Start(psi);
            if (process == null)
            {
                return new CommandResult { ExitCode = -1, Stderr = $"Failed to start {fileName}" };
            }

            using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            cts.CancelAfter(TimeSpan.FromSeconds(timeoutSeconds));

            var stdout = await process.StandardOutput.ReadToEndAsync(cts.Token);
            var stderr = await process.StandardError.ReadToEndAsync(cts.Token);
            
            await process.WaitForExitAsync(cts.Token);

            return new CommandResult
            {
                ExitCode = process.ExitCode,
                Stdout = stdout,
                Stderr = stderr
            };
        }
        catch (Exception ex)
        {
            return new CommandResult { ExitCode = -1, Stderr = ex.Message };
        }
    }
}

#region DTOs

public class PendingJobsResponse
{
    public List<PendingJob> Jobs { get; set; } = new();
    public int Count { get; set; }
}

public class PendingJob
{
    public string InstanceId { get; set; } = "";
    public string JobId { get; set; } = "";
    public string JobName { get; set; } = "";
    public string CommandType { get; set; } = "command";
    public string CommandPayload { get; set; } = "{}";
    public int TimeoutSeconds { get; set; } = 300;
    public int Attempt { get; set; } = 1;
    public int MaxAttempts { get; set; } = 3;
    public DateTime CreatedAt { get; set; }
    
    // E3-08: Pre/Post Scripts
    public string? PreScript { get; set; }
    public string? PostScript { get; set; }
    
    // E3-09: Reboot Handling
    public bool RequiresReboot { get; set; } = false;
    public int RebootDelaySeconds { get; set; } = 60;
}

public class JobResult
{
    public string InstanceId { get; set; } = "";
    public bool Success { get; set; }
    public int ExitCode { get; set; }
    public string? Stdout { get; set; }
    public string? Stderr { get; set; }
    public DateTime? StartedAt { get; set; }
    public DateTime? CompletedAt { get; set; }
}

public class CommandResult
{
    public int ExitCode { get; set; }
    public string Stdout { get; set; } = "";
    public string Stderr { get; set; } = "";
}

#endregion
