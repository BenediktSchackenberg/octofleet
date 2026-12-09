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

    /// <summary>The list as reported (lower case; letters, digits, "_").</summary>
    public static readonly IReadOnlyList<string> All = new[] { MicrosoftUpdateInstall, CombinedInstall };
}
