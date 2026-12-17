namespace OctofleetAgent.Service;

/// <summary>Why the agent restarts the machine: the reason code Windows records with it (event 1074)</summary>
public enum RestartCause
{
    /// <summary>After an update installation: Operating System: Security fix (Planned)</summary>
    Updates,
    /// <summary>A console reboot job or a job that asked for a restart: Application: Maintenance (Planned)</summary>
    Admin,
}

/// <summary>Who asks SystemRestart for the restart (the log names it; every caller restarts the same way)</summary>
public enum RestartCaller
{
    /// <summary>RestartCoordinator: the planned restart after the card's countdown, or Restart now</summary>
    Coordinator,
    /// <summary>JobPoller: a reboot job from an older server (no notification policy): Windows' own notice</summary>
    RebootJob,
    /// <summary>JobPoller: a job that asked for a restart when it finished (exit code 3010)</summary>
    AfterJob,
    /// <summary>PatchInstaller: after an installation, an older server (no notification policy)</summary>
    AfterInstallation,
    /// <summary>Steps/ClusterStepExecutor: a cluster run's restart step - the only restart of a cluster node, and only with a
    /// permit that holds (Cluster.ClusterRestartGuard)</summary>
    ClusterRun,
}

/// <summary>The reason codes of InitiateShutdownW (reason.h). Pure, tested off Windows (OctofleetAgent.Reboot.Tests).</summary>
public static class RestartReason
{
    public const uint SHTDN_REASON_MAJOR_OPERATINGSYSTEM = 0x00020000;
    public const uint SHTDN_REASON_MAJOR_APPLICATION = 0x00040000;
    public const uint SHTDN_REASON_MINOR_MAINTENANCE = 0x00000001;
    public const uint SHTDN_REASON_MINOR_SECURITYFIX = 0x00000012;
    public const uint SHTDN_REASON_FLAG_PLANNED = 0x80000000;

    /// <summary>Updates: Operating System: Security fix (Planned); an admin's restart: Application: Maintenance (Planned)</summary>
    public static uint Code(RestartCause cause) => cause == RestartCause.Updates
        ? SHTDN_REASON_MAJOR_OPERATINGSYSTEM | SHTDN_REASON_MINOR_SECURITYFIX | SHTDN_REASON_FLAG_PLANNED
        : SHTDN_REASON_MAJOR_APPLICATION | SHTDN_REASON_MINOR_MAINTENANCE | SHTDN_REASON_FLAG_PLANNED;

    /// <summary>shutdown.exe's "/d p:major:minor" for the same reason: "p:2:18" (updates), "p:4:1" (admin)</summary>
    public static string ShutdownExeReason(RestartCause cause)
    {
        var code = Code(cause);
        return $"p:{(code >> 16) & 0xFF}:{code & 0xFFFF}";
    }
}

/// <summary>
/// How SystemRestart restarts Windows - the same for every caller (<see cref="RestartCaller"/>). Pure, tested off Windows.
///
/// A planned restart must happen: <see cref="Flags"/> always include SHUTDOWN_FORCE_OTHERS and SHUTDOWN_FORCE_SELF.
/// Without FORCE_OTHERS InitiateShutdownW refuses while a user is signed on (ERROR_SHUTDOWN_USERS_LOGGED_ON, 1191);
/// without FORCE_SELF an application that blocks the end of the session (unsaved work) stops the restart. shutdown.exe
/// /r set FORCE_OTHERS by itself, /t above 0 implied /f. The user was warned by the card and its countdown (or, when
/// nobody saw one, by Windows' own notice during the grace period); ConfigMgr and Intune also force the restart after
/// their countdown.
///
/// When the call still fails, the agent tries shutdown.exe once (<see cref="FallBack"/>, <see cref="ShutdownExeArguments"/>)
/// and, when that fails too, reports the failure (RestartCoordinator: state failed).
/// </summary>
public static class RestartCall
{
    // winuser.h
    public const uint SHUTDOWN_FORCE_OTHERS = 0x00000001;
    public const uint SHUTDOWN_FORCE_SELF = 0x00000002;
    public const uint SHUTDOWN_RESTART = 0x00000004;

    public const int ERROR_SUCCESS = 0;
    public const int ERROR_NOT_SUPPORTED = 50;
    public const int ERROR_SHUTDOWN_IN_PROGRESS = 1115;
    public const int ERROR_SHUTDOWN_USERS_LOGGED_ON = 1191;

    /// <summary>Windows' own notice before the restart when nobody saw the card's countdown (shutdown /t 60 before)</summary>
    public const int WindowsNoticeSeconds = 60;

    /// <summary>InitiateShutdownW's flags: restart, close other users' and the session's applications without asking</summary>
    public const uint Flags = SHUTDOWN_RESTART | SHUTDOWN_FORCE_OTHERS | SHUTDOWN_FORCE_SELF;

    /// <summary>The flags for a caller: the same for all - a planned restart is never stopped by a signed-on user or an
    /// application, whoever planned it</summary>
    public static uint FlagsFor(RestartCaller caller) => Flags;

    /// <summary>The coordinator's grace period: 0 after the card's countdown ran in front of the user (or the user
    /// chose Restart now); else Windows' own 60 s notice - nobody saw a countdown (notifications hidden, nobody
    /// signed on when it began)</summary>
    public static int CoordinatorGrace(bool countdownSeen) => countdownSeen ? 0 : WindowsNoticeSeconds;

    /// <summary>shutdown.exe is tried once after InitiateShutdownW failed - not when it worked, when a shutdown is
    /// already under way, or off Windows</summary>
    public static bool FallBack(int error) =>
        error is not (ERROR_SUCCESS or ERROR_SHUTDOWN_IN_PROGRESS or ERROR_NOT_SUPPORTED);

    /// <summary>shutdown.exe /r /f /t &lt;s&gt; /d p:&lt;major&gt;:&lt;minor&gt; /c &lt;comment&gt; - each its own argument (no quoting)</summary>
    public static IReadOnlyList<string> ShutdownExeArguments(int graceSeconds, RestartCause cause, string comment)
    {
        // /t takes at most 10 years; /c at most 512 characters
        var seconds = Math.Clamp(graceSeconds, 0, 315_360_000);
        var text = comment.Length > Notifications.RestartComment.MaxLength ? comment[..Notifications.RestartComment.MaxLength] : comment;
        return new[] { "/r", "/f", "/t", seconds.ToString(System.Globalization.CultureInfo.InvariantCulture),
                       "/d", RestartReason.ShutdownExeReason(cause), "/c", text };
    }
}
