using System.Net.Http.Json;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service;

/// <summary>
/// Scans for pending Windows Updates via COM (Microsoft.Update.Session)
/// and reports results to the Octofleet Patch Management API.
/// Runs every 6 hours by default.
/// </summary>
public class PatchScanner : BackgroundService
{
    private readonly ILogger _logger;
    private readonly ServiceConfig _config;
    private readonly HttpClient _httpClient;

    // Scan every 6 hours (Windows Update scans are expensive)
    private const int ScanIntervalMs = 6 * 60 * 60 * 1000;
    // Initial delay: wait 2 minutes after startup before first scan
    private const int InitialDelayMs = 120_000;
    private const int ErrorBackoffMs = 30 * 60 * 1000; // 30 min on error

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
    };

    public PatchScanner(ILogger<PatchScanner> logger, ServiceConfig config)
    {
        _logger = logger;
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromMinutes(5));
    }

    // Constructor for on-demand scan from JobPoller (accepts any ILogger)
    public PatchScanner(ILogger logger, ServiceConfig config)
    {
        _logger = logger;
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromMinutes(5));
    }

    /// <summary>
    /// Run a single scan + report cycle on demand (called from JobPoller for patch_scan jobs).
    /// </summary>
    /// <param name="includeDrivers">"Include drivers this time": this one search lists drivers although a
    /// driver policy or the server's setting excludes them (UpdateSearchPolicy; never past a blocked online
    /// access)</param>
    /// <param name="compareMicrosoftUpdate">"Also search Microsoft Update (ignores WSUS)": after the normal
    /// search, a comparison search against Microsoft Update (MicrosoftUpdateComparison), reported apart</param>
    /// <param name="jobLimit">The job's time limit (its payload's timeout): the comparison gets what is left</param>
    /// <param name="ignoreAccessPolicy">"Search anyway (ignores the policy, this time)": this one search is made
    /// as if "Turn off access to all Windows Update features" were not set (UpdateSearchPolicy.Decide); nothing
    /// on the node is changed</param>
    /// <returns>Lines for the job's output (the overridden policy, the comparison), null without any</returns>
    public async Task<string?> RunOnDemandScanAsync(CancellationToken ct, bool includeDrivers = false,
        bool compareMicrosoftUpdate = false, TimeSpan? jobLimit = null, bool ignoreAccessPolicy = false)
    {
        var config = ServiceConfig.Load();
        var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
        var nodeId = Environment.MachineName.ToUpperInvariant();

        if (string.IsNullOrEmpty(baseUrl))
            throw new InvalidOperationException("InventoryApiUrl not configured");

        _logger.LogInformation("On-demand patch scan starting for {NodeId}{Drivers}{Compare}{Policy}...", nodeId,
            includeDrivers ? " (drivers included this time)" : "", compareMicrosoftUpdate ? " (with a Microsoft Update comparison)" : "",
            ignoreAccessPolicy ? " (ignoring \"Turn off access to all Windows Update features\" this time)" : "");
        var started = System.Diagnostics.Stopwatch.StartNew();
        // the comparison only after a normal search that worked: "not offered by WSUS" needs WSUS's list. A
        // comparison still running in the background from an earlier job does not hold up the normal search.
        var (outcome, comparison) = await MicrosoftUpdateComparison.ScanThenCompareAsync(
            () => ScanWithTimeLimitAsync(ct, includeDrivers, ignoreAccessPolicy, "the job was cancelled or the agent is stopping"), normal => normal.Status != "failed", compareMicrosoftUpdate,
            normal => CompareWithMicrosoftUpdateAsync(normal, MicrosoftUpdateComparison.Budget(jobLimit, started.Elapsed), ct));
        if (comparison != null) outcome.Comparison = comparison;
        await ReportScanResultsAsync(baseUrl, nodeId, outcome, ct, Array.Empty<TimeSpan>());

        // A failed search must fail the patch_scan job, not report "completed"
        if (outcome.Status == "failed")
            throw new InvalidOperationException($"Windows Update search failed: {outcome.Error}");
        // a failed comparison does not fail the job: the normal result counts
        var lines = new List<string>();
        if (outcome.Plan?.AccessPolicyOverridden == true) lines.Add(PolicyOverriddenLine);
        if (outcome.Comparison is { } c)
            lines.Add(c.Status == "failed" ? $"Microsoft Update comparison failed ({c.Reason}): {c.Error}"
                : $"Microsoft Update comparison: {c.Patches.Count} updates found in {c.DurationSeconds} s");
        return lines.Count == 0 ? null : string.Join("\n", lines);
    }

    /// <summary>The job output's line for a search that ignored the access policy this time</summary>
    public const string PolicyOverriddenLine = "Searched despite the policy \"Turn off access to all Windows Update features\" (this search only; nothing on the node was changed)";

    /// <summary>The comparison search against Microsoft Update within <paramref name="budget"/>; never on a
    /// node that is no WSUS client or whose policy keeps it off Microsoft Update</summary>
    private async Task<ComparisonOutcome> CompareWithMicrosoftUpdateAsync(ScanOutcome normal, TimeSpan budget, CancellationToken ct)
    {
        ComparisonOutcome result;
        if (!RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            result = ComparisonOutcome.Failed("error", "PatchScanner only works on Windows");
        else if (normal.Plan == null)
            result = ComparisonOutcome.Failed("error", "Update policies not readable");
        else if (MicrosoftUpdateComparison.NotAllowed(normal.Plan) is { } refused)
            result = refused;
        else
        {
            var plan = normal.Plan;
            result = await MicrosoftUpdateComparison.RunWithTimeLimitAsync(control =>
            {
                object? session = null, manager = null;
                try
                {
                    var sessionType = Type.GetTypeFromProgID("Microsoft.Update.Session");
                    session = sessionType == null ? null : Activator.CreateInstance(sessionType);
                    if (session == null) return ComparisonOutcome.Failed("error", "Windows Update Session COM not available");
                    var managerType = Type.GetTypeFromProgID("Microsoft.Update.ServiceManager");
                    manager = managerType == null ? null : Activator.CreateInstance(managerType);
                    return MicrosoftUpdateComparison.Search(session, manager, plan, message => _logger.LogDebug("{Message}", message), control);
                }
                finally
                {
                    foreach (var com in new[] { session, manager })
                        if (com != null) try { Marshal.ReleaseComObject(com); } catch { /* released with the thread */ }
                }
            }, budget, ct);
        }
        if (result.Status == "failed")
            _logger.LogWarning("Microsoft Update comparison failed after {Seconds} s ({Reason}): {Error}", result.DurationSeconds, result.Reason, result.Error);
        else
            _logger.LogInformation("Microsoft Update comparison {Status}: {Count} updates in {Seconds} s{Registered}", result.Status,
                result.Patches.Count, result.DurationSeconds, result.ServiceRegistered ? " (service registered for the search and removed again)" : "");
        return result;
    }

    /// <summary>At start: removes a Microsoft Update service registration an earlier search made and did not
    /// remove (agent stopped mid-search) - only when it is not registered with Automatic Updates</summary>
    private void CleanUpLeftoverRegistration()
    {
        object? manager = null;
        try
        {
            var done = MicrosoftUpdateComparison.CleanUpAtStart(() =>
            {
                var managerType = Type.GetTypeFromProgID("Microsoft.Update.ServiceManager");
                return manager = managerType == null ? null : Activator.CreateInstance(managerType);
            }, message => _logger.LogInformation("{Message}", message));
            if (done != MicrosoftUpdateComparison.Leftover.None)
                _logger.LogInformation("Microsoft Update registration left behind at start: {Result}", done);
        }
        catch (Exception ex) { _logger.LogWarning("Microsoft Update registration left behind not checked: {Error}", ex.Message); }
        finally
        {
            if (manager != null) try { Marshal.ReleaseComObject(manager); } catch { /* released with the thread */ }
        }
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("PatchScanner starting...");

        // A Microsoft Update registration left behind by a search the agent was stopped in (its marker)
        if (RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            await Task.Run(CleanUpLeftoverRegistration, stoppingToken);

        // Wait for inventory config
        while (!stoppingToken.IsCancellationRequested)
        {
            var config = ServiceConfig.Load();
            if (!string.IsNullOrEmpty(config.InventoryApiUrl))
                break;
            await Task.Delay(5000, stoppingToken);
        }

        // Initial delay to let other services start first
        await Task.Delay(InitialDelayMs, stoppingToken);

        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                var config = ServiceConfig.Load();
                var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
                var nodeId = Environment.MachineName.ToUpperInvariant();

                if (string.IsNullOrEmpty(baseUrl))
                {
                    await Task.Delay(ScanIntervalMs, stoppingToken);
                    continue;
                }

                _logger.LogInformation("Starting Windows Update scan for node {NodeId}...", nodeId);

                var outcome = await ScanWithTimeLimitAsync(stoppingToken);
                // Reported in every case: the server keeps the last list when the search failed. An
                // upload cut off by a stop is not retried: after the start (InitialDelayMs) this loop
                // searches and reports again.
                await ReportScanResultsAsync(baseUrl, nodeId, outcome, stoppingToken);

                await Task.Delay(ScanIntervalMs, stoppingToken);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)
            {
                _logger.LogError(ex, "PatchScanner error, backing off for {Minutes} min", ErrorBackoffMs / 60000);
                await Task.Delay(ErrorBackoffMs, stoppingToken);
            }
        }

        _logger.LogInformation("PatchScanner stopped");
    }

    /// <summary>A Windows Update search can take minutes (first scan against WSUS) - but not forever.</summary>
    private static readonly TimeSpan SearchTimeout = TimeSpan.FromMinutes(20);

    /// <summary>
    /// Runs the search with <see cref="SearchTimeout"/>. A search that hangs is reported as failed;
    /// the COM call itself cannot be cancelled and ends in the background. When the agent stops meanwhile
    /// it logs that (Information) and throws OperationCanceledException - not a failed search.
    /// </summary>
    private async Task<ScanOutcome> ScanWithTimeLimitAsync(CancellationToken ct, bool includeDrivers = false, bool ignoreAccessPolicy = false,
        string cancelledBecause = UpdateSearchWait.AgentStopping)
    {
        var stopwatch = System.Diagnostics.Stopwatch.StartNew();
        var scan = ScanForUpdatesAsync(ct, includeDrivers, ignoreAccessPolicy);
        ScanOutcome outcome;
        var ending = await UpdateSearchWait.WaitAsync(scan, SearchTimeout, ct);
        if (ending == UpdateSearchWait.Ending.Stopping)
        {
            // the agent is stopping (e.g. for an agent update) or the job was cancelled: not a failed search, nothing to report
            _ = scan.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
            _logger.LogInformation("{Message}", UpdateSearchWait.StoppingMessage(stopwatch.Elapsed.TotalSeconds, cancelledBecause));
            throw new OperationCanceledException(ct);
        }
        if (ending == UpdateSearchWait.Ending.TimedOut)
        {
            _ = scan.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
            outcome = new ScanOutcome
            {
                Status = "failed",
                Error = UpdateSearchWait.TimedOutError(SearchTimeout),
            };
            (outcome.Source, outcome.Server) = ReadUpdateSource();
            try { outcome.Plan = CurrentPlan(includeDrivers, ignoreAccessPolicy); } catch { /* the error says enough */ }
        }
        else
        {
            outcome = await scan;
        }
        outcome.DurationSeconds = Math.Round(stopwatch.Elapsed.TotalSeconds, 1);

        if (outcome.Status == "failed")
            _logger.LogWarning("Windows Update search failed after {Seconds} s: {Error}", outcome.DurationSeconds, outcome.Error);
        else
            _logger.LogInformation("Windows Update search {Status} via {Source}: {Count} pending updates in {Seconds} s",
                outcome.Status, outcome.Server ?? outcome.Source, outcome.Patches.Count, outcome.DurationSeconds);
        // which client policies the search applied, as read: the page shows only the result
        if (outcome.Plan?.Values is { } values)
            _logger.LogInformation("Update search policies: {Values} -> drivers {Drivers}", values.Describe(),
                outcome.Plan.DriversExcluded ? "excluded by " + string.Join(", ", outcome.Plan.DriversExcludedBy.Select(e => e.Policy))
                : outcome.Plan.DriversIncludedThisTime ? "included this time" : "included");
        if (outcome.Plan?.AccessPolicyOverridden == true)
            _logger.LogInformation("Update search made despite \"Turn off access to all Windows Update features\" (asked for this search only)");
        return outcome;
    }

    /// <summary>
    /// What the agent's searches may look for and where, from the client's policies (UpdateSearchPolicy):
    /// WSUS when the policy says so (UseWUServer = 1 and WUServer set), otherwise Windows Update /
    /// Microsoft Update; drivers left out when a policy excludes them; no online search when
    /// "Turn off access to all Windows Update features" is on. Used by the scan and the installation.
    /// </summary>
    internal static UpdateSearchPlan CurrentPlan(bool includeDriversThisTime = false, bool ignoreAccessPolicy = false)
    {
        if (!RuntimeInformation.IsOSPlatform(OSPlatform.Windows)) return UpdateSearchPolicy.Decide(new UpdateSearchPolicyValues(), includeDriversThisTime, ignoreAccessPolicy);
        return UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((key, name) =>
        {
            using var k = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(key);
            return k?.GetValue(name);
        }), includeDriversThisTime, ignoreAccessPolicy);
    }

    private static (string Source, string? Server) ReadUpdateSource()
    {
        try
        {
            var plan = CurrentPlan();
            return (plan.Source, plan.Server);
        }
        catch
        {
            return ("windows_update", null);
        }
    }

    /// <summary>
    /// Uses Windows Update Agent COM API to search for pending updates.
    /// Must run on a thread with COM initialized (STA or MTA).
    /// A search that fails is reported as failed - before, it came back as an empty list, which the
    /// server took for "no pending updates" and cleared the node's update list.
    /// </summary>
    private async Task<ScanOutcome> ScanForUpdatesAsync(CancellationToken ct, bool includeDrivers = false, bool ignoreAccessPolicy = false)
    {
        // COM calls must run on a separate thread
        return await Task.Run(() =>
        {
            var outcome = new ScanOutcome();
            var patches = outcome.Patches;

            if (!RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            {
                outcome.Error = "PatchScanner only works on Windows";
                return outcome;
            }

            UpdateSearchPlan plan;
            try { plan = CurrentPlan(includeDrivers, ignoreAccessPolicy); }
            catch (Exception ex)
            {
                outcome.Error = $"Update policies not readable: {ex.Message}";
                return outcome;
            }
            outcome.Plan = plan;
            (outcome.Source, outcome.Server) = (plan.Source, plan.Server);
            if (plan.Blocked)
            {
                // never a search against Microsoft Update on a node whose policy turns access to it off
                outcome.Error = UpdateSearchPlan.BlockedError;
                return outcome;
            }

            dynamic? session = null;
            try
            {
                var sessionType = Type.GetTypeFromProgID("Microsoft.Update.Session");
                if (sessionType == null)
                {
                    outcome.Error = "Windows Update Session COM not available";
                    return outcome;
                }

                session = Activator.CreateInstance(sessionType);
                if (session == null)
                {
                    outcome.Error = "Windows Update Session could not be created";
                    return outcome;
                }

                dynamic searcher = session.CreateUpdateSearcher();
                searcher.ServerSelection = plan.ServerSelection;

                // Updates that are not installed and not hidden - without drivers when a policy excludes them
                _logger.LogDebug("Searching for pending updates ({Criteria}, server selection {Selection})...", plan.Criteria, plan.ServerSelection);
                dynamic searchResult = searcher.Search(plan.Criteria);

                // OperationResultCode: 2 = succeeded, 3 = succeeded with errors, 4 = failed, 5 = aborted
                outcome.ResultCode = (int)searchResult.ResultCode;
                outcome.Status = outcome.ResultCode switch
                {
                    2 => "succeeded",
                    3 => "partial",
                    _ => "failed",
                };
                if (outcome.Status == "failed")
                {
                    outcome.Error = $"Windows Update search ended with result code {outcome.ResultCode}";
                    return outcome;
                }

                _logger.LogDebug("Found {Count} updates in search result", (int)searchResult.Updates.Count);

                // Each update is read on its own (WindowsUpdateItems): an unreadable property costs that
                // property, and only an update without a title and an UpdateID is left out
                int skipped = 0;
                foreach (object update in searchResult.Updates)
                {
                    try
                    {
                        var patch = WindowsUpdateItems.ReadPending(update, message => _logger.LogDebug("{Message}", message));
                        if (patch != null) patches.Add(patch);
                        else skipped++;
                    }
                    catch (Exception ex)
                    {
                        skipped++;
                        _logger.LogWarning("Update entry not readable: {Error}", ex.Message);
                    }
                }
                if (skipped > 0)
                    _logger.LogWarning("{Count} update(s) of the search result had neither a title nor an UpdateID and are not listed", skipped);
            }
            catch (Exception ex)
            {
                // e.g. 0x8024401C (WSUS not reachable), 0x80244022, certificate errors
                _logger.LogError(ex, "Windows Update search failed");
                outcome.Status = "failed";
                outcome.Error = $"0x{ex.HResult:X8}: {ex.Message}";
                outcome.Patches.Clear();
            }
            finally
            {
                if (session != null)
                {
                    try { Marshal.ReleaseComObject(session); } catch (Exception ex) { _logger.LogDebug("Update session not released: {Error}", ex.Message); }
                }
            }

            return outcome;
        }, ct);
    }

    /// <param name="retryDelays">Waits before trying a failed upload again (null: 1, 5, 15 minutes);
    /// none for an on-demand scan, whose job reports at once.</param>
    private async Task ReportScanResultsAsync(string baseUrl, string nodeId,
        ScanOutcome outcome, CancellationToken ct, IReadOnlyList<TimeSpan>? retryDelays = null)
    {
        var patches = outcome.Patches;
        try
        {
            // The server resolves the hostname to the node (before, the agent looked its UUID up
            // through GET /api/v1/nodes, a user route that answers the agent key with 403)
            var payload = new
            {
                node_id = nodeId,
                scanned_at = DateTime.UtcNow.ToString("o"),
                scan = new
                {
                    status = outcome.Status,
                    result_code = outcome.ResultCode,
                    error = outcome.Error,
                    source = outcome.Source,
                    server = outcome.Server,
                    duration_seconds = outcome.DurationSeconds,
                    reboot_pending = RebootPending(),
                    policy = outcome.Plan == null ? null : new
                    {
                        drivers_excluded = outcome.Plan.DriversExcluded,
                        drivers_excluded_by = outcome.Plan.DriversExcludedBy.Select(e => new { policy = e.Policy, origin = e.Origin }).ToArray(),
                        online_blocked = outcome.Plan.OnlineBlocked,
                        blocked = outcome.Plan.Blocked,
                        // "Search anyway": searched despite "Turn off access to all Windows Update features"
                        policy_overridden = outcome.Plan.AccessPolicyOverridden,
                    },
                    // a manual "Include drivers this time" search: the server keeps its drivers although
                    // the node's setting excludes them
                    drivers_this_time = outcome.Plan?.DriversIncludedThisTime == true ? true : (bool?)null,
                },
                patches = patches.Select(p => new
                {
                    kb_id = p.KbId,
                    title = p.Title,
                    description = p.Description,
                    severity = p.Severity,
                    category = p.Category,
                    download_size_bytes = p.DownloadSizeBytes,
                    is_mandatory = p.IsMandatory,
                    update_id = p.UpdateId,
                    reboot_behavior = p.RebootBehavior,
                    superseded_ids = p.SupersededIds.Count > 0 ? p.SupersededIds : null,
                    driver = p.Driver == null ? null : new
                    {
                        hardware_id = p.Driver.HardwareId,
                        model = p.Driver.Model,
                        @class = p.Driver.Class,
                        provider = p.Driver.Provider,
                        ver_date = p.Driver.VerDate,
                    },
                }).ToArray(),
                // "Also search Microsoft Update": apart from the list (an older server ignores it)
                comparison = outcome.Comparison == null ? null : MicrosoftUpdateComparison.ToPayload(outcome.Comparison),
            };

            var config = ServiceConfig.Load();
            var result = await ScanResultUpload.SendAsync(token =>
            {
                // a new request per attempt: an HttpRequestMessage can be sent once
                var request = new HttpRequestMessage(HttpMethod.Post, $"{baseUrl}/api/v1/patches/scan-results")
                {
                    Content = JsonContent.Create(payload, options: JsonOptions)
                };
                if (!string.IsNullOrEmpty(config.InventoryApiKey))
                    request.Headers.Add("X-API-Key", config.InventoryApiKey);
                return _httpClient.SendAsync(request, token);
            }, _logger, ct, retryDelays);

            if (result == ScanUploadResult.Sent)
                _logger.LogInformation("Reported {Count} patches for {Node} (scan {Status})", patches.Count, nodeId, outcome.Status);
        }
        catch (Exception ex)
        {
            // building the report failed (the upload itself logs its own problems)
            _logger.LogError(ex, "Failed to report scan results");
        }
    }

    /// <summary>Result of one Windows Update search, reported to the server with the updates.</summary>
    private sealed class ScanOutcome
    {
        /// <summary>succeeded, partial (result code 3: succeeded with errors) or failed</summary>
        public string Status { get; set; } = "failed";
        public int? ResultCode { get; set; }
        public string? Error { get; set; }
        /// <summary>wsus or windows_update</summary>
        public string Source { get; set; } = "windows_update";
        /// <summary>WSUS server URL (WUServer policy)</summary>
        public string? Server { get; set; }
        public double DurationSeconds { get; set; }
        /// <summary>The policies the search applied (null when they could not be read)</summary>
        public UpdateSearchPlan? Plan { get; set; }
        public List<PendingPatch> Patches { get; } = new();
        /// <summary>The comparison search against Microsoft Update (asked for this search only)</summary>
        public ComparisonOutcome? Comparison { get; set; }
    }

    /// <summary>Whether Windows waits for a reboot (Microsoft.Update.SystemInfo); null if unknown</summary>
    internal static bool? RebootPending()
    {
        try
        {
            var type = Type.GetTypeFromProgID("Microsoft.Update.SystemInfo");
            if (type == null) return null;
            dynamic info = Activator.CreateInstance(type)!;
            return (bool)info.RebootRequired;
        }
        catch
        {
            return null;
        }
    }
}
