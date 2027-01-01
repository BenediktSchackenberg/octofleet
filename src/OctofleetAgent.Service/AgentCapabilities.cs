namespace OctofleetAgent.Service;

/// <summary>
/// What this agent can do, reported with its version in the system inventory (<c>os.agentCapabilities</c>).
/// The server gates features on these names, never on the version number (release numbers differ between
/// builds); an agent without the list counts as one that can do none of them. Add a name here when the server
/// must know whether a feature is in the build - and never remove one the agent still does.
/// </summary>
public static class AgentCapabilities
{
    /// <summary>patch_install with <c>source: "microsoft_update"</c>: installs from Microsoft Update on a WSUS node.</summary>
    public const string MicrosoftUpdateInstall = "mu_install";

    /// <summary>patch_install with a <c>microsoft_update</c> part: WSUS updates, then Microsoft Update ones, one reboot decision (CombinedPatchInstall).</summary>
    public const string CombinedInstall = "combined_install";

    /// <summary>patch_install with <c>ignore_access_policy</c>: a manual installation on one node ignores "Turn off access to
    /// all Windows Update features", as a search can (older agents honored it only for Microsoft Update installations).</summary>
    public const string InstallIgnorePolicy = "install_ignore_policy";

    /// <summary>A running patch_install whose cancel the server requested stops before its next Windows Update step and
    /// is reported cancelled (InstallCancel); older agents finish the installation.</summary>
    public const string InstallCancel = "install_cancel";

    /// <summary>patch_install checks right before each installer call whether Windows waits for a restart and then installs no
    /// cumulative update (PendingRestart); older agents install it on top of one that still waits.</summary>
    public const string PendingRestartCheck = "pending_restart_check";

    /// <summary>Job set_au_options: sets "Configure Automatic Updates" to 7 on a server where no policy controls it (AuOptions).</summary>
    public const string AuOptions = "au_options";

    /// <summary>Job cluster_events: reads this node's own event logs for a cluster run (Cluster.Events.ClusterEventReader).</summary>
    public const string ClusterEvents = "cluster_events";

    /// <summary>The list as reported (lower case; letters, digits, "_").</summary>
    public static readonly IReadOnlyList<string> All = new[] { MicrosoftUpdateInstall, CombinedInstall, InstallIgnorePolicy, InstallCancel, PendingRestartCheck, AuOptions, ClusterEvents };
}
