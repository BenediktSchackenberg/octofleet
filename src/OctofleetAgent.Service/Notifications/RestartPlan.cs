using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// A restart the agent has planned (after an update installation or for a reboot job) and what the
/// signed-on user may still do about it. Pure logic, tested off Windows; RestartCoordinator keeps the
/// timer, the toast and the reports.
///
/// - The deadline is <see cref="NotificationPolicy.DeadlineHours"/> after the first planned time (Intune:
///   deadline); a postpone never goes past it.
/// - The last <see cref="NotificationPolicy.FinalCountdownMinutes"/> before the restart are the final
///   countdown (ConfigMgr: 15 min): it cannot be dismissed or postponed.
/// - A postpone of N minutes moves the restart to now + N, offered only when that is later than the
///   planned time and not past the deadline, and only while postpones are left.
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
    /// <summary>When the agent made the plan: a boot after it means the restart happened</summary>
    public DateTimeOffset CreatedAt { get; init; }

    /// <summary>At the earliest this far ahead, so the job result reaches the server first</summary>
    public static readonly TimeSpan MinDelay = TimeSpan.FromSeconds(60);

    [JsonIgnore]
    public TimeSpan FinalCountdown => TimeSpan.FromMinutes(FinalCountdownMinutes);

    public static RestartPlan Create(string? jobId, DateTimeOffset requestedAt, NotificationPolicy policy, DateTimeOffset now,
        string reason = "updates")
    {
        var at = requestedAt < now + MinDelay ? now + MinDelay : requestedAt;
        var deadline = at + TimeSpan.FromHours(policy.DeadlineHours);
        return new RestartPlan
        {
            JobId = jobId,
            PlannedAt = at,
            RestartAt = at,
            Deadline = deadline,
            MaxPostpones = policy.MaxPostpones,
            Steps = policy.PostponeSteps.ToArray(),
            FinalCountdownMinutes = policy.FinalCountdownMinutes,
            ShowToast = policy.Restart.Show,
            Text = policy.Restart.Text,
            Reason = reason,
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

    /// <summary>The next time the coordinator has to act: the start of the final countdown, then the restart</summary>
    public DateTimeOffset NextWake(DateTimeOffset now) =>
        InFinalCountdown(now) ? RestartAt : RestartAt - FinalCountdown;

    /// <summary>The machine booted after the plan was made: the restart happened</summary>
    public bool RestartedBy(DateTimeOffset bootTime) => bootTime > CreatedAt;

    private static readonly JsonSerializerOptions Json = new() { WriteIndented = false };

    public string ToJson() => JsonSerializer.Serialize(this, Json);

    public static RestartPlan? FromJson(string json)
    {
        try { return JsonSerializer.Deserialize<RestartPlan>(json, Json); }
        catch (JsonException) { return null; }
    }

    /// <summary>The report for the server (POST /api/v1/agent/restart/{node}): planned, postponed, cancelled or restarted</summary>
    public object Report(string state) => new
    {
        state,
        job_id = Guid.TryParse(JobId, out _) ? JobId : null,
        planned_at = PlannedAt.ToString("o"),
        restart_at = RestartAt.ToString("o"),
        deadline = Deadline.ToString("o"),
        postpones_used = PostponesUsed,
        postpones_max = MaxPostpones,
        postponed_by = PostponedBy,
        postponed_at = PostponedAt?.ToString("o"),
    };
}
