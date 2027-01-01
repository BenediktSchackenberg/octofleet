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
    // Cluster runs (pretend) log to Cluster.log: every check, value, decision (LogComponents.Cluster)
    private readonly ILogger _clusterRunLogger;
    // a cluster step that only reads and waits (wait_healthy, update_check) runs in the background: the poller stays live
    private readonly Cluster.Steps.ClusterBackgroundStep _background = new();
    // jobs that change the node, held while that step runs: they run after it ended (the server holds them too)
    private readonly Queue<PendingJob> _held = new();
    private readonly Cluster.Logs.ClusterLogJobs _logs = new();
    private HttpClient? _uploadClient;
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
        _clusterRunLogger = loggerFactory.CreateLogger(typeof(Cluster.Run.ClusterPretendExecutor).FullName!);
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
            // the agent runs: a long silence before this is an absence (asleep, hibernated) - see AgentHeartbeat
            Notifications.AgentHeartbeat.Touch(DateTimeOffset.UtcNow);
            try
            {
                var config = ServiceConfig.Load();
                var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
                
                if (string.IsNullOrEmpty(baseUrl))
                {
                    await Task.Delay(DefaultPollIntervalMs, stoppingToken);
                    continue;
                }

                // jobs held during a background cluster step: now that it ended, in the order they came
                while (_background.Busy == null && _held.Count > 0 && !stoppingToken.IsCancellationRequested)
                    await ExecuteJobAsync(baseUrl, _held.Dequeue(), stoppingToken);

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
                        if (_background.Holds(job.CommandType) && _held.All(h => h.InstanceId != job.InstanceId))
                        {
                            // the node is in a cluster run: a job that changes it waits until the step ended
                            _held.Enqueue(job);
                            _logger.LogInformation("Job {InstanceId} ({JobName}, {Type}) held: the node is in a cluster run ({Busy}); it runs after that step",
                                job.InstanceId, job.JobName, job.CommandType, _background.Busy);
                            continue;
                        }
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
            // R3-2: whether a cluster run of this node's cluster is active (the self-update holds while it is)
            Cluster.SelfUpdateHold.Answer(result?.ClusterRun?.Active, result?.ClusterRun?.RunId, DateTime.UtcNow);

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

        // A cluster run's job has its own path: no pre/post script, no restart after the job, no fallback to a script
        if (job.CommandType == Cluster.Run.ClusterPretendExecutor.CommandType)
        {
            using var hold = Cluster.SelfUpdateHold.Step();   // R3-2: no self-update while a run's job runs here
            await ExecuteClusterPretendAsync(baseUrl, job, ct);
            return;
        }
        // a changing step of a confirmed or automatic cluster run: its own path too (no pre/post script, no script runner);
        // wait_healthy and update_check only read and wait - in the background, the poller stays live
        if (job.CommandType == Cluster.Steps.ClusterStepExecutor.CommandType)
        {
            if (Cluster.Steps.ClusterBackgroundStep.RunsInBackground(job.CommandPayload))
                await StartBackgroundClusterStepAsync(baseUrl, job, ct);   // holds the self-update until its work ends
            else
            {
                using var hold = Cluster.SelfUpdateHold.Step();
                await ExecuteClusterStepAsync(baseUrl, job, ct);
            }
            return;
        }
        // this node's own event logs for a cluster run: read-only, at most 20 s
        if (job.CommandType == Cluster.Events.ClusterEventReader.CommandType)
        {
            await ExecuteClusterEventsAsync(baseUrl, job, ct);
            return;
        }
        // C8-18: the cluster logs after a run failed or stopped - read-only, in the background (the poller goes on at once)
        if (job.CommandType == Cluster.Logs.ClusterLogCollector.CommandType)
        {
            await StartClusterLogsAsync(baseUrl, job, ct);
            return;
        }
        // the stop of a cluster run: cancels its step in the background at once
        if (job.CommandType == Cluster.Steps.ClusterBackgroundStep.CancelCommandType)
        {
            await ExecuteClusterCancelAsync(baseUrl, job, ct);
            return;
        }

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
            var commandResult = await ExecuteCommandAsync(baseUrl, job.CommandType, job.CommandPayload, job.TimeoutSeconds, ct, job.JobId, job.InstanceId);
            
            result.ExitCode = commandResult.ExitCode;
            // a patch installation stopped by the job's cancel (InstallCancel): reported as cancelled
            result.Cancelled = commandResult.Cancelled;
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
                // Schedule reboot (non-blocking); a failover cluster node refuses it - the output says so
                var refusal = ScheduleReboot(job.RebootDelaySeconds, job.JobId);
                result.Stdout += refusal == null
                    ? $"\n=== REBOOT SCHEDULED in {job.RebootDelaySeconds}s ==="
                    : $"\n=== {refusal} ===";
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

    /// <summary>A cluster run's pretend job: read-only checks, the report (JSON) as the job's output. Exit code 0 when the
    /// node could be evaluated (also when a real run would stop there), 1 when not (the reason in stderr).</summary>
    private async Task ExecuteClusterPretendAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        var result = new JobResult { InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow };
        var report = await Task.Run(() => Cluster.Run.ClusterPretendExecutor.Run(job.CommandPayload ?? "", new Cluster.Run.WmiClusterReader(),
            (level, line) =>
            {
                var lvl = level switch { "error" => LogLevel.Error, "warn" => LogLevel.Warning, _ => LogLevel.Information };
                _clusterRunLogger.Log(lvl, "{Line}", line);
            }, AgentVersion.Running), ct);
        result.Stdout = JsonSerializer.Serialize(report, JsonOptions);
        result.Stderr = report.Error ?? "";
        result.ExitCode = report.Error == null ? 0 : 1;
        result.Success = report.Error == null;
        result.CompletedAt = DateTime.UtcNow;
        _logger.LogInformation("Cluster run {RunId}: pretend job {InstanceId} for {Node} done ({Result})",
            report.RunId, job.InstanceId, report.Node, report.Error ?? (report.StopStep == null ? "would run every step" : $"would stop at {report.StopStep}"));
        await ReportClusterResultAsync(baseUrl, result, ct);
    }

    /// <summary>A cluster run asks for this node's own events (ClusterEventReader): the report as the job's output</summary>
    private async Task ExecuteClusterEventsAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        var result = new JobResult { InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow };
        var reader = new Cluster.Events.ClusterEventReader(new Cluster.Events.WindowsEventSource(), () => DateTimeOffset.UtcNow);
        var report = await Task.Run(() => reader.Run(job.CommandPayload, Environment.MachineName, AgentVersion.Running, ct), ct);
        result.Stdout = JsonSerializer.Serialize(report, Cluster.Events.ClusterEventReader.Json);
        result.Stderr = report.Error ?? "";
        result.Success = report.Error == null;
        result.ExitCode = report.Error == null ? 0 : 1;
        result.CompletedAt = DateTime.UtcNow;
        _clusterRunLogger.LogInformation("Cluster run {RunId}: {Count} event(s) of set {Set} since {Since} read in {Ms} ms",
            report.RunId, report.Events.Count, report.Set, report.Since, report.Ms);
        await ReportClusterResultAsync(baseUrl, result, ct);
    }

    /// <summary>What a drain waits for, shown on the run's page; false: the server does not know it (an older one)</summary>
    private bool SendDrainProgress(string baseUrl, string instanceId, Cluster.Steps.DrainState state)
    {
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        using var content = new StringContent(JsonSerializer.Serialize(state, JsonOptions), System.Text.Encoding.UTF8, "application/json");
        using var answer = _httpClient.PostAsync($"{baseUrl}/api/v1/jobs/instances/{instanceId}/progress", content, limit.Token).GetAwaiter().GetResult();
        return answer.StatusCode is not (System.Net.HttpStatusCode.NotFound or System.Net.HttpStatusCode.MethodNotAllowed);
    }

    /// <summary>C8-18: starts the collection of the cluster logs in the background (one at a time) and returns at once</summary>
    private async Task StartClusterLogsAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        if (_logs.TryStart($"job {job.InstanceId}", () => CollectClusterLogsAsync(baseUrl, job, ct), out var busy))
        {
            _logger.LogInformation("Cluster logs: job {InstanceId} collects in the background; the poller stays live", job.InstanceId);
            return;
        }
        var why = $"another collection of cluster logs runs ({busy}); nothing was done";
        await ReportClusterResultAsync(baseUrl, new JobResult
        {
            InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow, CompletedAt = DateTime.UtcNow, ExitCode = 1, Success = false,
            Stdout = JsonSerializer.Serialize(new { kind = "cluster_logs_manifest", error = why }), Stderr = why,
        }, ct);
    }

    private async Task CollectClusterLogsAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        var result = new JobResult { InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow };
        // the agent's own folder for this collection (Get-ClusterLog writes there); deleted after the zip
        var folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Octofleet", "cluster-logs",
            job.InstanceId);
        try
        {
            var collector = new Cluster.Logs.ClusterLogCollector(new Cluster.Logs.PowerShellLogRunner(), () => DateTimeOffset.UtcNow,
                (level, line) => _clusterRunLogger.Log(level == "warn" ? LogLevel.Warning : LogLevel.Information, "{Line}", line));
            var outcome = collector.Collect(job.CommandPayload ?? "", folder, Environment.MachineName, AgentVersion.Running, ct);
            result.Stdout = JsonSerializer.Serialize(outcome.Manifest, Cluster.Logs.ClusterLogCollector.Json);
            result.Stderr = outcome.Manifest.Error ?? "";
            result.Success = outcome.Zip != null;
            result.ExitCode = outcome.Zip != null ? 0 : 1;
            if (outcome.Zip != null)
                result.Bundle = Cluster.Logs.ClusterLogBundle.Of(outcome.Zip);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            // the agent stops: nothing is sent; the server fails the collection when no answer comes
            _clusterRunLogger.LogWarning("Cluster logs: job {InstanceId} stopped with the agent", job.InstanceId);
            return;
        }
        catch (Exception ex)
        {
            var why = $"{ex.GetType().Name}: {ex.Message}";
            result.Stdout = JsonSerializer.Serialize(new { kind = "cluster_logs_manifest", error = why });
            result.Stderr = why;
            result.Success = false;
            result.ExitCode = 1;
        }
        finally
        {
            try
            {
                if (Directory.Exists(folder))
                    Directory.Delete(folder, recursive: true);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                _clusterRunLogger.LogWarning("Cluster logs: the folder {Folder} was not deleted: {Error}", folder, ex.Message);
            }
        }
        result.CompletedAt = DateTime.UtcNow;
        // up to 27 MB of JSON: its own client with a longer time limit
        await Cluster.Run.ClusterResultRetry.SendAsync(() => SendJobResultAsync(baseUrl, result, CancellationToken.None, UploadClient()),
            (pause, token) => Task.Delay(pause, token),
            line => _clusterRunLogger.LogWarning("Job {InstanceId}: {Line}", result.InstanceId, line), ct);
    }

    private HttpClient UploadClient()
    {
        if (_uploadClient != null)
            return _uploadClient;
        var client = AgentHttp.Create(TimeSpan.FromMinutes(5));
        if (!string.IsNullOrEmpty(_config.InventoryApiKey))
            client.DefaultRequestHeaders.Add("X-API-Key", _config.InventoryApiKey);
        return _uploadClient = client;
    }

    private async Task StartBackgroundClusterStepAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        var request = Cluster.Steps.ClusterStepExecutor.Parse(job.CommandPayload ?? "", out _);
        var runId = request?.RunId ?? Cluster.Steps.ClusterBackgroundStep.RunIdOf(job.CommandPayload) ?? "-";
        var started = _background.TryStart(runId, request?.Node ?? "-", request?.Step ?? "-", job.InstanceId, DateTimeOffset.UtcNow, ct,
            async token =>
            {
                try
                {
                    await ExecuteClusterStepAsync(baseUrl, job, token, () => _background.CancelReason(runId), ct);
                }
                catch (Exception ex)
                {
                    // never lost silently: the step runner does not throw; sending may fail when the agent stops
                    _clusterRunLogger.LogWarning("Cluster run {RunId}: background step job {InstanceId} ended with {Error}", runId, job.InstanceId, ex.Message);
                }
            }, out var busy);
        if (started)
        {
            _logger.LogInformation("Cluster run {RunId}: step job {InstanceId} runs in the background; the poller stays live", runId, job.InstanceId);
            return;
        }
        // one at a time (the server never sends two): refused, nothing done
        var refused = new Cluster.Run.StepResult { RunId = runId, Result = Cluster.Run.StepResults.Refused };
        refused.SetReason(Cluster.Run.Tx.Of("exec.nothing_done", "{why}; nothing was done",
            ("why", Cluster.Run.Tx.Of("exec.busy", "another cluster step runs in the background ({step})", ("step", busy)))));
        await ReportClusterResultAsync(baseUrl, new JobResult
        {
            InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow, CompletedAt = DateTime.UtcNow, ExitCode = 1, Success = false,
            Stdout = JsonSerializer.Serialize(refused, JsonOptions), Stderr = refused.Reason,
        }, ct);
    }

    private async Task ExecuteClusterCancelAsync(string baseUrl, PendingJob job, CancellationToken ct)
    {
        var runId = Cluster.Steps.ClusterBackgroundStep.RunIdOf(job.CommandPayload);
        var (cancelled, message) = _background.Cancel(runId, "the run was stopped");
        _clusterRunLogger.LogInformation("Cluster run {RunId}: stop - {Message}", runId ?? "-", message);
        await ReportClusterResultAsync(baseUrl, new JobResult
        {
            InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow, CompletedAt = DateTime.UtcNow, ExitCode = 0, Success = true,
            Stdout = (cancelled ? "cancelled: " : "nothing cancelled: ") + message, Stderr = "",
        }, ct);
    }

    /// <param name="reportCt">the token of the result's sending: a background step is cancelled by its own token, its
    /// result must still reach the server (the agent's stopping token)</param>
    private async Task ExecuteClusterStepAsync(string baseUrl, PendingJob job, CancellationToken ct, Func<string?>? cancelledBecause = null,
        CancellationToken? reportCt = null)
    {
        var result = new JobResult { InstanceId = job.InstanceId, StartedAt = DateTime.UtcNow };
        void Log(string level, string line)
        {
            var lvl = level switch { "error" => LogLevel.Error, "warn" => LogLevel.Warning, _ => LogLevel.Information };
            _clusterRunLogger.Log(lvl, "{Line}", line);
        }
        var executor = new Cluster.Steps.ClusterStepExecutor(new Cluster.Run.WmiClusterReader(), new Cluster.Steps.ClusterActions(),
            permit =>
            {
                var comment = Notifications.RestartComment.Build($"restart in cluster run {permit.RunId}");
                var restart = SystemRestart.Restart(Cluster.Steps.ClusterStepExecutor.RestartGraceSeconds, comment, RestartCause.Updates,
                    RestartCaller.ClusterRun, _clusterRunLogger, out _, permit);
                return restart.Ok ? null : restart.ToString();
            },
            (pause, token) => token.WaitHandle.WaitOne(pause),
            () => DateTimeOffset.UtcNow, Log)
        {
            Updates = new Cluster.Steps.WindowsUpdateState(),
            CancelledBecause = cancelledBecause,
            ReadDrain = Cluster.ClusterInventoryProbe.ReadDrain,
            DrainProgress = state => SendDrainProgress(baseUrl, job.InstanceId, state),
        };
        var step = await Task.Run(() => executor.Run(job.CommandPayload ?? "", AgentVersion.Running, ct), CancellationToken.None);
        result.Stdout = JsonSerializer.Serialize(step, JsonOptions);
        result.Stderr = step.Result is "done" or "skipped" ? "" : step.Reason;
        result.ExitCode = step.Result is "done" or "skipped" ? 0 : 1;
        result.Success = result.ExitCode == 0;
        result.CompletedAt = DateTime.UtcNow;
        _logger.LogInformation("Cluster run {RunId}: step {Step} on {Node} (job {InstanceId}): {Result} - {Reason}",
            step.RunId, step.Step, step.Node, job.InstanceId, step.Result, step.Reason);
        await ReportClusterResultAsync(baseUrl, result, reportCt ?? ct);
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

    // E3-09: a job that asked for a restart when it finished (or exit code 3010): Windows restarts after the delay
    // (null; or the refusal on a failover cluster node - SystemRestart logged it)
    private string? ScheduleReboot(int delaySeconds, string? jobId)
    {
        var comment = Notifications.RestartComment.Build(Notifications.RestartComment.AfterJob(jobId));
        var result = SystemRestart.Restart(delaySeconds, comment, RestartCause.Admin, RestartCaller.AfterJob, _logger, out _);
        _logger.LogInformation("Reboot after the job: {Result}", result);
        if (result.BlockedByCluster)
        {
            Notifications.RestartCoordinator.Current?.ReportBlocked(jobId, result.Message);
            return result.Message;
        }
        return null;
    }

    private async Task<CommandResult> ExecuteCommandAsync(string baseUrl, string commandType, string commandPayload, int timeoutSeconds, CancellationToken ct, string? jobId = null,
        string? instanceId = null)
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
                return await ExecuteServiceReconcileAsync(baseUrl, payload, timeoutSeconds, ct);

            case "patch_install":
                return await ExecutePatchInstallAsync(payload, jobId, ct, CancelOf(baseUrl, instanceId));

            case "patch_scan":
                return await ExecutePatchScanAsync(payload, ct);

            case "reboot":
                return ExecuteReboot(payload, jobId);

            case "set_au_options":
                var au = Inventory.UpdateClientCollector.SetAuOptions();
                return new CommandResult { ExitCode = au.Success ? 0 : 1, Stdout = au.ToJson() };
                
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
    /// The console's reboot job (see <see cref="RebootRequest"/>). With the server's notification policy the agent
    /// keeps the timer and shows the restart toast (Notifications/RestartCoordinator); without one (an older server)
    /// Windows schedules the restart with its own notice to the logged-on users, so it survives an agent restart.
    /// Either way the restart goes through InitiateShutdownW (SystemRestart): event 1074 names the agent, the reason and
    /// "Octofleet: restart planned by <console user> (job ...)". A reboot that is already scheduled (e.g. after an update
    /// installation) is replaced by this one; a cancel withdraws it (AbortSystemShutdownW, as shutdown /a did).
    /// </summary>
    private CommandResult ExecuteReboot(JsonElement payload, string? jobId)
    {
        var request = RebootRequest.Parse(payload, DateTimeOffset.UtcNow, out var error);
        if (request == null)
            return new CommandResult { ExitCode = 1, Stderr = error ?? "Invalid reboot request" };
        var notifications = Notifications.NotificationPolicy.FromPayload(payload);
        var coordinator = Notifications.RestartCoordinator.Current;
        // a cancel withdraws the plan; without one in memory it still deletes a stale plan file (RestartCoordinator.Cancel)
        // and names the kept plan the agent dropped on start, if any
        var requestedBy = Notifications.NotificationPolicy.Clean(
            payload.TryGetProperty("requested_by", out var rb) && rb.ValueKind == JsonValueKind.String ? rb.GetString() : null);
        var cancelled = request.Cancel ? coordinator?.Cancel(requestedBy) : null;
        var withdrawn = cancelled?.Withdrawn == true;

        // a failover cluster node: never restarted by Octofleet (a cancel still runs: it only withdraws)
        if (!request.Cancel && SystemRestart.RefusedOnCluster(RestartCaller.RebootJob, _logger) is { } refusal)
        {
            coordinator?.ReportBlocked(jobId, refusal);
            return new CommandResult { ExitCode = 1, Stdout = refusal, Stderr = refusal };
        }

        var output = new List<string>();
        if (!request.Cancel)
        {
            var users = LoggedOnUsers.Get();
            if (users is { Count: > 0 })
                output.Add("Logged-on users: " + string.Join(", ", users.Select(u => u.session == null ? u.user : $"{u.user} ({u.session})")));
        }

        if (!request.Cancel && notifications != null && coordinator != null)
        {
            // a restart Windows scheduled before (an older job, an older agent) is replaced by this one
            if (SystemRestart.Abort().Ok)
                output.Add("Replaced the reboot that was already scheduled");
            // the job's own message is the toast's text; else the policy's
            if (request.Message != RebootRequest.DefaultMessage)
                notifications = notifications with { Restart = notifications.Restart with { Text = request.Message } };
            var planned = DateTimeOffset.UtcNow.AddSeconds(request.DelaySeconds);
            coordinator.Plan(jobId, planned, notifications, "reboot job");
            output.Add($"Reboot planned for {planned:yyyy-MM-dd HH:mm} UTC (in {Math.Max(1, (request.DelaySeconds + 59) / 60)} min); " +
                (notifications.Restart.Show
                    ? $"the signed-on user sees the restart toast and may postpone it {notifications.MaxPostpones} time(s), at the latest {notifications.DeadlineHours} h after it"
                    : "restart notifications are hidden: it restarts on time without a toast"));
            return new CommandResult { ExitCode = 0, Stdout = string.Join("\n", output) };
        }

        try
        {
            if (request.Cancel)
            {
                var abort = SystemRestart.Abort();
                // ERROR_NO_SHUTDOWN_IN_PROGRESS: nothing was scheduled - nothing to withdraw
                var ok = abort.Ok || abort.Error == SystemRestart.ERROR_NO_SHUTDOWN_IN_PROGRESS || withdrawn;
                _logger.LogInformation("Reboot cancel requested by a job: {Result}", abort);
                return new CommandResult
                {
                    ExitCode = ok ? 0 : 1,
                    Stdout = ok ? Notifications.RestartComment.CancelOutput(withdrawn, cancelled?.JobId, cancelled?.DroppedJobId,
                        cancelled?.DroppedReason, abort.Ok) : "",
                    Stderr = ok ? "" : $"Cancelling the reboot failed ({abort})",
                };
            }
            var comment = Notifications.RestartComment.Build(Notifications.RestartComment.Planned(requestedBy, jobId), request.Message);
            var result = SystemRestart.Restart(request.DelaySeconds, comment, RestartCause.Admin, RestartCaller.RebootJob, _logger, out var replaced);
            if (replaced)
                output.Add("Replaced the reboot that was already scheduled");
            if (!result.Ok)
            {
                return new CommandResult
                {
                    ExitCode = 1,
                    Stdout = string.Join("\n", output),
                    Stderr = $"Scheduling the reboot failed ({result})",
                };
            }
            var at = DateTimeOffset.UtcNow.AddSeconds(request.DelaySeconds);
            _logger.LogInformation("Reboot scheduled by a job for {At} (in {Seconds} s)", LogTime.Local(at), request.DelaySeconds);
            output.Add($"Reboot scheduled for {at:yyyy-MM-dd HH:mm} UTC (in {Math.Max(1, (request.DelaySeconds + 59) / 60)} min): {comment}");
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

    private async Task ReportJobResultAsync(string baseUrl, JobResult result, CancellationToken ct) =>
        await SendJobResultAsync(baseUrl, result, ct);

    /// <summary>A cluster run's result: sent again while the server is away (ClusterResultRetry)</summary>
    private async Task ReportClusterResultAsync(string baseUrl, JobResult result, CancellationToken ct) =>
        await Cluster.Run.ClusterResultRetry.SendAsync(() => SendJobResultAsync(baseUrl, result, CancellationToken.None),
            (pause, token) => Task.Delay(pause, token),
            line => _clusterRunLogger.LogWarning("Job {InstanceId}: {Line}", result.InstanceId, line), ct);

    /// <summary>The HTTP status of the answer, null when there was none</summary>
    private async Task<int?> SendJobResultAsync(string baseUrl, JobResult result, CancellationToken ct, HttpClient? client = null)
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
                completedAt = result.CompletedAt?.ToString("o"),
                bundle = result.Bundle,   // cluster_logs only: the zip (null - left out - for every other job)
                // the job's cancel stopped it (InstallCancel); older servers ignore it
                cancelled = result.Cancelled
            };

            var response = await (client ?? _httpClient).PostAsJsonAsync(url, payload, JsonOptions, ct);
            
            if (!response.IsSuccessStatusCode)
            {
                _logger.LogWarning("Failed to report job result: {StatusCode}", response.StatusCode);
            }
            else
            {
                _logger.LogInformation("Job result reported: {InstanceId} (success: {Success})", 
                    result.InstanceId, result.Success);
            }
            return (int)response.StatusCode;
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error reporting job result for {InstanceId}", result.InstanceId);
            return null;
        }
    }

    /// <summary>
    /// service_reconcile: installs the service's packages, writes its config files, starts it and checks its
    /// health, then reports the state to the server (see <see cref="ServiceReconcilePlan"/> for the job and
    /// <see cref="ServiceReconcileRunner"/> for the steps). A job without a service definition fails.
    /// </summary>
    private async Task<CommandResult> ExecuteServiceReconcileAsync(string baseUrl, JsonElement payload, int timeoutSeconds, CancellationToken ct)
    {
        var plan = ServiceReconcilePlan.Read(payload, timeoutSeconds);
        if (plan.Error != null)
            return new CommandResult { ExitCode = 1, Stderr = plan.Error };
        return await ServiceReconcileRunner.RunAsync(plan, baseUrl, _httpClient, _logger, ct);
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
            // "Also search Microsoft Update (ignores WSUS)": this one search, within the job's time limit
            bool compare = PayloadTrue(payload, "compare_microsoft_update");
            // "Search anyway (ignores the policy, this time)": this one search ignores "Turn off access to all
            // Windows Update features" (UpdateSearchPolicy.Decide); scheduled searches keep it
            bool ignorePolicy = PayloadTrue(payload, "ignore_access_policy");
            _logger.LogInformation("On-demand patch scan triggered via job{Drivers}{Compare}{Policy}", includeDrivers ? " (drivers included this time)" : "",
                compare ? " (with a Microsoft Update comparison)" : "", ignorePolicy ? " (ignoring the access policy this time)" : "");
            var scanner = new PatchScanner(_patchScanLogger, _config);
            var extra = await scanner.RunOnDemandScanAsync(ct, includeDrivers, compare, PayloadTimeout(payload), ignorePolicy);
            return new CommandResult { ExitCode = 0, Stdout = "Patch scan completed and results submitted." + (extra != null ? "\n" + extra : "") };
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "On-demand patch scan failed");
            return new CommandResult { ExitCode = 1, Stdout = $"Patch scan failed: {ex.Message}" };
        }
    }

    /// <summary>A patch_scan / patch_install payload's "include_drivers": true</summary>
    private static bool IncludeDrivers(JsonElement payload) => PayloadTrue(payload, "include_drivers");

    private static bool PayloadTrue(JsonElement payload, string name) =>
        payload.ValueKind == JsonValueKind.Object && payload.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.True;

    /// <summary>The payload's "timeout" in seconds (a number or a string of digits, as the server counts it);
    /// null when there is none</summary>
    private static TimeSpan? PayloadTimeout(JsonElement payload)
    {
        if (payload.ValueKind != JsonValueKind.Object || !payload.TryGetProperty("timeout", out var v)) return null;
        if (v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var n) && n > 0) return TimeSpan.FromSeconds(n);
        if (v.ValueKind == JsonValueKind.String && int.TryParse(v.GetString(), out var s) && s > 0) return TimeSpan.FromSeconds(s);
        return null;
    }

    /// <summary>The cancel of a patch_install run: asks the server for the run's state (15 s at most; no answer goes on)</summary>
    private InstallCancel CancelOf(string baseUrl, string? instanceId)
    {
        if (string.IsNullOrEmpty(instanceId)) return InstallCancel.Never();
        return new InstallCancel(() =>
        {
            try
            {
                using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(15));
                using var response = _httpClient.GetAsync($"{baseUrl}/api/v1/jobs/instances/{instanceId}/state", limit.Token).GetAwaiter().GetResult();
                if (!response.IsSuccessStatusCode) return null;
                return InstallCancel.ParseAnswer(response.Content.ReadAsStringAsync(limit.Token).GetAwaiter().GetResult());
            }
            catch (Exception ex) when (ex is HttpRequestException or OperationCanceledException)
            {
                return null;
            }
        }, m => _patchInstallLogger.LogInformation("PatchInstaller: {Message} (job {InstanceId})", m, instanceId));
    }

    private async Task<CommandResult> ExecutePatchInstallAsync(JsonElement payload, string? jobId, CancellationToken ct, InstallCancel? cancel = null)
    {
        cancel ??= InstallCancel.Never();
        // the server's device notification policy (restart toast, postpones, deadline); null from an older server
        var notifications = Notifications.NotificationPolicy.FromPayload(payload);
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
        // "Install from Microsoft Update": picked from the Microsoft Update search, installed from there by update ID
        // on this node only (the node stays a WSUS client).
        // ignore_access_policy: a manual installation on this node that ignores "Turn off access to all Windows Update
        // features" (the server sets it for Microsoft Update installations from a comparison made that way); the
        // searches before and after it ignore the policy too
        string? source = payload.ValueKind == JsonValueKind.Object && payload.TryGetProperty("source", out var src)
            && src.ValueKind == JsonValueKind.String ? src.GetString() : null;
        bool fromMicrosoftUpdate = MicrosoftUpdateInstall.Requested(source);
        bool ignorePolicy = PayloadTrue(payload, "ignore_access_policy");
        // Updates ticked in both lists: the WSUS part above plus a "microsoft_update" part - one job, two passes,
        // one reboot decision (CombinedPatchInstall). Not with source microsoft_update (that is one source already).
        var muPart = fromMicrosoftUpdate ? null : CombinedPatchInstall.MicrosoftUpdatePart(payload);
        if (kbIds.Count == 0 && muPart == null && payload.TryGetProperty("skipped", out var skippedInfo) && skippedInfo.ValueKind == JsonValueKind.Object)
        {
            // The server left every update of this installation out for this node (drivers excluded by
            // the node's setting, superseded updates): nothing to do, not an error
            return new CommandResult { ExitCode = 0, Stdout = $"Nothing to install on this node: {skippedInfo.GetRawText()}" };
        }
        if (kbIds.Count == 0 && muPart == null)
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
                        await new PatchScanner(_patchScanLogger, _config).RunOnDemandScanAsync(CancellationToken.None, includeDrivers,
                            ignoreAccessPolicy: ignorePolicy);
                        searchBefore = "succeeded";
                    }
                    catch (Exception ex)
                    {
                        // The installation searches again itself; a failed report of the list does not stop it
                        _logger.LogWarning("Update search before the installation failed: {Error}", ex.Message);
                        searchBefore = $"failed: {ex.Message}";
                    }
                }
                PatchInstallResult r;
                // "restart needed - not done: cluster node" when the job's restart was refused (ApplyRebootPolicy)
                string? restartNote = null;
                if (muPart != null)
                {
                    // first the WSUS updates, then the Microsoft Update ones, each without restarting; then the
                    // job's reboot policy once
                    r = await CombinedPatchInstall.RunAsync(
                        new InstallPass(CombinedPatchInstall.Wsus, kbIds, updateIds, includeDrivers, ignorePolicy), muPart,
                        pass => PatchInstaller.InstallPatchesAsync(pass.KbIds, rebootPolicy, rebootScheduleTime, _patchInstallLogger,
                            CancellationToken.None, pass.UpdateIds, pass.IncludeDrivers,
                            pass.Source == CombinedPatchInstall.MicrosoftUpdate ? MicrosoftUpdateInstall.Source : null,
                            pass.IgnoreAccessPolicy, deferReboot: true, cancel: cancel),
                        // a cancelled job does not restart the node (the note says a restart is needed)
                        needed => restartNote = cancel.Requested ? (needed ? InstallCancel.RestartNotDone : null)
                            : PatchInstaller.ApplyRebootPolicy(needed, rebootPolicy, rebootScheduleTime, _patchInstallLogger, jobId, notifications),
                        m => _patchInstallLogger.LogInformation("PatchInstaller: {Message}", m), cancel);
                }
                else
                {
                    // the reboot decision here (not in the installer): with the job's notification policy
                    r = await PatchInstaller.InstallPatchesAsync(kbIds, rebootPolicy, rebootScheduleTime, _patchInstallLogger,
                        CancellationToken.None, updateIds, includeDrivers, source, ignorePolicy, deferReboot: true, cancel: cancel);
                    // a cancelled job does not restart the node (the note says a restart is needed)
                    restartNote = r.Cancelled ? (r.RebootRequired ? InstallCancel.RestartNotDone : null)
                        : PatchInstaller.ApplyRebootPolicy(r.RebootRequired, rebootPolicy, rebootScheduleTime, _patchInstallLogger, jobId, notifications);
                }
                r.RestartNote = restartNote;
                // "Updates installed" for the signed-on user when no restart follows (the restart toast says it otherwise)
                if (notifications?.UpdateInstalled.Show == true && r.InstalledKBs.Count > 0 && !r.RebootRequired
                    && Notifications.RestartCoordinator.Current is { } coordinator)
                    _ = coordinator.ShowInfoAsync(null, notifications.UpdateInstalled.Text, CancellationToken.None);
                r.SearchBefore = searchBefore;

                // Keep the guard until the follow-up search has refreshed the update list. After an installation
                // from Microsoft Update the comparison runs again too (as the search it was picked from), so
                // installed updates leave the "Not offered by WSUS" block.
                try
                {
                    if (fromMicrosoftUpdate || muPart != null)
                        await new PatchScanner(_patchScanLogger, _config).RunOnDemandScanAsync(CancellationToken.None,
                            includeDrivers || muPart?.IncludeDrivers == true, compareMicrosoftUpdate: true, jobLimit: null,
                            ignoreAccessPolicy: ignorePolicy || muPart?.IgnoreAccessPolicy == true);
                    else
                        await new PatchScanner(_patchScanLogger, _config).RunOnDemandScanAsync(CancellationToken.None,
                            ignoreAccessPolicy: ignorePolicy);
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
                Stderr = result.ErrorMessage ?? "",
                Cancelled = result.Cancelled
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
}

#region DTOs

public class PendingJobsResponse
{
    public List<PendingJob> Jobs { get; set; } = new();
    public int Count { get; set; }
    /// <summary>R3-2: whether a cluster run of this node's cluster is active (null: a server that does not say)</summary>
    public PendingClusterRun? ClusterRun { get; set; }
}

public class PendingClusterRun
{
    /// <summary>true: a run is active; false: none; null: the server could not tell</summary>
    public bool? Active { get; set; }
    public string? RunId { get; set; }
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
    /// <summary>The job's cancel stopped it before all its work was done (InstallCancel)</summary>
    public bool Cancelled { get; set; }
    /// <summary>cluster_logs: the zip sent with the result</summary>
    public Cluster.Logs.ClusterLogBundle? Bundle { get; set; }
}

public class CommandResult
{
    public int ExitCode { get; set; }
    public string Stdout { get; set; } = "";
    public string Stderr { get; set; } = "";
    /// <summary>A patch installation the job's cancel stopped (InstallCancel)</summary>
    public bool Cancelled { get; set; }
}

#endregion
