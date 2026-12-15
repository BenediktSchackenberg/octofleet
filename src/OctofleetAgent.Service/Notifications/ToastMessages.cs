using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The messages between the agent (SYSTEM, session 0) and the notification helper in the signed-on user's
/// session (OctofleetScreenHelper --notify, pipe <see cref="PipeName"/> of its session: one helper in each signed-on
/// session, so a second user gets the restart card too). One JSON object per pipe message.
/// Compiled into the agent and the helper, so both read and write the same shape.
///
/// Agent to helper: `restart` (show or update the restart card and the tray icon), `plan` (the plan changed: the
/// tray icon's text, and a card that is open redraws from it - never left at a time that no longer holds), `info` (a notice with a close button), `consent` (ask the user,
/// e.g. before screen sharing), `close` (take the card away). The agent sends the plan on each change; the helper
/// waits on the pipe (no polling) and ends - its tray icon with it - when the agent closes the connection (the
/// restart was cancelled or happened).
/// Helper to agent: `postpone` (minutes), `leave_to_user` ("Restart later myself"), `restart_now`, `dismissed`
/// (closed with X), `reopen` (the tray icon was clicked: the agent sends the card with the current plan),
/// `consent` (allow or not), each with the user the helper runs as. The screen helper's sharing card
/// (`sharing`, see ScreenHelperApp) answers `stop_sharing` on its own pipe.
/// </summary>
public static class ToastMessages
{
    /// <summary>The pipe of the notify helper in this session (pipe names are machine-wide: one per session)</summary>
    public static string PipeName(int session) => $"octofleet-notify.session{session}";
    /// <summary>The helper's command line switch for notifications (no tray icon, no screen capture)</summary>
    public const string NotifySwitch = "--notify";
    /// <summary>A message is at most this long (the admin's texts are limited to 300 characters)</summary>
    public const int MaxMessageBytes = 16 * 1024;

    /// <summary>The named event a notify helper holds while it runs, so the agent tells it from a screen helper
    /// (both are OctofleetScreenHelper.exe)</summary>
    public static string MarkerName(int pid) => $"Global\\OctofleetNotifyHelper.{pid}";
    /// <summary>One notify helper per session</summary>
    public static string MutexName(int session) => $"Global\\OctofleetNotifyHelper.session{session}";

    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    public static byte[] Serialize<T>(T message) => JsonSerializer.SerializeToUtf8Bytes(message, Json);

    public static ToastCommand? ParseCommand(ReadOnlySpan<byte> utf8)
    {
        try { return JsonSerializer.Deserialize<ToastCommand>(utf8, Json); }
        catch (JsonException) { return null; }
    }

    public static ToastAnswer? ParseAnswer(ReadOnlySpan<byte> utf8)
    {
        try { return JsonSerializer.Deserialize<ToastAnswer>(utf8, Json); }
        catch (JsonException) { return null; }
    }

    /// <summary>The restart card for the plan as it stands now (<paramref name="card"/> false: the tray icon only)</summary>
    public static ToastCommand Restart(RestartPlan plan, DateTimeOffset now, bool card = true) => new()
    {
        Cmd = card ? "restart" : "plan",
        UserCancel = plan.CanLeaveToUser(now),
        LeftToUser = plan.LeftToUser,
        RestartAt = plan.RestartAt,
        Deadline = plan.Deadline,
        DeadlineReason = plan.DeadlineReason,
        Steps = plan.AvailableSteps(now).ToArray(),
        // a failed restart: no countdown, no choices - the card says so and has a close button
        Countdown = !plan.Failed && plan.InFinalCountdown(now),
        Failed = plan.Failed,
        Reason = plan.Reason,
        Text = plan.Text,
        PostponesUsed = plan.PostponesUsed,
        PostponesMax = plan.MaxPostpones,
    };
}

/// <summary>Agent to helper</summary>
public sealed record ToastCommand
{
    /// <summary>restart, plan, info, consent or close (the screen helper: sharing)</summary>
    public string Cmd { get; init; } = "";
    /// <summary>restart: "Restart later myself" is offered</summary>
    public bool UserCancel { get; init; }
    /// <summary>restart: the user chose "Restart later myself" (RestartAt is the deadline)</summary>
    public bool LeftToUser { get; init; }
    /// <summary>sharing: the console user who views the screen</summary>
    public string? Viewer { get; init; }
    /// <summary>sharing: since when</summary>
    public DateTimeOffset? Since { get; init; }
    public DateTimeOffset? RestartAt { get; init; }
    public DateTimeOffset? Deadline { get; init; }
    /// <summary>restart: why the deadline is then (DeadlineChoice); the card names it</summary>
    public string? DeadlineReason { get; init; }
    /// <summary>The postpone steps (minutes) the user may choose now</summary>
    public int[]? Steps { get; init; }
    /// <summary>The final countdown: no close button, no postpone</summary>
    public bool Countdown { get; init; }
    /// <summary>restart / plan: Windows refused the restart - "Restart failed - contact your administrator", a close button only</summary>
    public bool Failed { get; init; }
    /// <summary>restart: "updates" or "job"</summary>
    public string? Reason { get; init; }
    public int PostponesUsed { get; init; }
    public int PostponesMax { get; init; }
    /// <summary>info / consent: the heading; restart: unused (built-in)</summary>
    public string? Heading { get; init; }
    /// <summary>The admin's text (null: the built-in text)</summary>
    public string? Text { get; init; }
    /// <summary>consent: echoed in the answer</summary>
    public string? RequestId { get; init; }
}

/// <summary>Helper to agent</summary>
public sealed record ToastAnswer
{
    /// <summary>postpone, leave_to_user, restart_now, dismissed, reopen, consent or stop_sharing</summary>
    public string Type { get; init; } = "";
    public int Minutes { get; init; }
    public bool Allow { get; init; }
    public string? RequestId { get; init; }
    /// <summary>DOMAIN\user the helper runs as</summary>
    public string? User { get; init; }
}
