namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The comment the agent gives Windows with a restart (InitiateShutdownW, see SystemRestart): Windows records it in
/// event 1074 (System log, source User32) next to the process (OctofleetAgent.Service.exe) and the reason code, and
/// shows it to signed-on users while a grace period runs. The agent writes the same text to its own event (Application
/// log, source Octofleet). It always starts with "Octofleet:" and says who and why:
/// "Octofleet: restart planned by admin (job 1f0c...), postponed 1 time",
/// "Octofleet: restart after update installation (job 1f0c...)", "Octofleet: deadline reached - restart planned by ...".
/// One line, at most <see cref="MaxLength"/> characters (InitiateShutdownW's limit). Pure, tested off Windows.
/// </summary>
public static class RestartComment
{
    /// <summary>InitiateShutdownW takes a message of at most 512 characters</summary>
    public const int MaxLength = 512;
    public const string Prefix = "Octofleet: ";
    /// <summary>A reboot job's message when the admin gave none (RebootRequest)</summary>
    public const string DefaultMessage = "Octofleet: this machine restarts";

    /// <summary>"restart planned by admin (job 1f0c...)" - a console reboot job (who: the console user, null: unknown)</summary>
    public static string Planned(string? by, string? jobId) =>
        $"restart planned by {Name(by) ?? "an administrator"}{Job(jobId)}";

    /// <summary>"restart after update installation (job 1f0c...)"</summary>
    public static string AfterUpdates(string? jobId) => $"restart after update installation{Job(jobId)}";

    /// <summary>"restart after job 1f0c..." - a job that asked for a restart when it finished (exit code 3010)</summary>
    public static string AfterJob(string? jobId) => string.IsNullOrWhiteSpace(jobId) ? "restart after a job" : $"restart after job {jobId.Trim()}";

    /// <summary>The comment: "Octofleet: " + why, the admin's message after " - " when there is one; one line, at most 512</summary>
    public static string Build(string why, string? message = null)
    {
        var text = Prefix + why;
        message = NotificationPolicy.Clean(message);
        // the default message says nothing the reason does not
        if (message != null && message != DefaultMessage && !message.Equals(text, StringComparison.Ordinal))
            text += " - " + message;
        text = System.Text.RegularExpressions.Regex.Replace(text, @"[\x00-\x1f\x7f]+", " ");
        return text.Length > MaxLength ? text[..MaxLength] : text;
    }

    /// <summary>
    /// The cancel job's output - what happened, not what the agent found in memory: "Planned restart (job 1f0c...)
    /// cancelled" (withdrawn now), "Planned restart (job 1f0c...) dropped: cancelled on the server" (the agent dropped the
    /// plan it kept when it started, before the cancel job reached it), "Scheduled restart cancelled" (only a restart
    /// Windows had scheduled, e.g. by an older agent), "No restart was planned".
    /// </summary>
    public static string CancelOutput(bool withdrawn, string? jobId, string? droppedJobId, string? droppedReason, bool windowsWithdrawn)
    {
        if (withdrawn)
            return $"Planned restart{Job(jobId)} cancelled";
        if (droppedReason != null)
            return $"Planned restart{Job(droppedJobId)} dropped: {droppedReason}";
        return windowsWithdrawn ? "Scheduled restart cancelled" : "No restart was planned";
    }

    private static string Job(string? jobId) => string.IsNullOrWhiteSpace(jobId) ? "" : $" (job {jobId.Trim()})";

    private static string? Name(string? name)
    {
        var clean = NotificationPolicy.Clean(name);
        return clean is { Length: > 100 } ? clean[..100] : clean;
    }
}
