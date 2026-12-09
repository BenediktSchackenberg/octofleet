namespace OctofleetAgent.Service;

/// <summary>Result of the comparison search against Microsoft Update, reported next to the normal one</summary>
public sealed class ComparisonOutcome
{
    /// <summary>succeeded, partial (result code 3: succeeded with errors) or failed</summary>
    public string Status { get; set; } = "failed";
    /// <summary>Why it failed, as a code the server and the page translate: blocked_by_policy, no_connection,
    /// proxy, registration_failed, time_limit, error (null when it worked)</summary>
    public string? Reason { get; set; }
    /// <summary>The error as Windows gave it (HRESULT and message), or what blocked the search</summary>
    public string? Error { get; set; }
    public int? ResultCode { get; set; }
    public double DurationSeconds { get; set; }
    /// <summary>The Microsoft Update service was not registered: it was registered for this search (not with
    /// Automatic Updates) and removed again afterwards</summary>
    public bool ServiceRegistered { get; set; }
    public List<PendingPatch> Patches { get; } = new();

    public static ComparisonOutcome Failed(string reason, string error) => new() { Status = "failed", Reason = reason, Error = error };
}

/// <summary>
/// "Also search Microsoft Update (ignores WSUS)": after the normal search of a WSUS node, one more search for
/// this one manual search only - against Microsoft Update (IUpdateSearcher.ServerSelection = ssOthers with the
/// Microsoft Update service ID), with the same criteria (software, not installed, not hidden; drivers as the
/// normal search decided). It shows what Microsoft would offer beyond what WSUS approved; nothing it finds is
/// installed from Octofleet.
/// - The WSUS configuration stays as it is: no policy or registry value is changed, Automatic Updates keep
///   WSUS. When the Microsoft Update service is not registered, it is registered for the Windows Update API
///   only (AddService2 with asfAllowOnlineRegistration, without asfRegisterServiceWithAU) and removed again.
/// - It never runs past a policy that keeps the node off Microsoft Update ("Turn off access to all Windows
///   Update features", "Do not connect to any Windows Update Internet locations"): failed with that reason -
///   unless the same search was asked to ignore "Turn off access to all Windows Update features" this time
///   ("Search anyway": the plan is then not OnlineBlocked).
/// - Drivers only when the same search asked for them ("Include drivers this time", which also overrides a
///   driver policy, as for the normal search); otherwise software only - every driver Microsoft Update has
///   for the node's devices would fill the list on each comparison. On a WSUS node this is where drivers come
///   from: WSUS rarely offers any.
/// - It is bounded by the job's time limit (<see cref="Budget"/>); when it fails or runs out of time, the
///   normal search's result still counts and the comparison says why.
/// COM objects are passed as <c>dynamic</c> (plain .NET fakes in the tests), so this file is Windows-free.
/// </summary>
public static class MicrosoftUpdateComparison
{
    /// <summary>The Microsoft Update service (Windows Update plus other Microsoft products)</summary>
    public const string MicrosoftUpdateServiceId = "7971f918-a847-4430-9279-4a52d1efe18d";
    /// <summary>IUpdateSearcher.ServerSelection ssOthers: the service named by ServiceID</summary>
    public const int SsOthers = 3;
    /// <summary>IUpdateServiceManager2.AddService2 flags: asfAllowOnlineRegistration (2) only - not
    /// asfRegisterServiceWithAU (4), which would make Automatic Updates use Microsoft Update</summary>
    public const int AddServiceFlags = 2;

    /// <summary>Time kept for the upload after the searches, within the job's limit</summary>
    public static readonly TimeSpan UploadReserve = TimeSpan.FromSeconds(60);
    /// <summary>Less time than this left: the comparison is not started (a Microsoft Update search takes
    /// longer than that)</summary>
    public static readonly TimeSpan MinimumBudget = TimeSpan.FromSeconds(60);
    /// <summary>At most as long as a normal search may take</summary>
    public static readonly TimeSpan MaximumBudget = TimeSpan.FromMinutes(20);
    /// <summary>The job's limit when the job names none (the page's search job sends 1500 s, with the
    /// comparison 2700 s)</summary>
    public static readonly TimeSpan DefaultJobLimit = TimeSpan.FromSeconds(1500);

    public const string BlockedByAccessPolicy = "Blocked by policy: \"Turn off access to all Windows Update features\" is enabled - the agent does not search Microsoft Update";
    public const string BlockedByInternetPolicy = "Blocked by policy: \"Do not connect to any Windows Update Internet locations\" is enabled - the agent does not search Microsoft Update";
    public const string NotWsus = "The node does not get its updates from WSUS: its normal search already asks Windows Update / Microsoft Update";

    /// <summary>
    /// Why the comparison may not run on this node (a failed outcome), or null when it may: only on a WSUS node
    /// (otherwise the normal search already asks Microsoft), never past a policy that keeps it offline.
    /// </summary>
    public static ComparisonOutcome? NotAllowed(UpdateSearchPlan plan)
    {
        if (plan.Source != "wsus") return ComparisonOutcome.Failed("not_wsus", NotWsus);
        if (plan.OnlineBlocked) return ComparisonOutcome.Failed("blocked_by_policy", BlockedByAccessPolicy);
        if (plan.Values?.DoNotConnectToInternetLocations == 1) return ComparisonOutcome.Failed("blocked_by_policy", BlockedByInternetPolicy);
        return null;
    }

    /// <summary>The time the comparison may take: what is left of the job's limit after the normal search,
    /// less the upload, at most <see cref="MaximumBudget"/>; zero when less than <see cref="MinimumBudget"/>
    /// is left.</summary>
    public static TimeSpan Budget(TimeSpan? jobLimit, TimeSpan elapsed)
    {
        var left = (jobLimit ?? DefaultJobLimit) - elapsed - UploadReserve;
        if (left < MinimumBudget) return TimeSpan.Zero;
        return left > MaximumBudget ? MaximumBudget : left;
    }

    /// <summary>
    /// Runs <paramref name="search"/> on its own thread within <paramref name="budget"/>. A search that does
    /// not finish in time is reported as failed (time_limit); the COM call itself cannot be cancelled and ends
    /// in the background. With no budget left the search is not started.
    /// </summary>
    public static async Task<ComparisonOutcome> RunWithTimeLimitAsync(Func<ComparisonOutcome> search, TimeSpan budget, CancellationToken ct)
    {
        var stopwatch = System.Diagnostics.Stopwatch.StartNew();
        ComparisonOutcome outcome;
        if (budget <= TimeSpan.Zero)
        {
            outcome = ComparisonOutcome.Failed("time_limit", "Not started: no time left within the job's time limit after the normal search");
        }
        else
        {
            var task = Task.Run(search, CancellationToken.None);
            if (await Task.WhenAny(task, Task.Delay(budget, ct)) != task)
            {
                _ = task.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
                ct.ThrowIfCancellationRequested();
                outcome = ComparisonOutcome.Failed("time_limit", $"The Microsoft Update search did not finish within {Math.Round(budget.TotalSeconds)} s (the job's time limit)");
            }
            else
            {
                try { outcome = await task; }
                catch (Exception ex) { outcome = ComparisonOutcome.Failed(Reason(ex.HResult), Describe(ex)); }
            }
        }
        outcome.DurationSeconds = Math.Round(stopwatch.Elapsed.TotalSeconds, 1);
        return outcome;
    }

    /// <summary>
    /// The search itself (synchronous, on a COM thread): registers the Microsoft Update service when it is
    /// missing, searches with ssOthers + its service ID and the plan's criteria, reads each update as the normal
    /// search does, and removes a service it registered. Never throws: a failure is the outcome.
    /// </summary>
    /// <param name="session">Microsoft.Update.Session</param>
    /// <param name="serviceManager">Microsoft.Update.ServiceManager (null: cannot register)</param>
    public static ComparisonOutcome Search(object session, object? serviceManager, UpdateSearchPlan plan, Action<string>? log = null)
    {
        var outcome = new ComparisonOutcome();
        bool registeredHere = false;
        try
        {
            // 1. the service: registered for the API only when it is missing
            if (!IsRegistered(serviceManager, log))
            {
                if (serviceManager == null)
                    return ComparisonOutcome.Failed("registration_failed", "The Microsoft Update service is not registered and the service manager is not available");
                try
                {
                    dynamic manager = serviceManager;
                    manager.AddService2(MicrosoftUpdateServiceId, AddServiceFlags, "");
                    registeredHere = true;
                    outcome.ServiceRegistered = true;
                    log?.Invoke("Microsoft Update service registered for this search (not with Automatic Updates)");
                }
                catch (Exception ex)
                {
                    return ComparisonOutcome.Failed(Reason(ex.HResult) is "no_connection" or "proxy" or "blocked_by_policy" ? Reason(ex.HResult) : "registration_failed",
                        $"The Microsoft Update service could not be registered: {Describe(ex)}");
                }
            }

            // 2. the search against Microsoft Update: software, drivers only when asked for this time
            dynamic s = session;
            dynamic searcher = s.CreateUpdateSearcher();
            searcher.ServerSelection = SsOthers;
            searcher.ServiceID = MicrosoftUpdateServiceId;
            var criteria = Criteria(plan);
            log?.Invoke($"Comparison search against Microsoft Update ({criteria})");
            dynamic result = searcher.Search(criteria);

            outcome.ResultCode = (int)result.ResultCode;
            outcome.Status = outcome.ResultCode switch { 2 => "succeeded", 3 => "partial", _ => "failed" };
            if (outcome.Status == "failed")
            {
                outcome.Reason = "error";
                outcome.Error = $"The Microsoft Update search ended with result code {outcome.ResultCode}";
                return outcome;
            }
            foreach (object update in result.Updates)
            {
                try
                {
                    if (WindowsUpdateItems.ReadPending(update, log) is { } patch) outcome.Patches.Add(patch);
                }
                catch (Exception ex) { log?.Invoke($"Update entry not readable: {ex.Message}"); }
            }
            return outcome;
        }
        catch (Exception ex)
        {
            var failed = ComparisonOutcome.Failed(Reason(ex.HResult), Describe(ex));
            failed.ServiceRegistered = outcome.ServiceRegistered;
            return failed;
        }
        finally
        {
            // 3. leave the node as it was: a service registered here is removed again
            if (registeredHere)
            {
                try
                {
                    dynamic manager = serviceManager!;
                    manager.RemoveService(MicrosoftUpdateServiceId);
                }
                catch (Exception ex) { log?.Invoke($"Microsoft Update service not removed again: {ex.Message}"); }
            }
        }
    }

    /// <summary>The comparison's criteria: with drivers only when "Include drivers this time" was ticked for this
    /// search (it overrides a driver policy as for the normal search), else software only</summary>
    public static string Criteria(UpdateSearchPlan plan) =>
        plan.DriversIncludedThisTime ? UpdateSearchPolicy.AllUpdates : UpdateSearchPolicy.SoftwareOnly;

    /// <summary>Whether the Microsoft Update service is registered (IUpdateServiceManager.Services); an
    /// unreadable list counts as not registered</summary>
    public static bool IsRegistered(object? serviceManager, Action<string>? log = null)
    {
        if (serviceManager == null) return false;
        try
        {
            dynamic manager = serviceManager;
            object? services = (object?)manager.Services;
            if (services is System.Collections.IEnumerable items)
                foreach (object? item in items)
                {
                    if (item is null) continue;
                    dynamic service = item;
                    if (string.Equals(WindowsUpdateItems.Text((object?)service.ServiceID), MicrosoftUpdateServiceId, StringComparison.OrdinalIgnoreCase))
                        return true;
                }
        }
        catch (Exception ex) { log?.Invoke($"Update services not readable: {ex.Message}"); }
        return false;
    }

    /// <summary>A plain reason for a Windows Update error code</summary>
    public static string Reason(int hresult) => unchecked((uint)hresult) switch
    {
        // WU_E_WU_DISABLED: access to an unmanaged server is not allowed (policy)
        0x8024002E => "blocked_by_policy",
        // name not resolved, cannot connect, timeouts, connection aborted, endpoint unreachable, 503
        0x8024402C or 0x80072EE7 or 0x80072EFD or 0x80072EE2 or 0x80072EFE or 0x8024401C or 0x80240438
            or 0x80244022 or 0x8024402F or 0x80244019 => "no_connection",
        // proxy authentication required, forbidden, bad gateway, certificate / TLS interception
        0x8024401B or 0x80244018 or 0x80244021 or 0x80072F8F or 0x80072F0D or 0x8024A10A => "proxy",
        0x80070005 => "registration_failed",
        _ => "error",
    };

    public static string Describe(Exception ex) => $"0x{ex.HResult:X8}: {ex.Message}";

    /// <summary>The comparison as the scan report's "comparison" block (an older server ignores it)</summary>
    public static object ToPayload(ComparisonOutcome c) => new
    {
        status = c.Status,
        reason = c.Reason,
        error = c.Error,
        result_code = c.ResultCode,
        duration_seconds = c.DurationSeconds,
        service_registered = c.ServiceRegistered,
        updates = c.Patches.Select(p => new
        {
            kb_id = p.KbId,
            title = p.Title,
            severity = p.Severity,
            category = p.Category,
            update_id = p.UpdateId,
            release_date = p.ReleaseDate,
            reboot_behavior = p.RebootBehavior,
            driver = p.Driver == null ? null : new { model = p.Driver.Model, @class = p.Driver.Class },
        }).ToArray(),
    };
}
