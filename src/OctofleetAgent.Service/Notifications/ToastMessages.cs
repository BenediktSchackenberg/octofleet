using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The messages between the agent (SYSTEM, session 0) and the notification helper in the signed-on user's
/// session (OctofleetScreenHelper --notify, pipe <see cref="PipeName"/>). One JSON object per pipe message.
/// Compiled into the agent and the helper, so both read and write the same shape.
///
/// Agent to helper: `restart` (show or update the restart toast), `info` (a notice with a close button),
/// `consent` (ask the user, e.g. before screen sharing), `close` (take the toast away).
/// Helper to agent: `postpone` (minutes), `restart_now`, `dismissed` (closed with X), `consent` (allow or not),
/// each with the user the helper runs as.
/// </summary>
public static class ToastMessages
{
    public const string PipeName = "octofleet-notify";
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

    /// <summary>The restart toast for the plan as it stands now</summary>
    public static ToastCommand Restart(RestartPlan plan, DateTimeOffset now) => new()
    {
        Cmd = "restart",
        RestartAt = plan.RestartAt,
        Deadline = plan.Deadline,
        Steps = plan.AvailableSteps(now).ToArray(),
        Countdown = plan.InFinalCountdown(now),
        Reason = plan.Reason,
        Text = plan.Text,
        PostponesUsed = plan.PostponesUsed,
        PostponesMax = plan.MaxPostpones,
    };
}

/// <summary>Agent to helper</summary>
public sealed record ToastCommand
{
    /// <summary>restart, info, consent or close</summary>
    public string Cmd { get; init; } = "";
    public DateTimeOffset? RestartAt { get; init; }
    public DateTimeOffset? Deadline { get; init; }
    /// <summary>The postpone steps (minutes) the user may choose now</summary>
    public int[]? Steps { get; init; }
    /// <summary>The final countdown: no close button, no postpone</summary>
    public bool Countdown { get; init; }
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
    /// <summary>postpone, restart_now, dismissed or consent</summary>
    public string Type { get; init; } = "";
    public int Minutes { get; init; }
    public bool Allow { get; init; }
    public string? RequestId { get; init; }
    /// <summary>DOMAIN\user the helper runs as</summary>
    public string? User { get; init; }
}
