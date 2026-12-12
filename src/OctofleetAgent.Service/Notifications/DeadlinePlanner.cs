using System.Text.Json;

namespace OctofleetAgent.Service.Notifications;

/// <summary>When the deadline restart happens (device notifications: `deadline_mode`)</summary>
public enum DeadlineMode
{
    /// <summary>Exactly `deadline_hours` after the first plan</summary>
    AtDeadline,
    /// <summary>The first time after the deadline outside the PC's active hours (Windows Update's own)</summary>
    OutsideActiveHours,
    /// <summary>The first of the node's maintenance windows after the deadline (none: at the deadline)</summary>
    MaintenanceWindow,
}

/// <summary>Windows Update's active hours on the PC: the hours (local, 0-23) in which Windows does not restart by
/// itself, Start to End (past midnight when Start is later than End). Start equal to End: none.</summary>
public sealed record ActiveHours(int Start, int End)
{
    /// <summary>Windows' default when nothing is set: 8 to 17</summary>
    public static readonly ActiveHours WindowsDefault = new(8, 17);

    public bool Contains(DateTime local)
    {
        if (Start == End) return false;
        var h = local.Hour;
        return Start < End ? h >= Start && h < End : h >= Start || h < End;
    }
}

/// <summary>A maintenance window as the server sends it: ISO weekdays (1 = Monday ... 7 = Sunday), start and end
/// ("22:00", "04:00": past midnight, it belongs to the day it starts), an IANA time zone</summary>
public sealed record MaintenanceWindow(IReadOnlyList<int> Days, TimeSpan Start, TimeSpan End, string TimeZone);

/// <summary>The deadline the agent restarts at, at the latest, and why (`deadline_reason` of the report)</summary>
public sealed record DeadlineChoice(DateTimeOffset At, string Reason)
{
    public const string AtDeadline = "deadline";
    public const string ActiveHours = "active_hours";
    public const string Window = "maintenance_window";
    /// <summary>Mode maintenance_window, but no window for the node: at the deadline</summary>
    public const string NoWindow = "no_window";
    /// <summary>Away at the deadline for longer than the away threshold: the grace period after the return</summary>
    public const string Grace = "grace";
    /// <summary>Away for a short time only: as soon as the PC is back (final countdown as usual)</summary>
    public const string BackOnline = "back_online";
}

/// <summary>
/// The effective deadline of a restart, pure and tested off Windows (OctofleetAgent.Notifications.Tests):
/// - <see cref="Effective"/>: from the deadline (`deadline_hours` after the first plan) by the mode - at the deadline;
///   the first time after it outside the PC's active hours (Intune / Windows Update for Business: active hours); the
///   first maintenance window after it (ConfigMgr: maintenance windows; no window: at the deadline);
/// - <see cref="AfterReturn"/>: the PC was not running at the restart time (asleep, hibernated, fast startup). Away at
///   the deadline for longer than the away threshold (vacation): the grace period after it comes back (Intune: grace
///   period), the restart again by the mode within it; online within the threshold before the deadline: no grace -
///   as soon as it is back, in active hours and outside windows too (the final countdown as usual).
/// The postpone steps stay bounded by the effective deadline (RestartPlan).
/// </summary>
public static class DeadlinePlanner
{
    /// <summary>How far ahead a window is searched (two weeks: every weekly window comes up)</summary>
    private const int SearchDays = 15;

    public static DeadlineMode ParseMode(string? value) => value switch
    {
        "active_hours" => DeadlineMode.OutsideActiveHours,
        "maintenance_window" => DeadlineMode.MaintenanceWindow,
        _ => DeadlineMode.AtDeadline,
    };

    /// <summary>The deadline by the mode, from the nominal one (`deadline_hours` after the first plan)</summary>
    public static DeadlineChoice Effective(DateTimeOffset deadline, DeadlineMode mode, ActiveHours? activeHours,
        IReadOnlyList<MaintenanceWindow>? windows, TimeZoneInfo local)
    {
        switch (mode)
        {
            case DeadlineMode.OutsideActiveHours:
                var outside = OutsideActiveHours(deadline, activeHours ?? ActiveHours.WindowsDefault, local);
                return new DeadlineChoice(outside, DeadlineChoice.ActiveHours);
            case DeadlineMode.MaintenanceWindow:
                return NextWindow(deadline, windows) is { } start
                    ? new DeadlineChoice(start, DeadlineChoice.Window)
                    : new DeadlineChoice(deadline, DeadlineChoice.NoWindow);
            default:
                return new DeadlineChoice(deadline, DeadlineChoice.AtDeadline);
        }
    }

    /// <summary>
    /// The PC is back (<paramref name="back"/>) after it was not running from <paramref name="lastOnline"/> on, past the
    /// restart's deadline. Offline at the deadline for longer than <paramref name="away"/>: the grace period from now,
    /// the restart by the mode within it (at its end at the latest; 0: none - now). Else: now (no grace).
    /// </summary>
    public static DeadlineChoice AfterReturn(DateTimeOffset deadline, DateTimeOffset lastOnline, DateTimeOffset back,
        TimeSpan away, TimeSpan grace, DeadlineMode mode, ActiveHours? activeHours, IReadOnlyList<MaintenanceWindow>? windows,
        TimeZoneInfo local)
    {
        var offlineAtDeadline = deadline - lastOnline;
        if (offlineAtDeadline <= away || grace <= TimeSpan.Zero)
            return new DeadlineChoice(back, DeadlineChoice.BackOnline);
        var end = back + grace;
        DateTimeOffset? byMode = mode switch
        {
            DeadlineMode.OutsideActiveHours => OutsideActiveHours(back, activeHours ?? ActiveHours.WindowsDefault, local),
            DeadlineMode.MaintenanceWindow => NextWindow(back, windows),
            _ => null,
        };
        return new DeadlineChoice(byMode is { } at && at <= end ? at : end, DeadlineChoice.Grace);
    }

    /// <summary>The first time from <paramref name="from"/> on outside the active hours (from itself when it is outside)</summary>
    public static DateTimeOffset OutsideActiveHours(DateTimeOffset from, ActiveHours hours, TimeZoneInfo local)
    {
        var start = TimeZoneInfo.ConvertTime(from, local);
        if (!hours.Contains(start.DateTime))
            return from;
        // the end of this active period: today's end hour, or tomorrow's when it lies before now (past midnight)
        var end = start.Date.AddHours(hours.End);
        if (end <= start.DateTime)
            end = end.AddDays(1);
        return ToOffset(end, local);
    }

    /// <summary>The first moment from <paramref name="from"/> on in one of the windows: from itself inside an open
    /// window, else the next window's start; null without a window in the next two weeks</summary>
    public static DateTimeOffset? NextWindow(DateTimeOffset from, IReadOnlyList<MaintenanceWindow>? windows)
    {
        DateTimeOffset? best = null;
        foreach (var w in windows ?? Array.Empty<MaintenanceWindow>())
        {
            if (w.Days.Count == 0) continue;
            var zone = Zone(w.TimeZone);
            var localFrom = TimeZoneInfo.ConvertTime(from, zone);
            // from the day before (a window past midnight that started yesterday) up to two weeks ahead
            for (var d = -1; d <= SearchDays; d++)
            {
                var day = localFrom.Date.AddDays(d);
                var iso = day.DayOfWeek == DayOfWeek.Sunday ? 7 : (int)day.DayOfWeek;
                if (!w.Days.Contains(iso)) continue;
                var start = ToOffset(day + w.Start, zone);
                var end = ToOffset(w.End > w.Start ? day + w.End : day.AddDays(1) + w.End, zone);
                DateTimeOffset? candidate = from >= start && from < end ? from : start >= from ? start : null;
                if (candidate is { } c && (best == null || c < best))
                    best = c;
                if (start >= from) break;   // later days of this window start later still
            }
        }
        return best;
    }

    /// <summary>The windows of the policy's `maintenance_windows` (invalid ones left out)</summary>
    public static IReadOnlyList<MaintenanceWindow> ParseWindows(JsonElement array)
    {
        var list = new List<MaintenanceWindow>();
        if (array.ValueKind != JsonValueKind.Array) return list;
        foreach (var w in array.EnumerateArray())
        {
            if (w.ValueKind != JsonValueKind.Object) continue;
            var days = new List<int>();
            if (w.TryGetProperty("days", out var ds) && ds.ValueKind == JsonValueKind.Array)
                foreach (var d in ds.EnumerateArray())
                    if (d.ValueKind == JsonValueKind.Number && d.TryGetInt32(out var i) && i is >= 1 and <= 7 && !days.Contains(i))
                        days.Add(i);
            if (days.Count == 0 || !Time(w, "start", out var start) || !Time(w, "end", out var end))
                continue;
            var zone = w.TryGetProperty("timezone", out var tz) && tz.ValueKind == JsonValueKind.String ? tz.GetString() ?? "UTC" : "UTC";
            list.Add(new MaintenanceWindow(days, start, end, zone));
        }
        return list;
    }

    private static bool Time(JsonElement w, string name, out TimeSpan value)
    {
        value = default;
        return w.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
            && TimeSpan.TryParseExact(v.GetString(), @"hh\:mm", null, out value) && value < TimeSpan.FromDays(1);
    }

    /// <summary>An IANA time zone (Windows maps them with ICU); unknown: UTC</summary>
    private static TimeZoneInfo Zone(string id)
    {
        try { return TimeZoneInfo.FindSystemTimeZoneById(id); }
        catch (Exception ex) when (ex is TimeZoneNotFoundException or InvalidTimeZoneException) { return TimeZoneInfo.Utc; }
    }

    /// <summary>A local wall time as a point in time; a time skipped by the clock change counts an hour later</summary>
    private static DateTimeOffset ToOffset(DateTime local, TimeZoneInfo zone)
    {
        local = DateTime.SpecifyKind(local, DateTimeKind.Unspecified);
        if (zone.IsInvalidTime(local))
            local = local.AddHours(1);
        return new DateTimeOffset(local, zone.GetUtcOffset(local));
    }
}
