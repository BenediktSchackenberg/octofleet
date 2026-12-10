using System;

namespace OctofleetAgent.Service;

/// <summary>
/// The agent's version. A release is X.Y.Z (its git tag; the build sets the assembly version X.Y.Z.0).
/// A local build is X.Y.Z.N, N commits after release X.Y.Z (scripts/publish-local-agent-release.sh):
/// it sorts above that release and below the next one, 0.10.0 &lt; 0.10.0.1 &lt; 0.10.0.12 &lt; 0.10.1.
/// All four parts count: an agent that saw itself as X.Y.Z would take its own X.Y.Z.N build again and again.
/// </summary>
public static class AgentVersion
{
    /// <summary>This agent's version: X.Y.Z, or X.Y.Z.N for a local build.</summary>
    public static string Running => Format(typeof(AgentVersion).Assembly.GetName().Version);

    /// <summary>X.Y.Z when the fourth part is 0 (a release), otherwise X.Y.Z.N.</summary>
    public static string Format(Version? version) =>
        version == null ? "0.0.0" : version.Revision > 0 ? version.ToString(4) : version.ToString(3);

    /// <summary>
    /// Whether <paramref name="candidate"/> is newer than <paramref name="current"/>, both X.Y.Z or X.Y.Z.N
    /// (a missing part counts as 0). Throws FormatException (or ArgumentException) for anything else.
    /// </summary>
    public static bool IsNewer(string candidate, string current) => Parse(candidate) > Parse(current);

    private static Version Parse(string text)
    {
        var version = Version.Parse(text);
        return new Version(version.Major, version.Minor, Math.Max(version.Build, 0), Math.Max(version.Revision, 0));
    }

    /// <summary>
    /// The same comparison for the update script: 1 if $new is newer than $installed, -1 if older, 0 if equal
    /// or not a version (the script then does not update). $installed is the agent EXE's FileVersion, all four
    /// parts (X.Y.Z.0 for a release, X.Y.Z.N for a local build).
    /// </summary>
    public const string PowerShellCompare = """
        function Compare-Version {
            param($installed, $new)
            try {
                $instParts = @($installed.Split('.') | ForEach-Object { [int]$_ })
                $newParts = @($new.Split('.') | ForEach-Object { [int]$_ })
                for ($i = 0; $i -lt [Math]::Max($instParts.Count, $newParts.Count); $i++) {
                    $inst = if ($i -lt $instParts.Count) { $instParts[$i] } else { 0 }
                    $newV = if ($i -lt $newParts.Count) { $newParts[$i] } else { 0 }
                    if ($newV -gt $inst) { return 1 }   # new is higher
                    if ($newV -lt $inst) { return -1 }  # new is lower (downgrade!)
                }
                return 0  # equal
            } catch {
                return 0
            }
        }
        """;
}
