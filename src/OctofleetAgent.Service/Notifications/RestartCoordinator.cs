using System.Diagnostics;
using System.Net.Http.Json;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The restart the agent planned (after an update installation, or a reboot job) with the device notification
/// policy the server sent: the restart toast in the signed-on user's session (Restart now / Later with the
/// allowed postpone steps), the final countdown that cannot be dismissed, and the restart at the planned time
/// - at the latest at the deadline, whether a toast was shown or not.
///
/// The card comes back by itself as a reminder 60 min before the restart and at the start of the final countdown
/// (ConfigMgr *Computer restart*: reminders). While a restart is planned the helper shows an Octofleet tray icon; a
/// click reopens the card with the current plan (ConfigMgr *Software Center*: the user reopens what is planned). The
/// user may postpone, restart now or - when the policy allows - choose "Restart later myself": the planned time is
/// dropped, the restart happens at the deadline at the latest. Nothing the user does moves it past the deadline.
/// The agent sends the plan to the helper on each change; the helper waits on its pipe (no polling) and ends with
/// its tray icon when the plan is cancelled (the agent closes the connection) or the machine restarts.
///
/// The agent keeps the timer (not a Windows shutdown timer): Windows' own "You're about to be signed out" warning does
/// not appear, and a postpone moves the time. At the time it calls InitiateShutdownW (SystemRestart), so event 1074
/// names OctofleetAgent.Service.exe with a reason code and a comment that says who and why. The plan is kept in %ProgramData%\Octofleet\restart-plan.json, so
/// an agent restart re-arms it; a boot after the plan reports "restarted". A cancel job withdraws it (and aborts a
/// restart Windows has scheduled, e.g. by shutdown.exe of an older agent). The agent reports planned, postponed, cancelled
/// and restarted to the server (POST /api/v1/agent/restart/{node}).
///
/// Idle cost: one wait on a semaphore with the time of the next step (the reminder, the start of the final
/// countdown, the restart); no polling. Without a plan it only waits for one.
/// </summary>
public sealed class RestartCoordinator : BackgroundService
{
    /// <summary>The running coordinator (null off Windows and before the service starts): the job code hands its restarts to it</summary>
    public static RestartCoordinator? Current { get; private set; }

    // the card shown for the plan: none yet, or the stage (RestartPlan.Stages) it was shown for
    private const int NotShown = -1;

    private readonly ILogger<RestartCoordinator> _logger;
    private readonly NotifyHelperClient _helper;
    private readonly SemaphoreSlim _wake = new(0);
    private readonly object _gate = new();
    private readonly string _planPath;
    private readonly HttpClient _http = AgentHttp.Create(TimeSpan.FromSeconds(30));
    private RestartPlan? _plan;
    private int _shown = NotShown;
    private bool _restartNow;
    private string? _restartNowBy;
    // when this plan's final countdown began (the card in countdown mode, shown or not): the restart waits its full length
    private DateTimeOffset? _countdownSince;
    // the restart was initiated: later triggers (the card closing during the shutdown, the timer) do nothing
    private bool _restartStarted;
    // the screen sharing consent question waiting for its answer (one at a time)
    private string? _consentId;
    private TaskCompletionSource<ToastAnswer?>? _consentAnswer;

    public RestartCoordinator(ILogger<RestartCoordinator> logger)
    {
        _logger = logger;
        _helper = new NotifyHelperClient(logger);
        _helper.Answer += OnAnswer;
        _planPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Octofleet", "restart-plan.json");
        Current = this;
    }

    /// <summary>Plans the restart (replaces one planned before) and shows the toast when the policy says so</summary>
    public void Plan(string? jobId, DateTimeOffset at, NotificationPolicy policy, string reason)
    {
        // mode "outside the PC's active hours": Windows Update's own, read now (DeadlinePlanner)
        var activeHours = policy.DeadlineMode == DeadlineMode.OutsideActiveHours ? ActiveHoursReader.Read() : null;
        var plan = RestartPlan.Create(jobId, at, policy, DateTimeOffset.UtcNow, reason == "reboot job" ? "job" : "updates", activeHours);
        lock (_gate)
        {
            _plan = plan;
            _shown = NotShown;
            _restartNow = false;
            _restartNowBy = null;
            _countdownSince = null;
            _restartStarted = false;
            Save(plan);
        }
        _logger.LogInformation("Restart planned for {At:u} ({Reason}): deadline {Deadline:u} ({Why}), {Max} postpone(s), toast {Toast}",
            plan.RestartAt, reason, plan.Deadline, plan.DeadlineReason, plan.MaxPostpones, plan.ShowToast ? "shown" : "hidden");
        _ = ReportAsync(plan, "planned");
        _wake.Release();
    }

    /// <summary>Withdraws the planned restart (a cancel job); true when there was one</summary>
    public bool Cancel()
    {
        RestartPlan? plan;
        lock (_gate)
        {
            plan = _plan;
            _plan = null;
            _shown = NotShown;
            _countdownSince = null;
            // also a plan file this process did not load (a stale one of an earlier agent)
            Delete();
        }
        if (plan == null)
            return false;
        _logger.LogInformation("Planned restart withdrawn (it was due {At:u})", plan.RestartAt);
        _helper.Disconnect();
        _ = ReportAsync(plan, "cancelled");
        _wake.Release();
        return true;
    }

    /// <summary>A notice with a close button when a user is signed on (heading null: "Updates installed"); best effort</summary>
    public Task<bool> ShowInfoAsync(string? heading, string? text, CancellationToken ct) =>
        _helper.SendAsync(new ToastCommand { Cmd = "info", Heading = heading, Text = text }, ct);

    /// <summary>
    /// Asks the signed-on user whether an administrator may view the screen (device notifications: screen sharing
    /// consent required), with the same toast as the restart: Allow / Deny, closing it denies. Returns the answer;
    /// Allow false when nobody is signed on, the toast could not be shown or the user did not answer in time. The
    /// toast shares the restart toast's place: a planned restart's toast comes back afterwards.
    /// </summary>
    public async Task<(bool Allow, string? User)> AskConsentAsync(string? text, TimeSpan timeout, CancellationToken ct)
    {
        var id = Guid.NewGuid().ToString("N");
        var answer = new TaskCompletionSource<ToastAnswer?>(TaskCreationOptions.RunContinuationsAsynchronously);
        lock (_gate)
        {
            _consentAnswer?.TrySetResult(null);   // an older question is withdrawn
            _consentId = id;
            _consentAnswer = answer;
        }
        try
        {
            if (!await _helper.SendAsync(new ToastCommand { Cmd = "consent", Text = text, RequestId = id }, ct))
                return (false, null);
            var finished = await Task.WhenAny(answer.Task, Task.Delay(timeout, ct));
            if (finished != answer.Task)
            {
                _logger.LogInformation("Screen sharing consent: no answer within {Seconds} s", (int)timeout.TotalSeconds);
                await _helper.SendAsync(new ToastCommand { Cmd = "close" }, CancellationToken.None);
                return (false, null);
            }
            var result = await answer.Task;
            return (result?.Allow == true, result?.User);
        }
        finally
        {
            bool idle;
            lock (_gate)
            {
                if (_consentId == id)
                {
                    _consentId = null;
                    _consentAnswer = null;
                }
                idle = _plan == null;
                _shown = NotShown;   // a planned restart shows its card again
            }
            if (idle)
                _helper.Disconnect();
            _wake.Release();
        }
    }

    private void OnAnswer(ToastAnswer answer)
    {
        if (answer.Type == "consent")
        {
            lock (_gate)
            {
                if (_consentAnswer != null && answer.RequestId == _consentId)
                    _consentAnswer.TrySetResult(answer);
            }
            return;
        }
        RestartPlan? changed = null;
        ToastCommand? send = null;
        lock (_gate)
        {
            // the machine is shutting down: the card closing (or anything else) changes nothing any more
            if (_restartStarted)
                return;
            if (_plan == null)
            {
                // a notice without a restart was closed: the helper's work is done, it ends with the connection
                if (answer.Type == "dismissed")
                    _helper.Disconnect();
                return;
            }
            switch (answer.Type)
            {
                case "postpone":
                    var next = _plan.Postpone(answer.Minutes, answer.User, DateTimeOffset.UtcNow);
                    if (next == null)
                    {
                        _logger.LogWarning("Postpone by {Minutes} min refused (not allowed now)", answer.Minutes);
                        break;
                    }
                    _plan = changed = next;
                    var now = DateTimeOffset.UtcNow;
                    // the card closed; it comes back at the next stage (reminder, final countdown)
                    _shown = (int)next.Stage(now);
                    Save(next);
                    // the new plan for the tray icon (the card stays closed)
                    send = ToastMessages.Restart(next, now, card: false);
                    _logger.LogInformation("Restart postponed by {User} to {At:u} ({Used} of {Max} postpones used, deadline {Deadline:u})",
                        next.PostponedBy ?? "?", next.RestartAt, next.PostponesUsed, next.MaxPostpones, next.Deadline);
                    break;
                case "leave_to_user":
                    var leaveAt = DateTimeOffset.UtcNow;
                    var left = _plan.LeaveToUser(answer.User, leaveAt);
                    if (left == null)
                    {
                        _logger.LogWarning("Restart later myself refused (not allowed now)");
                        break;
                    }
                    _plan = changed = left;
                    _shown = (int)left.Stage(leaveAt);
                    Save(left);
                    // the card says what this means: no planned time, the restart at the deadline at the latest
                    send = ToastMessages.Restart(left, leaveAt);
                    _logger.LogInformation("Restart left to {User}: at the latest at the deadline {Deadline:u}",
                        left.PostponedBy ?? "?", left.Deadline);
                    break;
                case "reopen":
                    // the tray icon was clicked: the card with the plan as it stands now
                    if (_plan.ShowToast)
                        send = ToastMessages.Restart(_plan, DateTimeOffset.UtcNow);
                    break;
                case "restart_now":
                    _logger.LogInformation("Restart now chosen by {User}", answer.User ?? "?");
                    _restartNow = true;
                    _restartNowBy = answer.User;
                    break;
                case "dismissed":
                    _logger.LogInformation("Restart toast closed by {User}; the restart stays at {At:u}", answer.User ?? "?", _plan.RestartAt);
                    break;
            }
        }
        if (send != null)
            _ = _helper.SendAsync(send, CancellationToken.None);
        if (changed != null)
            _ = ReportAsync(changed, "postponed");
        _wake.Release();
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (!OperatingSystem.IsWindows())
            return;
        await ResumeAsync(stoppingToken);
        while (!stoppingToken.IsCancellationRequested)
        {
            RestartPlan? plan;
            bool restartNow;
            string? restartNowBy;
            int shown;
            bool started;
            DateTimeOffset? countdownSince;
            lock (_gate)
            {
                plan = _plan;
                restartNow = _restartNow;
                restartNowBy = _restartNowBy;
                shown = _shown;
                started = _restartStarted;
                countdownSince = _countdownSince;
            }
            if (plan == null || started)
            {
                // nothing planned, or the restart is under way: one shutdown call per restart, nothing more
                await _wake.WaitAsync(stoppingToken);
                continue;
            }
            var now = DateTimeOffset.UtcNow;
            AgentHeartbeat.Touch(now);
            // the PC was not running at the restart time (asleep, hibernated): the grace period after a long absence
            // at the deadline, else as soon as it is back - the final countdown first, as usual (DeadlinePlanner)
            if (!restartNow && plan.Due(now)
                && plan.AfterAbsence(now, AgentHeartbeat.OfflineSince(plan.RestartAt),
                       plan.DeadlineMode == DeadlineMode.OutsideActiveHours ? ActiveHoursReader.Read() : null) is { } back)
            {
                lock (_gate)
                {
                    if (ReferenceEquals(_plan, plan))
                    {
                        _plan = back;
                        _shown = NotShown;
                        _countdownSince = null;
                        Save(back);
                    }
                }
                _logger.LogInformation("The restart planned for {At:u} was missed (the PC was not running); now {New:u} ({Why})",
                    plan.RestartAt, back.RestartAt, back.DeadlineReason);
                _ = ReportAsync(back, "planned");
                continue;
            }
            if (plan.InFinalCountdown(now) && countdownSince == null)
            {
                lock (_gate)
                {
                    if (ReferenceEquals(_plan, plan))
                        _countdownSince = countdownSince = now;
                }
            }
            // never a restart without the card's full final countdown (an overdue plan, a missed reminder)
            if (!restartNow && plan.Due(now) && plan.WithFullCountdown(now, countdownSince) is { } full)
            {
                lock (_gate)
                {
                    if (ReferenceEquals(_plan, plan))
                    {
                        _plan = full;
                        Save(full);
                    }
                }
                _logger.LogInformation("Restart moved to {At:u}: the final countdown runs its full {Minutes} min first",
                    full.RestartAt, full.FinalCountdownMinutes);
                continue;
            }
            if (restartNow || plan.Due(now))
            {
                if (Restart(plan, restartNow ? restartNowBy ?? "the user" : null))
                {
                    lock (_gate) { _restartStarted = true; }
                    continue;
                }
                // not initiated (an error): try again in a minute
                await WaitAsync(TimeSpan.FromMinutes(1), stoppingToken);
                continue;
            }
            // the first card, the reminder 60 min before, the final countdown: each once
            var needed = (int)plan.Stage(now);
            if (shown < needed)
            {
                var sent = plan.ShowToast && await _helper.SendAsync(ToastMessages.Restart(plan, now), stoppingToken);
                if (plan.ShowToast && !sent)
                    _logger.LogInformation("No restart toast (nobody signed on or no helper); the restart stays at {At:u}", plan.RestartAt);
                // not sent (nobody signed on): tried again at the next phase, the restart stays on time
                lock (_gate)
                {
                    if (ReferenceEquals(_plan, plan))
                        _shown = needed;
                }
                continue;
            }
            var until = plan.NextWake(now) - now;
            await WaitAsync(until < TimeSpan.Zero ? TimeSpan.Zero : until, stoppingToken);
        }
    }

    private async Task WaitAsync(TimeSpan delay, CancellationToken ct)
    {
        // Task.Delay takes at most ~49 days; a plan is at most two weeks ahead
        if (delay > TimeSpan.FromDays(30)) delay = TimeSpan.FromDays(30);
        await _wake.WaitAsync(delay, ct);
    }

    /// <summary>The plan from before the agent's restart: report the restart when the machine booted since, else re-arm</summary>
    private async Task ResumeAsync(CancellationToken ct)
    {
        RestartPlan? plan = null;
        try
        {
            if (File.Exists(_planPath))
                plan = RestartPlan.FromJson(await File.ReadAllTextAsync(_planPath, ct));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            _logger.LogWarning("Restart plan not readable: {Error}", ex.Message);
        }
        if (plan == null)
        {
            Delete();
            return;
        }
        var bootTime = DateTimeOffset.UtcNow - TimeSpan.FromMilliseconds(Environment.TickCount64);
        if (plan.RestartedBy(bootTime))
        {
            _logger.LogInformation("Restart done (planned for {At:u}, booted at {Boot:u})", plan.RestartAt, bootTime);
            Delete();
            // after a boot the network may need a moment
            for (var attempt = 0; attempt < 5 && !await ReportAsync(plan, "restarted"); attempt++)
                await Task.Delay(TimeSpan.FromSeconds(30), ct);
            return;
        }
        // before anything happens: is it still the node's restart? (cancelled or superseded meanwhile, e.g. while an
        // agent version without the coordinator ran; unknown; a stale file nobody can confirm)
        var status = await CheckWithServerAsync(plan, ct);
        var (keep, why) = plan.ResumeDecision(status, DateTimeOffset.UtcNow);
        if (!keep)
        {
            _logger.LogWarning("Kept restart plan dropped (planned for {At:u}, job {Job}): {Reason}", plan.RestartAt, plan.JobId ?? "-", why);
            Delete();
            await ReportAsync(plan, "cancelled", why);
            return;
        }
        lock (_gate)
        {
            _plan ??= plan;
        }
        _logger.LogInformation("Planned restart resumed: {At:u} (server: {Status})", plan.RestartAt, status ?? "not reachable");
    }

    /// <summary>The restart, once: at once - the card's final countdown ran its full length before (WithFullCountdown),
    /// or the user chose Restart now; nobody signed on: after the countdown too. True when Windows took it.</summary>
    private bool Restart(RestartPlan plan, string? restartNowBy)
    {
        // event 1074 names the agent, the reason and who/why: "Octofleet: restart planned by admin (job ...), postponed 1 time"
        var comment = plan.Comment(DateTimeOffset.UtcNow, restartNowBy);
        var result = SystemRestart.Restart(0, comment, plan.Reason == "job" ? RestartCause.Admin : RestartCause.Updates,
            _logger, out _);
        _logger.LogInformation("Restarting now (planned for {At:u}): {Result}", plan.RestartAt, result);
        return result.Ok;
    }

    private void Save(RestartPlan plan)
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(_planPath)!);
            File.WriteAllText(_planPath, plan.ToJson());
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            _logger.LogWarning("Restart plan not saved (an agent restart forgets it): {Error}", ex.Message);
        }
    }

    private void Delete()
    {
        try { File.Delete(_planPath); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { _logger.LogDebug("Restart plan not deleted: {Error}", ex.Message); }
    }

    /// <summary>GET /api/v1/agent/restart/{node}?job_id=: current, cancelled, superseded or unknown; null when the
    /// server cannot be reached or does not know the route (an older server)</summary>
    private async Task<string?> CheckWithServerAsync(RestartPlan plan, CancellationToken ct)
    {
        try
        {
            var config = ServiceConfig.Load();
            var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
            if (string.IsNullOrEmpty(baseUrl) || string.IsNullOrEmpty(config.InventoryApiKey))
                return null;
            var nodeId = $"win-{Environment.MachineName.ToLowerInvariant()}";
            var url = $"{baseUrl}/api/v1/agent/restart/{Uri.EscapeDataString(nodeId)}"
                      + (plan.JobId is { } job ? $"?job_id={Uri.EscapeDataString(job)}" : "");
            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            request.Headers.Add("X-API-Key", config.InventoryApiKey);
            using var response = await _http.SendAsync(request, ct);
            if (!response.IsSuccessStatusCode)
                return null;
            var answer = await response.Content.ReadFromJsonAsync<System.Text.Json.JsonElement>(cancellationToken: ct);
            return answer.TryGetProperty("status", out var s) && s.ValueKind == System.Text.Json.JsonValueKind.String ? s.GetString() : null;
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or System.Text.Json.JsonException
                                       or NotSupportedException)
        {
            _logger.LogWarning("Restart plan not checked with the server: {Error}", ex.Message);
            return null;
        }
    }

    private async Task<bool> ReportAsync(RestartPlan plan, string state, string? reason = null)
    {
        try
        {
            var config = ServiceConfig.Load();
            var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
            if (string.IsNullOrEmpty(baseUrl) || string.IsNullOrEmpty(config.InventoryApiKey))
                return false;
            var nodeId = $"win-{Environment.MachineName.ToLowerInvariant()}";
            using var request = new HttpRequestMessage(HttpMethod.Post, $"{baseUrl}/api/v1/agent/restart/{Uri.EscapeDataString(nodeId)}")
            {
                Content = JsonContent.Create(plan.Report(state, reason)),
            };
            request.Headers.Add("X-API-Key", config.InventoryApiKey);
            using var response = await _http.SendAsync(request);
            if (!response.IsSuccessStatusCode)
                _logger.LogWarning("Restart report ({State}) refused: {Status}", state, (int)response.StatusCode);
            // 404: an older server without the route - nothing to retry
            return response.IsSuccessStatusCode || response.StatusCode == System.Net.HttpStatusCode.NotFound;
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException)
        {
            _logger.LogWarning("Restart report ({State}) not sent: {Error}", state, ex.Message);
            return false;
        }
    }

    public override void Dispose()
    {
        _helper.Dispose();
        _http.Dispose();
        base.Dispose();
    }
}
