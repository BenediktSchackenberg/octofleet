using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// A restart the agent has planned (after an update installation or for a reboot job) and what the
/// signed-on user may still do about it. Pure logic, tested off Windows; RestartCoordinator keeps the
/// timer, the toast and the reports.
///
/// - The deadline is <see cref="NotificationPolicy.DeadlineHours"/> after the first planned time (Intune:
///   deadline), moved by the deadline mode (DeadlinePlanner: outside the PC's active hours, in a maintenance window);
///   a postpone never goes past it. A PC that was not running at the restart time gets the grace period or restarts
///   as soon as it is back (<see cref="Returned"/>).
/// - The last <see cref="NotificationPolicy.FinalCountdownMinutes"/> before the restart are the final
///   countdown (ConfigMgr: 15 min): it cannot be dismissed or postponed.
/// - A postpone of N minutes moves the planned restart N minutes later (from now, once the planned time has
///   passed), offered only when that is not past the deadline, and only while postpones are left.
/// - "Restart later myself" (<see cref="NotificationPolicy.UserCancel"/>; ConfigMgr: user can snooze, Intune: the
///   user restarts within the grace period): the planned time is dropped and the restart moves to the deadline -
///   the final countdown before it as usual. Nothing the user does moves it past the deadline.
/// - Reminders (ConfigMgr *Computer restart*): the card comes back <see cref="ReminderMinutes"/> before the restart
///   and at the start of the final countdown (<see cref="Stage"/>).
/// - Hidden notifications change nothing of this: the restart happens on time.
/// </summary>
public sealed record RestartPlan
{
    public string? JobId { get; init; }
    /// <summary>The first planned time: the deadline counts from it</summary>
    public DateTimeOffset PlannedAt { get; init; }
    /// <summary>When the machine restarts (after postpones: the new time)</summary>
    public DateTimeOffset RestartAt { get; init; }
    public DateTimeOffset Deadline { get; init; }
    public int PostponesUsed { get; init; }
    public int MaxPostpones { get; init; }
    public IReadOnlyList<int> Steps { get; init; } = Array.Empty<int>();
    public int FinalCountdownMinutes { get; init; } = 15;
    /// <summary>The restart toast is shown (false: hidden by the policy - the restart still happens on time)</summary>
    public bool ShowToast { get; init; } = true;
    /// <summary>Why: "updates" (after an update installation) or "job" (a reboot job); the toast's heading follows it</summary>
    public string Reason { get; init; } = "updates";
    /// <summary>The admin's text for the toast (null: built-in)</summary>
    public string? Text { get; init; }
    public string? PostponedBy { get; init; }
    public DateTimeOffset? PostponedAt { get; init; }
    /// <summary>The user may drop the planned time and restart by themselves, at the latest at the deadline</summary>
    public bool UserCancel { get; init; }
    /// <summary>The user chose "Restart later myself": <see cref="RestartAt"/> is the deadline</summary>
    public bool LeftToUser { get; init; }
    /// <summary>Who created the job in the console (a reboot job; null: unknown or an update installation)</summary>
    public string? RequestedBy { get; init; }
    /// <summary>Why the deadline is when it is (DeadlineChoice: deadline, active_hours, maintenance_window, no_window,
    /// grace, back_online)</summary>
    public string DeadlineReason { get; init; } = DeadlineChoice.AtDeadline;
    public DeadlineMode DeadlineMode { get; init; }
    public int GraceHours { get; init; } = 24;
    public int AwayHours { get; init; } = 24;
    public IReadOnlyList<MaintenanceWindow> MaintenanceWindows { get; init; } = Array.Empty<MaintenanceWindow>();
    /// <summary>The PC was not running at the restart time and the plan was moved for its return (once)</summary>
    public bool Returned { get; init; }
    /// <summary>When the agent made the plan: a boot after it means the restart happened</summary>
    public DateTimeOffset CreatedAt { get; init; }

    /// <summary>At the earliest this far ahead, so the job result reaches the server first</summary>
    public static readonly TimeSpan MinDelay = TimeSpan.FromSeconds(60);

    /// <summary>The card comes back this long before the restart as a reminder (when the final countdown is shorter)</summary>
    public const int ReminderMinutes = 60;

    /// <summary>What the card shows at a time: the first notice, the reminder, the final countdown</summary>
    public enum Stages { Notice = 0, Reminder = 1, Countdown = 2 }

    [JsonIgnore]
    public TimeSpan FinalCountdown => TimeSpan.FromMinutes(FinalCountdownMinutes);

    /// <summary>A restart is late by this much when the agent was not running at its time (asleep, hibernated)</summary>
    public static readonly TimeSpan LateAfter = TimeSpan.FromMinutes(2);

    /// <param name="activeHours">The PC's active hours (deadline mode outside_active_hours; null: Windows' default)</param>
    /// <param name="local">The PC's time zone (null: the local one)</param>
    public static RestartPlan Create(string? jobId, DateTimeOffset requestedAt, NotificationPolicy policy, DateTimeOffset now,
        string reason = "updates", ActiveHours? activeHours = null, TimeZoneInfo? local = null)
    {
        var at = requestedAt < now + MinDelay ? now + MinDelay : requestedAt;
        var deadline = DeadlinePlanner.Effective(at + TimeSpan.FromHours(policy.DeadlineHours), policy.DeadlineMode, activeHours,
            policy.MaintenanceWindows, local ?? TimeZoneInfo.Local);
        return new RestartPlan
        {
            JobId = jobId,
            PlannedAt = at,
            RestartAt = at,
            Deadline = deadline.At,
            DeadlineReason = deadline.Reason,
            DeadlineMode = policy.DeadlineMode,
            GraceHours = policy.GraceHours,
            AwayHours = policy.AwayHours,
            MaintenanceWindows = policy.MaintenanceWindows,
            MaxPostpones = policy.MaxPostpones,
            Steps = policy.PostponeSteps.ToArray(),
            FinalCountdownMinutes = policy.FinalCountdownMinutes,
            ShowToast = policy.Restart.Show,
            UserCancel = policy.UserCancel,
            Text = policy.Restart.Text,
            Reason = reason,
            RequestedBy = policy.RequestedBy,
            CreatedAt = now,
        };
    }

    public bool InFinalCountdown(DateTimeOffset now) => RestartAt - now <= FinalCountdown;

    public bool Due(DateTimeOffset now) => now >= RestartAt;

    public int PostponesLeft => Math.Max(0, MaxPostpones - PostponesUsed);

    /// <summary>The time a postpone step counts from: the planned restart (or now, once it has passed)</summary>
    public DateTimeOffset PostponeBase(DateTimeOffset now) => RestartAt > now ? RestartAt : now;

    /// <summary>The postpone steps (minutes) the user may choose now: each moves the planned restart that much
    /// later; empty in the final countdown, without postpones left, or for steps that would pass the deadline</summary>
    public IReadOnlyList<int> AvailableSteps(DateTimeOffset now)
    {
        if (PostponesLeft == 0 || InFinalCountdown(now))
            return Array.Empty<int>();
        var from = PostponeBase(now);
        return Steps.Where(m => from.AddMinutes(m) <= Deadline).ToArray();
    }

    /// <summary>The plan after the user postponed by <paramref name="minutes"/>; null when that step is not allowed now</summary>
    public RestartPlan? Postpone(int minutes, string? user, DateTimeOffset now)
    {
        if (!AvailableSteps(now).Contains(minutes))
            return null;
        return this with
        {
            RestartAt = PostponeBase(now).AddMinutes(minutes),
            PostponesUsed = PostponesUsed + 1,
            PostponedBy = string.IsNullOrWhiteSpace(user) ? null : user.Trim(),
            PostponedAt = now,
        };
    }

    /// <summary>The user may choose "Restart later myself" now: allowed by the policy, not chosen yet, before the
    /// final countdown and while the planned time is before the deadline</summary>
    public bool CanLeaveToUser(DateTimeOffset now) =>
        UserCancel && !LeftToUser && !InFinalCountdown(now) && RestartAt < Deadline;

    /// <summary>The plan after "Restart later myself": the planned time is dropped, the restart happens at the deadline
    /// at the latest; null when that is not allowed now</summary>
    public RestartPlan? LeaveToUser(string? user, DateTimeOffset now)
    {
        if (!CanLeaveToUser(now))
            return null;
        return this with
        {
            RestartAt = Deadline,
            LeftToUser = true,
            PostponedBy = string.IsNullOrWhiteSpace(user) ? null : user.Trim(),
            PostponedAt = now,
        };
    }

    /// <summary>The reminder before the restart, when it comes before the final countdown</summary>
    private TimeSpan Reminder => TimeSpan.FromMinutes(Math.Max(ReminderMinutes, FinalCountdownMinutes));

    /// <summary>What the card shows now: the notice, the reminder (60 min before) or the final countdown</summary>
    public Stages Stage(DateTimeOffset now) =>
        InFinalCountdown(now) ? Stages.Countdown
        : RestartAt - now <= Reminder && Reminder > FinalCountdown ? Stages.Reminder
        : Stages.Notice;

    /// <summary>The next time the coordinator has to act: the reminder, the start of the final countdown, then the restart</summary>
    public DateTimeOffset NextWake(DateTimeOffset now) => Stage(now) switch
    {
        Stages.Countdown => RestartAt,
        Stages.Reminder => RestartAt - FinalCountdown,
        _ => Reminder > FinalCountdown ? RestartAt - Reminder : RestartAt - FinalCountdown,
    };

    /// <summary>
    /// The comment Windows records with this restart (event 1074) and the agent's own event, e.g.
    /// "Octofleet: restart planned by admin (job 1f0c...), postponed 1 time",
    /// "Octofleet: deadline reached - restart after update installation (job 1f0c...), left to CONTOSO\anna",
    /// "Octofleet: Restart now chosen by CONTOSO\anna - restart planned by admin (job 1f0c...)".
    /// </summary>
    public string Comment(DateTimeOffset now, string? restartNowBy = null)
    {
        var why = Reason == "job" ? RestartComment.Planned(RequestedBy, JobId) : RestartComment.AfterUpdates(JobId);
        if (LeftToUser)
            why += PostponedBy != null ? $", left to {PostponedBy}" : ", left to the user";
        else if (PostponesUsed > 0)
            why += PostponesUsed == 1 ? ", postponed 1 time" : $", postponed {PostponesUsed} times";
        if (restartNowBy != null)
            why = $"Restart now chosen by {NotificationPolicy.Clean(restartNowBy) ?? "the user"} - {why}";
        else if (now >= Deadline - TimeSpan.FromMinutes(1) && RestartAt >= Deadline)
            why = $"deadline reached - {why}";
        return RestartComment.Build(why, Text);
    }

    /// <summary>
    /// The plan when the agent wakes after the restart time it was not running at (null: not late, or moved already).
    /// Past the deadline: away at the deadline for longer than the away threshold - the grace period from now, the
    /// restart by the mode within it; else as soon as the PC is back (DeadlinePlanner.AfterReturn). Before the deadline
    /// (a planned time was missed): as soon as it is back. Either way not before the final countdown (as usual), and
    /// the deadline becomes that time.
    /// </summary>
    /// <param name="lastOnline">The last time the agent ran before the absence (AgentHeartbeat; null: unknown, a short one)</param>
    public RestartPlan? AfterAbsence(DateTimeOffset now, DateTimeOffset? lastOnline, ActiveHours? activeHours, TimeZoneInfo? local = null)
    {
        if (Returned || now - RestartAt < LateAfter)
            return null;
        var choice = now >= Deadline
            ? DeadlinePlanner.AfterReturn(Deadline, lastOnline ?? RestartAt, now, TimeSpan.FromHours(AwayHours), TimeSpan.FromHours(GraceHours),
                DeadlineMode, activeHours, MaintenanceWindows, local ?? TimeZoneInfo.Local)
            : new DeadlineChoice(now, DeadlineChoice.BackOnline);
        var at = choice.At < now + FinalCountdown ? now + FinalCountdown : choice.At;
        return this with
        {
            RestartAt = at,
            Deadline = at > Deadline ? at : Deadline,
            DeadlineReason = at > Deadline ? choice.Reason : DeadlineReason,
            Returned = true,
        };
    }

    /// <summary>
    /// Never a restart without the card's full final countdown: the plan moved so that the countdown runs its full
    /// length from <paramref name="countdownSince"/> (when the coordinator entered it; null: not yet - from now on).
    /// Null when it ran long enough. An overdue plan therefore restarts <see cref="FinalCountdownMinutes"/> after the
    /// agent saw it, never at once; with nobody signed on too.
    /// </summary>
    public RestartPlan? WithFullCountdown(DateTimeOffset now, DateTimeOffset? countdownSince)
    {
        var start = countdownSince ?? now;
        if (now >= start + FinalCountdown - TimeSpan.FromSeconds(5))
            return null;
        var at = start + FinalCountdown;
        return this with { RestartAt = at, Deadline = at > Deadline ? at : Deadline };
    }

    /// <summary>
    /// A plan the agent kept over its own restart (service restart, agent update) - checked with the server before
    /// anything happens (GET /api/v1/agent/restart/{node}: current, cancelled, superseded, unknown; null: not reachable).
    /// Kept only when the server says it is still the node's current restart, or the server cannot be reached and the
    /// deadline has not passed (a plan file past its deadline that nobody can confirm is stale: an agent version
    /// without the coordinator, a cancel it did not know). The reason goes into the log and the `cancelled` report.
    /// </summary>
    public (bool Keep, string? Reason) ResumeDecision(string? serverStatus, DateTimeOffset now) => serverStatus switch
    {
        "current" => (true, null),
        "cancelled" => (false, "cancelled on the server"),
        "superseded" => (false, "superseded by a newer reboot job"),
        "unknown" => (false, "the job is unknown to the server"),
        null when now > Deadline => (false, "stale plan file past its deadline (server not reachable)"),
        null => (true, null),
        _ => (false, $"server answered {serverStatus}"),
    };

    /// <summary>The machine booted after the plan was made: the restart happened</summary>
    public bool RestartedBy(DateTimeOffset bootTime) => bootTime > CreatedAt;

    private static readonly JsonSerializerOptions Json = new() { WriteIndented = false };

    public string ToJson() => JsonSerializer.Serialize(this, Json);

    public static RestartPlan? FromJson(string json)
    {
        try { return JsonSerializer.Deserialize<RestartPlan>(json, Json); }
        catch (JsonException) { return null; }
    }

    /// <summary>The report for the server (POST /api/v1/agent/restart/{node}): planned, postponed, cancelled or restarted.
    /// "Restart later myself" is postponed with left_to_user and restart_at = the deadline (an older server ignores the
    /// flag and shows the restart at the deadline).</summary>
    public object Report(string state, string? reason = null) => new
    {
        state,
        reason,
        left_to_user = LeftToUser && state == "postponed",
        job_id = Guid.TryParse(JobId, out _) ? JobId : null,
        planned_at = PlannedAt.ToString("o"),
        restart_at = RestartAt.ToString("o"),
        deadline = Deadline.ToString("o"),
        deadline_reason = DeadlineReason,
        postpones_used = PostponesUsed,
        postpones_max = MaxPostpones,
        postponed_by = PostponedBy,
        postponed_at = PostponedAt?.ToString("o"),
    };
}
