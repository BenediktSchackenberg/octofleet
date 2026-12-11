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
    public string CountdownBody => T("Save your work. The restart cannot be postponed any further.",
        "Speichern Sie Ihre Arbeit. Der Neustart kann nicht weiter verschoben werden.",
        "Guarde su trabajo. El reinicio no se puede posponer más.");
    public string NoPostponeLeft => T("No more postpones are possible.", "Weiteres Verschieben ist nicht möglich.",
        "No es posible posponer más.");
    public string Allow => T("Allow", "Zulassen", "Permitir");
    public string Deny => T("Deny", "Ablehnen", "Denegar");
    public string ScreenShareHeading => T("Screen sharing", "Bildschirmfreigabe", "Compartir pantalla");
    public string ScreenShareConsent => T("An administrator wants to view your screen.",
        "Ein Administrator möchte Ihren Bildschirm sehen.", "Un administrador quiere ver su pantalla.");
    public string ScreenShareNotice => T("Your screen is being shared with an administrator.",
        "Ihr Bildschirm wird mit einem Administrator geteilt.", "Su pantalla se está compartiendo con un administrador.");

    /// <summary>"Restart planned for 22:00" (today), "... for Tue 22:00" (within a week), else the date</summary>
    public string PlannedFor(DateTimeOffset at, DateTimeOffset now)
    {
        var local = at.ToLocalTime();
        var today = now.ToLocalTime().Date;
        var when = local.Date == today ? local.ToString("t", _culture)
            : local.Date < today.AddDays(7) ? local.ToString("ddd ", _culture) + local.ToString("t", _culture)
            : local.ToString("g", _culture);
        return T($"Restart planned for {when}", $"Neustart geplant für {when}", $"Reinicio previsto para las {when}");
    }

    /// <summary>"Restarting in 14:59"</summary>
    public string RestartingIn(TimeSpan left)
    {
        if (left < TimeSpan.Zero) left = TimeSpan.Zero;
        var clock = $"{(int)left.TotalMinutes}:{left.Seconds:00}";
        return T($"Restarting in {clock}", $"Neustart in {clock}", $"Reinicio en {clock}");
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
