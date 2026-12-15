using System.Diagnostics;
using System.Net.Http.Json;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using OctofleetAgent.Service.Screen;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The restart the agent planned (after an update installation, or a reboot job) with the device notification
/// policy the server sent: the restart toast in the signed-on user's session (Restart now / Later with the
/// allowed postpone steps), the final countdown that cannot be dismissed, and the restart at the planned time
/// - at the latest at the deadline, whether a toast was shown or not.
///
/// The card comes back by itself as a reminder 60 min before the restart and at the start of the final countdown
/// (ConfigMgr *Computer restart*: reminders). Every signed-on user gets it (one helper per session, a second Remote
/// Desktop user too); a user who signs on, reconnects to a disconnected session or unlocks later gets the card of the
/// current stage then, not only at the next one (ConfigMgr: the restart notification is shown at logon) - woken by the
/// service's session change notifications (SessionEvents), no polling (CardDelivery). While a restart is planned the
/// helper shows an Octofleet tray icon; a click reopens the card with the current plan (ConfigMgr *Software Center*: the user reopens what is planned). The
/// user may postpone, restart now or - when the policy allows - choose "Restart later myself": the planned time is
/// dropped, the restart happens at the deadline at the latest. Nothing the user does moves it past the deadline.
/// The agent sends the plan to the helper on each change; the helper waits on its pipe (no polling) and ends with
/// its tray icon when the plan is cancelled (the agent closes the connection) or the machine restarts.
///
/// The agent keeps the timer (not a Windows shutdown timer): Windows' own "You're about to be signed out" warning does
/// not appear, and a postpone moves the time. At the time it calls InitiateShutdownW (SystemRestart), forced - a
/// signed-on user or an application does not stop it (RestartCall) - so event 1074 names OctofleetAgent.Service.exe with
/// a reason code and a comment that says who and why. The plan is kept in %ProgramData%\Octofleet\restart-plan.json, so
/// an agent restart re-arms it; a boot after the plan reports "restarted". A cancel job withdraws it (and aborts a
/// restart Windows has scheduled, e.g. by shutdown.exe of an older agent). The agent reports planned, postponed, cancelled,
/// restarted and failed to the server (POST /api/v1/agent/restart/{node}).
///
/// The countdown is decided when a plan is made or resumed, never at its restart time (RestartPlan.ResumedOverdue). Every
/// change of the plan - a move, a postpone, left to the user, a failure - goes to the helper at once, so the card and the
/// tray icon always show the plan as it stands; a cancel or the restart ends the helper. A card at "0 s" either restarts
/// or shows the failure.
///
/// Idle cost: one wait on a semaphore with the time of the next step (the reminder, the start of the final
/// countdown, the restart) or a session change; no polling. Without a plan it only waits for one. Only when the agent
/// gets no session change notifications (not running as a service) it checks the sessions every 60 s while a restart
/// with a card is planned.
/// </summary>
public sealed class RestartCoordinator : BackgroundService
{
    /// <summary>The running coordinator (null off Windows and before the service starts): the job code hands its restarts to it</summary>
    public static RestartCoordinator? Current { get; private set; }

    // without session change notifications: how often the sessions are checked while a card may be due
    private static readonly TimeSpan SessionCheck = TimeSpan.FromSeconds(60);
    // a session that just signed on: a moment for its desktop before the card
    private static readonly TimeSpan AfterSignOn = TimeSpan.FromSeconds(5);

    private readonly ILogger<RestartCoordinator> _logger;
    private readonly NotifyHelperClient _helper;
    private readonly SemaphoreSlim _wake = new(0);
    private readonly object _gate = new();
    private readonly string _planPath;
    private readonly HttpClient _http = AgentHttp.Create(TimeSpan.FromSeconds(30));
    private readonly SemaphoreSlim _reportOrder = new(1, 1);
    private RestartPlan? _plan;
    // which session got the card of which stage (RestartPlan.Stages)
    private readonly CardDelivery _cards = new();
    private bool _restartNow;
    private string? _restartNowBy;
    // the card's final countdown reached the user (or the user chose Restart now): no Windows notice before the restart
    private bool _countdownSeen;
    // the kept plan this agent dropped on start (cancelled or superseded on the server): a cancel job names it
    private (string? JobId, string Reason)? _dropped;
    // the restart was initiated: later triggers (the card closing during the shutdown, the timer) do nothing
    private bool _restartStarted;
    // the screen sharing consent question waiting for its answer (one at a time)
    private string? _consentId;
    private int? _consentSession;
    private TaskCompletionSource<ToastAnswer?>? _consentAnswer;

    public RestartCoordinator(ILogger<RestartCoordinator> logger)
    {
        _logger = logger;
        _helper = new NotifyHelperClient(logger);
        _helper.Answer += OnAnswer;
        SessionEvents.Changed += OnSessionChange;
        _planPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Octofleet", "restart-plan.json");
        Current = this;
    }

    /// <summary>Plans the restart (replaces one planned before) and shows the toast when the policy says so. Returns null,
    /// or the refusal on a failover cluster node: then nothing is planned, no card appears (no countdown for a restart that
    /// will not happen) and the server gets the report blocked_cluster.</summary>
    public string? Plan(string? jobId, DateTimeOffset at, NotificationPolicy policy, string reason)
    {
        if (SystemRestart.RefusedOnCluster(RestartCaller.Coordinator, _logger) is { } refusal)
        {
            ReportBlocked(jobId, refusal);
            return refusal;
        }
        // mode "outside the PC's active hours": Windows Update's own, read now (DeadlinePlanner)
        var activeHours = policy.DeadlineMode == DeadlineMode.OutsideActiveHours ? ActiveHoursReader.Read() : null;
        var plan = RestartPlan.Create(jobId, at, policy, DateTimeOffset.UtcNow, reason == "reboot job" ? "job" : "updates", activeHours);
        lock (_gate)
        {
            _plan = plan;
            _cards.Reset();
            _restartNow = false;
            _restartNowBy = null;
            _countdownSeen = false;
            _restartStarted = false;
            _dropped = null;
            Save(plan);
        }
        _logger.LogInformation("Restart planned for {At} ({Reason}): deadline {Deadline} ({Why}), {Max} postpone(s), toast {Toast}",
            LogTime.Local(plan.RestartAt), reason, LogTime.Local(plan.Deadline), plan.DeadlineReason, plan.MaxPostpones, plan.ShowToast ? "on" : "off");
        _ = ReportAsync(plan, "planned");
        _wake.Release();
        return null;
    }

    /// <summary>A restart refused on a failover cluster node, to the server (state blocked_cluster, with the refusal as
    /// the reason; an older server answers 400 and only logs it)</summary>
    public void ReportBlocked(string? jobId, string refusal) =>
        _ = SendReportAsync(new
        {
            state = Cluster.ClusterRestartGuard.ReportState,
            reason = refusal.Length > 200 ? refusal[..200] : refusal,
            job_id = Guid.TryParse(jobId, out _) ? jobId : null,
        }, Cluster.ClusterRestartGuard.ReportState);

    /// <summary>What a cancel job withdrew: the planned restart (its job), or nothing - then the kept plan this agent
    /// dropped on start, if any (its job and why)</summary>
    public sealed record CancelOutcome(bool Withdrawn, string? JobId, string? DroppedJobId, string? DroppedReason);

    /// <summary>Withdraws the planned restart (a cancel job; <paramref name="by"/>: who created it in the console,
    /// null from an older server)</summary>
    public CancelOutcome Cancel(string? by = null)
    {
        RestartPlan? plan;
        (string? JobId, string Reason)? dropped;
        lock (_gate)
        {
            plan = _plan;
            _plan = null;
            _cards.Reset();
            _countdownSeen = false;
            dropped = _dropped;
            _dropped = null;
            // also a plan file this process did not load (a stale one of an earlier agent)
            Delete();
        }
        if (plan == null)
            return new CancelOutcome(false, null, dropped?.JobId, dropped?.Reason);
        _logger.LogInformation("Planned restart withdrawn{By} (job {Job}, it was due {At})", by == null ? "" : $" by {by}",
            plan.JobId ?? "-", LogTime.Local(plan.RestartAt));
        _helper.Disconnect();
        _ = ReportAsync(plan, "cancelled");
        _wake.Release();
        return new CancelOutcome(true, plan.JobId, null, null);
    }

    /// <summary>A notice with a close button when a user is signed on (heading null: "Updates installed"); best effort</summary>
    public async Task<bool> ShowInfoAsync(string? heading, string? text, CancellationToken ct) =>
        await _helper.SendToFirstAsync(new ToastCommand { Cmd = "info", Heading = heading, Text = text }, ct) != null;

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
            // one user answers: the first signed-on session (the console first)
            var session = await _helper.SendToFirstAsync(new ToastCommand { Cmd = "consent", Text = text, RequestId = id }, ct);
            if (session == null)
                return (false, null);
            lock (_gate)
            {
                if (_consentId == id)
                    _consentSession = session;
            }
            var finished = await Task.WhenAny(answer.Task, Task.Delay(timeout, ct));
            if (finished != answer.Task)
            {
                _logger.LogInformation("Screen sharing consent: no answer within {Seconds} s", (int)timeout.TotalSeconds);
                await _helper.SendAsync(session.Value, new ToastCommand { Cmd = "close" }, CancellationToken.None);
                return (false, null);
            }
            var result = await answer.Task;
            return (result?.Allow == true, result?.User);
        }
        finally
        {
            bool idle;
            int? session;
            lock (_gate)
            {
                session = _consentId == id ? _consentSession : null;
                if (_consentId == id)
                {
                    _consentId = null;
                    _consentAnswer = null;
                    _consentSession = null;
                }
                idle = _plan == null;
                // a planned restart shows its card again in the session that was asked
                if (session is { } asked)
                    _cards.Forget(asked);
            }
            if (idle && session is { } done)
                _helper.Disconnect(done);
            _wake.Release();
        }
    }

    private void OnAnswer(int session, ToastAnswer answer)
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
        // the new plan for the other sessions' tray icons (an open card there redraws from it)
        ToastCommand? others = null;
        lock (_gate)
        {
            // the machine is shutting down: the card closing (or anything else) changes nothing any more
            if (_restartStarted)
                return;
            if (_plan == null)
            {
                // a notice without a restart was closed: the helper's work is done, it ends with the connection
                if (answer.Type == "dismissed")
                    _helper.Disconnect(session);
                return;
            }
            // Windows refused the restart: the card says so; nothing the user chooses changes it (a new plan or a cancel does)
            if (_plan.Failed && answer.Type is not ("reopen" or "dismissed"))
            {
                _logger.LogInformation("Restart toast answer {Answer} ignored: the restart failed", answer.Type);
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
                    // the card closed; it comes back at the next stage (reminder, final countdown) - in every session
                    // that had it (the postpone counts for the plan); a user who signs on later gets the new plan's card
                    _cards.AllAt((int)next.Stage(now));
                    Save(next);
                    // the new plan for the tray icons (the card stays closed; an open one in another session redraws)
                    others = ToastMessages.Restart(next, now, card: false);
                    _logger.LogInformation("Restart postponed by {User} to {At} ({Used} of {Max} postpones used, deadline {Deadline})",
                        next.PostponedBy ?? "?", LogTime.Local(next.RestartAt), next.PostponesUsed, next.MaxPostpones, LogTime.Local(next.Deadline));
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
                    _cards.AllAt((int)left.Stage(leaveAt));
                    Save(left);
                    // the card says what this means: no planned time, the restart at the deadline at the latest
                    send = ToastMessages.Restart(left, leaveAt);
                    others = ToastMessages.Restart(left, leaveAt, card: false);
                    _logger.LogInformation("Restart left to {User}: at the latest at the deadline {Deadline}",
                        left.PostponedBy ?? "?", LogTime.Local(left.Deadline));
                    break;
                case "reopen":
                    // the tray icon was clicked: the card with the plan as it stands now
                    if (_plan.ShowToast)
                        send = ToastMessages.Restart(_plan, DateTimeOffset.UtcNow);
                    break;
                case "restart_now":
                    _logger.LogInformation("Restart now chosen by {User}", answer.User ?? "?");
                    _restartNow = true;
                    _countdownSeen = true;   // the user chose it: no Windows notice on top
                    _restartNowBy = answer.User;
                    break;
                case "dismissed":
                    _logger.LogInformation("Restart toast closed by {User}; the restart stays at {At}", answer.User ?? "?", LogTime.Local(_plan.RestartAt));
                    break;
            }
        }
        if (send != null)
            _ = _helper.SendAsync(session, send, CancellationToken.None);
        if (others != null)
            foreach (var other in _helper.ConnectedSessions().Where(s => s != session || send == null))
                _ = _helper.SendAsync(other, others, CancellationToken.None);
        if (changed != null)
            _ = ReportAsync(changed, "postponed");
        _wake.Release();
    }

    /// <summary>A user signed on, reconnected or unlocked: the card that session did not get comes now (the main loop
    /// sends it); signed off: the next user of the session gets it again</summary>
    private void OnSessionChange(SessionEvents.Kind kind, int session)
    {
        bool planned;
        lock (_gate)
        {
            planned = _plan != null;
            if (kind == SessionEvents.Kind.SignedOn || SessionEvents.IsBack(kind))
            {
                _cards.SessionBack(session);
                // the card this brings is logged with it (one line); nothing is logged when it brings none
                if (planned)
                    _cards.Woke(session, kind, DateTimeOffset.UtcNow);
            }
            else if (kind == SessionEvents.Kind.SignedOff)
                _cards.Forget(session);
        }
        if (kind == SessionEvents.Kind.SignedOff)
            _helper.Disconnect(session);
        if (!planned || kind is SessionEvents.Kind.Left or SessionEvents.Kind.SignedOff)
            return;
        _logger.LogDebug("Session {Session}: {Kind}; the restart card follows if it has not seen it", session, kind);
        if (kind == SessionEvents.Kind.SignedOn)
            _ = Task.Delay(AfterSignOn).ContinueWith(_ => _wake.Release(), TaskScheduler.Default);
        else
            _wake.Release();
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (!OperatingSystem.IsWindows())
            return;
        // read when the agent starts (and with each system inventory, and before every restart decision)
        Cluster.ClusterProbe.Refresh();
        await ResumeAsync(stoppingToken);
        while (!stoppingToken.IsCancellationRequested)
        {
            RestartPlan? plan;
            bool restartNow;
            string? restartNowBy;
            bool started;
            bool countdownSeen;
            lock (_gate)
            {
                plan = _plan;
                restartNow = _restartNow;
                restartNowBy = _restartNowBy;
                started = _restartStarted;
                countdownSeen = _countdownSeen;
            }
            if (plan == null || started || plan.Failed)
            {
                // nothing planned, the restart is under way (one shutdown call per restart), or Windows refused it (no
                // retry by itself: a new plan, a cancel or the user's own restart ends it)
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
                var moved = false;
                lock (_gate)
                {
                    if (ReferenceEquals(_plan, plan))
                    {
                        _plan = back;
                        _cards.Reset();
                        _countdownSeen = false;
                        Save(back);
                        moved = true;
                    }
                }
                if (!moved)
                    continue;
                _logger.LogInformation("The restart planned for {At} was missed (the PC was not running); now {New} ({Why})",
                    LogTime.Local(plan.RestartAt), LogTime.Local(back.RestartAt), back.DeadlineReason);
                // the card shows the new time at once (the stage below shows it again in its mode)
                SendPlan(back, now);
                _ = ReportAsync(back, "planned");
                continue;
            }
            // the restart at its time - never moved here: the countdown was decided when the plan was made or resumed
            if (plan.RestartsNow(now, restartNow))
            {
                var result = Restart(plan, restartNow ? restartNowBy ?? "the user" : null, countdownSeen);
                if (result.Ok)
                {
                    lock (_gate) { _restartStarted = true; }
                    continue;
                }
                if (result.BlockedByCluster)
                {
                    // the machine joined a cluster after the plan was made: the plan ends, the card goes away
                    Drop(plan, result.Message);
                    continue;
                }
                Fail(plan, result);
                continue;
            }
            // the first card, the reminder 60 min before, the final countdown: each once in each signed-on session; a
            // session that signs on, reconnects or unlocks later gets the current one then (OnSessionChange wakes this)
            var needed = (int)plan.Stage(now);
            if (plan.ShowToast)
            {
                var signedOn = NotifyHelperClient.SignedOnSessions();
                // nobody at a desktop: a user whose Remote Desktop session is disconnected gets it on reconnecting
                var disconnected = signedOn.Count == 0 ? ScreenHelperManager.DisconnectedUserSessions() : [];
                IReadOnlyList<int> due;
                lock (_gate)
                {
                    due = ReferenceEquals(_plan, plan) ? _cards.Due(needed, signedOn) : [];
                    // a session change that brings no card (that session had it) is not logged
                    _cards.DropTriggers(signedOn.Except(due), now);
                    if (signedOn.Count == 0 && _cards.FirstNobody(needed))
                        _logger.LogInformation("No restart card: {Why}, the restart stays at {At}",
                            CardDelivery.NoCardReason(disconnected), LogTime.Local(plan.RestartAt));
                }
                if (due.Count == 0)
                {
                    // whether this stage's card reached a user, to the node page - only when it changed
                    string? notice = null;
                    lock (_gate)
                    {
                        if (ReferenceEquals(_plan, plan))
                        {
                            var state = _cards.NoticeState(needed, signedOn.Count, disconnected.Count > 0);
                            if (_cards.NoticeChanged(state, needed))
                                notice = state;
                        }
                    }
                    if (notice != null)
                        _ = SendReportAsync(plan.NoticeReport(notice, DateTimeOffset.UtcNow), "notice");
                }
                if (due.Count > 0)
                {
                    foreach (var session in due)
                    {
                        // the sign-on, reconnect or unlock that brings the card: one line, before the helper starts
                        SessionEvents.Kind? trigger;
                        string label;
                        lock (_gate)
                        {
                            if (!ReferenceEquals(_plan, plan))
                                break;
                            trigger = _cards.TakeTrigger(session, now);
                            label = _cards.CardLabel(session, needed, now, plan.RestartAt);
                        }
                        if (trigger is { } woke)
                            _logger.LogInformation("{What} (session {Session}, {User}) - showing the restart card ({Card})",
                                SessionEvents.Describe(woke), session, ScreenHelperManager.SessionUser(session) ?? "user unknown", label);
                        var sent = await _helper.SendAsync(session, ToastMessages.Restart(plan, now), stoppingToken);
                        if (!sent)
                            _logger.LogInformation("No restart toast in session {Session} (no helper); tried again when its user signs on or unlocks, or at the next stage; the restart stays at {At}",
                                session, LogTime.Local(plan.RestartAt));
                        lock (_gate)
                        {
                            if (!ReferenceEquals(_plan, plan))
                                break;
                            if (sent)
                                _cards.Delivered(session, needed);
                            else
                                _cards.NotDelivered(session, needed);
                            // the countdown reached a user: no Windows notice on top of it
                            if (sent && needed == (int)RestartPlan.Stages.Countdown)
                                _countdownSeen = true;
                        }
                    }
                    continue;
                }
            }
            var until = plan.NextWake(now) - now;
            // no session change notifications (not running as a service): a user who signs on is seen within a minute
            if (plan.ShowToast && !SessionEvents.Available && until > SessionCheck)
                until = SessionCheck;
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
            _logger.LogInformation("Restart done (planned for {At}, booted at {Boot})", LogTime.Local(plan.RestartAt), LogTime.Local(bootTime));
            Delete();
            // after a boot the network may need a moment
            for (var attempt = 0; attempt < 5 && !await ReportAsync(plan, "restarted"); attempt++)
                await Task.Delay(TimeSpan.FromSeconds(30), ct);
            return;
        }
        // a failover cluster node never restarts by Octofleet: the kept plan ends here, no card
        if (SystemRestart.RefusedOnCluster(RestartCaller.Coordinator, _logger) is { } refusal)
        {
            _logger.LogWarning("Kept restart plan dropped (planned for {At}, job {Job}): cluster node", LogTime.Local(plan.RestartAt), plan.JobId ?? "-");
            Delete();
            ReportBlocked(plan.JobId, refusal);
            return;
        }
        // before anything happens: is it still the node's restart? (cancelled or superseded meanwhile, e.g. while an
        // agent version without the coordinator ran; unknown; a stale file nobody can confirm)
        var status = await CheckWithServerAsync(plan, ct);
        var (keep, why) = plan.ResumeDecision(status, DateTimeOffset.UtcNow);
        if (!keep)
        {
            _logger.LogWarning("Kept restart plan dropped (planned for {At}, job {Job}): {Reason}", LogTime.Local(plan.RestartAt), plan.JobId ?? "-", why);
            lock (_gate)
            {
                _dropped = (plan.JobId, why ?? "dropped");
            }
            Delete();
            await ReportAsync(plan, "cancelled", why);
            return;
        }
        var now = DateTimeOffset.UtcNow;
        _logger.LogInformation("Planned restart resumed: {At} (server: {Status}){Failed}", LogTime.Local(plan.RestartAt), status ?? "not reachable",
            plan.Failed ? $"; it failed at {LogTime.Local(plan.FailedAt)} ({plan.FailedError}) - not tried again" : "");
        // overdue (the agent was not running at its time): the card's full final countdown from now, never at once - the
        // only time a plan moves for its countdown
        var overdue = plan.Failed || !plan.Due(now) ? null
            : plan.AfterAbsence(now, null, plan.DeadlineMode == DeadlineMode.OutsideActiveHours ? ActiveHoursReader.Read() : null)
              ?? plan.ResumedOverdue(now);
        if (overdue != null)
        {
            _logger.LogInformation("The kept plan was overdue (planned for {At}): restart at {New}, after the full {Minutes} min countdown",
                LogTime.Local(plan.RestartAt), LogTime.Local(overdue.RestartAt), overdue.FinalCountdownMinutes);
            plan = overdue;
            Save(plan);
            _ = ReportAsync(plan, "planned");
        }
        lock (_gate)
        {
            _plan ??= plan;
        }
    }

    /// <summary>The restart, once, forced (RestartCall.Flags): at once when the card's countdown reached the user or the
    /// user chose Restart now; else after Windows' own 60 s notice (nobody saw a countdown). The result says whether
    /// Windows took it (InitiateShutdownW, or shutdown.exe after it failed).</summary>
    private SystemRestart.Result Restart(RestartPlan plan, string? restartNowBy, bool countdownSeen)
    {
        // event 1074 names the agent, the reason and who/why: "Octofleet: restart planned by admin (job ...), postponed 1 time"
        var comment = plan.Comment(DateTimeOffset.UtcNow, restartNowBy);
        var grace = RestartCall.CoordinatorGrace(countdownSeen);
        var result = SystemRestart.Restart(grace, comment, plan.Reason == "job" ? RestartCause.Admin : RestartCause.Updates,
            RestartCaller.Coordinator, _logger, out _);
        _logger.LogInformation("Restarting now (planned for {At}, in {Seconds} s): {Result}", LogTime.Local(plan.RestartAt), grace, result);
        return result;
    }

    /// <summary>The plan ends without a restart (a failover cluster node): deleted, the helper and its card end, the server
    /// gets blocked_cluster</summary>
    private void Drop(RestartPlan plan, string refusal)
    {
        lock (_gate)
        {
            if (!ReferenceEquals(_plan, plan))
                return;
            _plan = null;
            _cards.Reset();
            _restartNow = false;
            _countdownSeen = false;
            Delete();
        }
        _helper.Disconnect();
        ReportBlocked(plan.JobId, refusal);
    }

    /// <summary>Windows refused the restart (and shutdown.exe after it): the plan stays, marked failed; the server shows
    /// "Restart failed on ... at ...: error" (report failed), the card "Restart failed - contact your administrator".
    /// No retry by itself: a new plan, a cancel or the user's own restart ends it.</summary>
    private void Fail(RestartPlan plan, SystemRestart.Result result)
    {
        var now = DateTimeOffset.UtcNow;
        var failed = plan.WithFailure(now, result.Error, result.Message);
        lock (_gate)
        {
            if (!ReferenceEquals(_plan, plan))
                return;
            _plan = failed;
            _restartNow = false;
            Save(failed);
        }
        _logger.LogError("Restart failed (planned for {At}, job {Job}): {Error}; reported to the server, not tried again by itself",
            LogTime.Local(plan.RestartAt), plan.JobId ?? "-", result);
        _ = ReportAsync(failed, "failed");
        SendPlan(failed, now, card: true);
    }

    /// <summary>The plan as it stands now to the helper: the tray icon's text, and an open card redraws from it
    /// (<paramref name="card"/>: show the card too). Best effort; nobody signed on - nothing to show.</summary>
    private void SendPlan(RestartPlan plan, DateTimeOffset now, bool card = false)
    {
        if (!plan.ShowToast)
            return;
        // the card to every signed-on user; the plan alone to the helpers that run (their tray icon and open card)
        var command = ToastMessages.Restart(plan, now, card);
        foreach (var session in card ? NotifyHelperClient.SignedOnSessions() : _helper.ConnectedSessions())
            _ = _helper.SendAsync(session, command, CancellationToken.None);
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

    private Task<bool> ReportAsync(RestartPlan plan, string state, string? reason = null) =>
        SendReportAsync(plan.Report(state, reason), state);

    /// <summary>POST /api/v1/agent/restart/{node}: one report at a time, in the order they were made (a notice report
    /// never overtakes the plan it is about)</summary>
    private async Task<bool> SendReportAsync(object body, string state)
    {
        await _reportOrder.WaitAsync();
        try
        {
            var config = ServiceConfig.Load();
            var baseUrl = config.InventoryApiUrl?.TrimEnd('/');
            if (string.IsNullOrEmpty(baseUrl) || string.IsNullOrEmpty(config.InventoryApiKey))
                return false;
            var nodeId = $"win-{Environment.MachineName.ToLowerInvariant()}";
            using var request = new HttpRequestMessage(HttpMethod.Post, $"{baseUrl}/api/v1/agent/restart/{Uri.EscapeDataString(nodeId)}")
            {
                Content = JsonContent.Create(body),
            };
            request.Headers.Add("X-API-Key", config.InventoryApiKey);
            using var response = await _http.SendAsync(request);
            // an older server does not know the notice report (400): nothing to show there, not a problem
            if (!response.IsSuccessStatusCode && state == "notice")
                _logger.LogDebug("Restart notice report refused: {Status} (an older server)", (int)response.StatusCode);
            else if (!response.IsSuccessStatusCode)
                _logger.LogWarning("Restart report ({State}) refused: {Status}", state, (int)response.StatusCode);
            // 404: an older server without the route - nothing to retry
            return response.IsSuccessStatusCode || response.StatusCode == System.Net.HttpStatusCode.NotFound;
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException)
        {
            _logger.LogWarning("Restart report ({State}) not sent: {Error}", state, ex.Message);
            return false;
        }
        finally
        {
            _reportOrder.Release();
        }
    }

    public override void Dispose()
    {
        SessionEvents.Changed -= OnSessionChange;
        _helper.Dispose();
        _http.Dispose();
        base.Dispose();
    }
}
