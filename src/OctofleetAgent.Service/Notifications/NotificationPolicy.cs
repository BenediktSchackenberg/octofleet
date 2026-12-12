using System.Text.Json;

namespace OctofleetAgent.Service.Notifications;

/// <summary>One notification kind as the server resolved it: shown or hidden, and the admin's text (null: built-in).</summary>
public sealed record NotificationKind(bool Show, string? Text);

/// <summary>
/// The device notification policy the server sends with a job that may restart the machine
/// (`notifications` in the payload, see backend/device_notifications.py): which kinds the signed-on user
/// sees, the postpone steps (minutes), how many postpones, whether the user may drop the planned time and
/// restart by themselves ("Restart later myself", <see cref="UserCancel"/>), the deadline (hours after the first
/// planned restart) and the final countdown that cannot be dismissed. Hidden notifications and a user's choice
/// never move the deadline: the restart happens then at the latest. Plain parsing, tested off Windows.
/// </summary>
public sealed record NotificationPolicy(
    NotificationKind Restart,
    NotificationKind UpdateInstalled,
    bool ScreenShareConsent,
    NotificationKind ScreenShare,
    IReadOnlyList<int> PostponeSteps,
    int MaxPostpones,
    int DeadlineHours,
    int FinalCountdownMinutes,
    bool UserCancel = true)
{
    /// <summary>The steps a user may choose from: 15 min, 30 min, 1 h, 4 h, 8 h</summary>
    public static readonly IReadOnlyList<int> KnownSteps = new[] { 15, 30, 60, 240, 480 };

    /// <summary>The server's built-in defaults (used for a field the payload lacks); 72 h of deadline: Windows itself
    /// has no fixed restart limit without a deadline policy</summary>
    public static readonly NotificationPolicy Default = new(
        new NotificationKind(true, null), new NotificationKind(true, null), false, new NotificationKind(true, null),
        KnownSteps, 3, 72, 15, true);

    public TimeSpan FinalCountdown => TimeSpan.FromMinutes(FinalCountdownMinutes);

    /// <summary>Who created the job in the console (`requested_by` next to `notifications`; null from an older server):
    /// named in the restart's event log comment (RestartComment)</summary>
    public string? RequestedBy { get; init; }

    /// <summary>When the deadline restart happens: at the deadline, outside the PC's active hours, in a maintenance
    /// window (DeadlinePlanner)</summary>
    public DeadlineMode DeadlineMode { get; init; } = DeadlineMode.AtDeadline;
    /// <summary>The grace period after a PC comes back that was away at the deadline for longer than <see cref="AwayHours"/></summary>
    public int GraceHours { get; init; } = 24;
    public int AwayHours { get; init; } = 24;
    /// <summary>The node's maintenance windows (mode maintenance_window; empty: none - at the deadline)</summary>
    public IReadOnlyList<MaintenanceWindow> MaintenanceWindows { get; init; } = Array.Empty<MaintenanceWindow>();

    /// <summary>The job's policy; null when the payload has none (an older server: the agent restarts as before).</summary>
    public static NotificationPolicy? FromPayload(JsonElement payload)
    {
        if (payload.ValueKind != JsonValueKind.Object || !payload.TryGetProperty("notifications", out var n)
            || n.ValueKind != JsonValueKind.Object)
            return null;
        var d = Default;
        var steps = new List<int>();
        if (n.TryGetProperty("postpone_steps", out var s) && s.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in s.EnumerateArray())
                if (item.ValueKind == JsonValueKind.Number && item.TryGetInt32(out var m) && KnownSteps.Contains(m) && !steps.Contains(m))
                    steps.Add(m);
            steps.Sort();
        }
        else
        {
            steps.AddRange(d.PostponeSteps);
        }
        var share = Kind(n, "screen_share", d.ScreenShare);
        var consent = n.TryGetProperty("screen_share", out var ss) && ss.ValueKind == JsonValueKind.Object
            && ss.TryGetProperty("consent", out var c) && c.ValueKind == JsonValueKind.True;
        return new NotificationPolicy(
            Kind(n, "restart", d.Restart),
            Kind(n, "update_installed", d.UpdateInstalled),
            consent,
            // with consent the popup cannot be hidden
            consent ? share with { Show = true } : share,
            steps,
            Int(n, "max_postpones", d.MaxPostpones, 0, 20),
            Int(n, "deadline_hours", d.DeadlineHours, 1, 336),
            Int(n, "final_countdown_minutes", d.FinalCountdownMinutes, 5, 60),
            // an older server sends none: the user may, as the server's default says
            n.TryGetProperty("user_cancel", out var uc) && uc.ValueKind is JsonValueKind.True or JsonValueKind.False
                ? uc.GetBoolean() : d.UserCancel)
        {
            RequestedBy = payload.TryGetProperty("requested_by", out var by) && by.ValueKind == JsonValueKind.String
                ? Clean(by.GetString()) : null,
            // an older server sends none: at the deadline, as before
            DeadlineMode = DeadlinePlanner.ParseMode(n.TryGetProperty("deadline_mode", out var dm) && dm.ValueKind == JsonValueKind.String
                ? dm.GetString() : null),
            GraceHours = Int(n, "grace_hours", 24, 0, 168),
            AwayHours = Int(n, "away_hours", 24, 1, 336),
            MaintenanceWindows = n.TryGetProperty("maintenance_windows", out var mw)
                ? DeadlinePlanner.ParseWindows(mw) : Array.Empty<MaintenanceWindow>(),
        };
    }

    private static NotificationKind Kind(JsonElement n, string name, NotificationKind fallback)
    {
        if (!n.TryGetProperty(name, out var k) || k.ValueKind != JsonValueKind.Object)
            return fallback;
        var show = k.TryGetProperty("show", out var s) && s.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? s.GetBoolean() : fallback.Show;
        var text = k.TryGetProperty("text", out var t) && t.ValueKind == JsonValueKind.String ? Clean(t.GetString()) : null;
        return new NotificationKind(show, text);
    }

    private static int Int(JsonElement n, string name, int fallback, int min, int max) =>
        n.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var i)
            ? Math.Clamp(i, min, max) : fallback;

    /// <summary>One line without control characters, at most 300 characters; null when empty</summary>
    public static string? Clean(string? text)
    {
        if (string.IsNullOrWhiteSpace(text)) return null;
        var clean = System.Text.RegularExpressions.Regex.Replace(text, @"[\x00-\x1f\x7f\s]+", " ").Trim();
        return clean.Length == 0 ? null : clean.Length > 300 ? clean[..300] : clean;
    }
}
