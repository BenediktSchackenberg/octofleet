using System.Globalization;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The texts of the toast in the user's Windows display language (English, German, Spanish; English for
/// any other), and the labels of the postpone steps and times. The admin's text, when set, replaces the
/// body only. Pure, so it is tested off Windows; the helper draws what this returns.
/// </summary>
public sealed class ToastText
{
    private readonly string _lang;
    private readonly CultureInfo _culture;

    public ToastText(CultureInfo culture)
    {
        _culture = culture;
        _lang = culture.TwoLetterISOLanguageName switch { "de" => "de", "es" => "es", _ => "en" };
    }

    private string T(string en, string de, string es) => _lang switch { "de" => de, "es" => es, _ => en };

    public string Title => "Octofleet";
    public string Close => T("Close", "Schließen", "Cerrar");
    public string RestartNow => T("Restart now", "Jetzt neu starten", "Reiniciar ahora");
    public string Later => T("Later", "Später", "Más tarde");
    public string UpdatesInstalled => T("Updates installed", "Updates installiert", "Actualizaciones instaladas");
    public string RestartPlannedHeading => T("Restart planned", "Neustart geplant", "Reinicio previsto");
    public string RestartPlannedBody => T("Your administrator has planned a restart of this computer.",
        "Ihr Administrator hat einen Neustart dieses Computers geplant.",
        "Su administrador ha programado un reinicio de este equipo.");
    public string UpdatesInstalledBody => T("Updates were installed. No restart is needed.",
        "Updates wurden installiert. Ein Neustart ist nicht nötig.",
        "Se instalaron actualizaciones. No es necesario reiniciar.");
    public string RestartRequired => T("A restart is required to finish applying updates.",
        "Ein Neustart ist erforderlich, um die Updates abzuschließen.",
        "Es necesario reiniciar para terminar de aplicar las actualizaciones.");
    /// <summary>The final countdown's text: neutral, as no postpone is offered then even when postpones are
    /// left (ConfigMgr's final countdown)</summary>
    public string CountdownBody => T("Save your work. Your computer will restart shortly.",
        "Speichern Sie Ihre Arbeit. Ihr Computer wird in Kürze neu gestartet.",
        "Guarde su trabajo. Su equipo se reiniciará en breve.");
    public string NoPostponeLeft => T("No more postpones are possible.", "Weiteres Verschieben ist nicht möglich.",
        "No es posible posponer más.");
    public string Allow => T("Allow", "Zulassen", "Permitir");
    public string Deny => T("Deny", "Ablehnen", "Denegar");
    public string ScreenShareHeading => T("Screen sharing", "Bildschirmfreigabe", "Compartir pantalla");
    public string ScreenShareConsent => T("An administrator wants to view your screen.",
        "Ein Administrator möchte Ihren Bildschirm sehen.", "Un administrador quiere ver su pantalla.");
    /// <summary>The sharing card's text; the line below it says who views the screen (SharedBy)</summary>
    public string ScreenShareNotice => T("Your screen is being shared.", "Ihr Bildschirm wird geteilt.",
        "Su pantalla se está compartiendo.");
    public string StopSharing => T("Stop sharing", "Freigabe beenden", "Dejar de compartir");
    public string RestartLaterMyself => T("Restart later myself", "Selbst später neu starten", "Reiniciar más tarde yo mismo");
    public string LeftToUserHeading => T("Restart when it suits you", "Neustart, wann es passt", "Reinicie cuando le convenga");
    public string LeftToUserBody => T("No restart is planned any more. Restart the computer yourself when it suits you.",
        "Es ist kein Neustart mehr geplant. Starten Sie den Computer selbst neu, wann es Ihnen passt.",
        "Ya no hay ningún reinicio previsto. Reinicie el equipo usted mismo cuando le convenga.");

    public string RestartFailedHeading => T("Restart failed", "Neustart fehlgeschlagen", "Error al reiniciar");
    public string RestartFailedBody => T("The planned restart could not be started. Contact your administrator.",
        "Der geplante Neustart konnte nicht gestartet werden. Wenden Sie sich an Ihren Administrator.",
        "No se pudo iniciar el reinicio previsto. Póngase en contacto con su administrador.");
    /// <summary>The tray icon's tooltip after a failed restart</summary>
    public string TrayFailed => "Octofleet: " + T("Restart failed - contact your administrator",
        "Neustart fehlgeschlagen - wenden Sie sich an Ihren Administrator",
        "Error al reiniciar - póngase en contacto con su administrador");

    /// <summary>"December 13, 11:18" (the culture's month and day, then the time)</summary>
    private string DayAndTime(DateTimeOffset at)
    {
        var local = at.ToLocalTime();
        return local.ToString("M", _culture) + ", " + local.ToString("t", _culture);
    }

    /// <summary>"Your PC restarts on December 13 at 11:18 at the latest." - on the card until the final countdown
    /// (left out then, as the restart comes first): nothing the user does moves the restart past it</summary>
    public string AtTheLatest(DateTimeOffset deadline, string? reason = null)
    {
        var d = deadline.ToLocalTime();
        var day = d.ToString("M", _culture);
        var time = d.ToString("t", _culture);
        var why = DeadlineWhy(reason);
        why = why == null ? "" : " " + why;
        return T($"Your PC restarts on {day} at {time}{why} at the latest.",
            $"Ihr PC startet spätestens am {day} um {time}{why} neu.",
            $"Su PC se reiniciará como muy tarde el {day} a las {time}{why}.");
    }

    /// <summary>Why the deadline is then, for the card: "(after your active hours)", "(in the maintenance window)",
    /// "(grace period after your return)"; null at the plain deadline (also without a window for the node)</summary>
    public string? DeadlineWhy(string? reason) => reason switch
    {
        "active_hours" => T("(after your active hours)", "(nach Ihrer Arbeitszeit)", "(fuera de su horario activo)"),
        "maintenance_window" => T("(in the maintenance window)", "(im Wartungsfenster)", "(en la ventana de mantenimiento)"),
        "grace" => T("(grace period after your return)", "(Frist nach Ihrer Rückkehr)", "(plazo tras su regreso)"),
        _ => null,
    };

    /// <summary>"1 of 3 postpones used"</summary>
    public string PostponesUsed(int used, int max) =>
        T($"{used} of {max} postpones used", $"{used} von {max} Verschiebungen genutzt", $"{used} de {max} aplazamientos usados");

    /// <summary>The tray icon's tooltip while a restart is planned: "Restart at 11:52 - deadline December 13, 11:18";
    /// left to the user: "Restart yourself - at the latest December 13, 11:18". At most 127 characters (Windows' limit).</summary>
    public string TrayText(DateTimeOffset restartAt, DateTimeOffset deadline, bool leftToUser, DateTimeOffset now)
    {
        var local = restartAt.ToLocalTime();
        var at = local.Date == now.ToLocalTime().Date ? local.ToString("t", _culture) : DayAndTime(restartAt);
        var text = leftToUser
            ? T($"Restart yourself - at the latest {DayAndTime(deadline)}", $"Selbst neu starten - spätestens {DayAndTime(deadline)}",
                $"Reinicie usted mismo - como muy tarde {DayAndTime(deadline)}")
            : T($"Restart at {at} - deadline {DayAndTime(deadline)}", $"Neustart um {at} - spätestens {DayAndTime(deadline)}",
                $"Reinicio a las {at} - plazo {DayAndTime(deadline)}");
        text = "Octofleet: " + text;
        return text.Length > 127 ? text[..127] : text;
    }

    /// <summary>"Viewed by admin since 11:05" (without a name: "Shared since 11:05")</summary>
    public string SharedBy(string? viewer, DateTimeOffset since)
    {
        var time = since.ToLocalTime().ToString("t", _culture);
        viewer = NotificationPolicy.Clean(viewer);
        if (viewer is { Length: > 64 }) viewer = viewer[..64];
        return viewer == null
            ? T($"Shared since {time}", $"Freigegeben seit {time}", $"Compartida desde las {time}")
            : T($"Viewed by {viewer} since {time}", $"Angesehen von {viewer} seit {time}", $"Vista por {viewer} desde las {time}");
    }

    /// <summary>"Restart planned for 22:00 (in 1 h 14 min)" (today), "... for Tue 22:00 (in 1 day 3 h)" (within a week),
    /// else the date; the card updates it each minute</summary>
    public string PlannedFor(DateTimeOffset at, DateTimeOffset now)
    {
        var local = at.ToLocalTime();
        var today = now.ToLocalTime().Date;
        var when = local.Date == today ? local.ToString("t", _culture)
            : local.Date < today.AddDays(7) ? local.ToString("ddd ", _culture) + local.ToString("t", _culture)
            : local.ToString("g", _culture);
        var span = Duration(at - now, seconds: false);
        return T($"Restart planned for {when} (in {span})", $"Neustart geplant für {when} (in {span})",
            $"Reinicio previsto para las {when} (en {span})");
    }

    /// <summary>The final countdown: "Restart in 14 min 54 s (at 13:44)", in the last minute "Restart in 54 s (at 13:44)"
    /// - not "14:54", which reads like a clock time</summary>
    public string RestartingIn(DateTimeOffset at, DateTimeOffset now)
    {
        var span = Duration(at - now, seconds: true);
        var time = at.ToLocalTime().ToString("t", _culture);
        return T($"Restart in {span} (at {time})", $"Neustart in {span} (um {time})", $"Reinicio en {span} (a las {time})");
    }

    /// <summary>
    /// A time span as the card says it, the one format of the countdown and the planned time: "1 h 14 min",
    /// "14 min 54 s", "54 s", "2 days 3 h" (German "1 Std. 14 Min.", "14 Min. 54 Sek.", "2 Tage 3 Std."; Spanish
    /// "1 h 14 min", "2 días 3 h"). With <paramref name="seconds"/> (the countdown) the seconds below an hour; without,
    /// rounded up to the minute, so a restart 30 s ahead never reads "in 0 min". Negative counts as zero.
    /// </summary>
    public string Duration(TimeSpan span, bool seconds)
    {
        if (span < TimeSpan.Zero) span = TimeSpan.Zero;
        if (!seconds)
            span = TimeSpan.FromMinutes(Math.Ceiling(span.TotalMinutes));
        var d = (int)span.TotalDays;
        var h = span.Hours;
        var m = span.Minutes;
        var s = span.Seconds;
        string Days(int n) => T(n == 1 ? "1 day" : $"{n} days", n == 1 ? "1 Tag" : $"{n} Tage", n == 1 ? "1 día" : $"{n} días");
        string Hours(int n) => T($"{n} h", $"{n} Std.", $"{n} h");
        string Minutes(int n) => T($"{n} min", $"{n} Min.", $"{n} min");
        string Seconds(int n) => T($"{n} s", $"{n} Sek.", $"{n} s");
        if (d > 0)
            return h > 0 ? $"{Days(d)} {Hours(h)}" : Days(d);
        if (h > 0)
            return m > 0 ? $"{Hours(h)} {Minutes(m)}" : Hours(h);
        if (!seconds)
            return Minutes(m);
        if (m == 0)
            return Seconds(s);
        return $"{Minutes(m)} {Seconds(s)}";
    }

    /// <summary>"2 of 3 postpones used, deadline Wed 06:00"</summary>
    public string PostponeInfo(int used, int max, DateTimeOffset deadline)
    {
        var d = deadline.ToLocalTime();
        var when = d.ToString("ddd ", _culture) + d.ToString("t", _culture);
        return T($"{used} of {max} postpones used, deadline {when}",
            $"{used} von {max} Verschiebungen genutzt, spätestens {when}",
            $"{used} de {max} aplazamientos usados, plazo {when}");
    }

    /// <summary>"15 minutes", "1 hour", "4 hours"</summary>
    public string Step(int minutes)
    {
        if (minutes < 60)
            return T($"{minutes} minutes", $"{minutes} Minuten", $"{minutes} minutos");
        var hours = minutes / 60;
        return hours == 1 ? T("1 hour", "1 Stunde", "1 hora") : T($"{hours} hours", $"{hours} Stunden", $"{hours} horas");
    }
}
