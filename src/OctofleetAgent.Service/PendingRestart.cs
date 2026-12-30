using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>What Windows says about a restart it waits for, each part read on its own (null: not readable)</summary>
/// <param name="UpdateAgent">ISystemInformation.RebootRequired (Microsoft.Update.SystemInfo)</param>
/// <param name="UpdateKey">The registry key WindowsUpdate\Auto Update\RebootRequired exists</param>
/// <param name="ServicingKey">The registry key Component Based Servicing\RebootPending exists</param>
/// <param name="PendingPackages">The servicing packages (Package_for_RollupFix~..., the key names) that wait for the
/// restart to finish their installation or removal; null: not readable</param>
public sealed record PendingRestartRead(bool? UpdateAgent, bool? UpdateKey, bool? ServicingKey, IReadOnlyList<string>? PendingPackages)
{
    /// <summary>Servicing (CBS) waits for a restart: its own key, or a cumulative update's package. Null: not readable.</summary>
    public bool? Servicing => ServicingKey == true || PendingPackages is { Count: > 0 } ? true
        : ServicingKey == null || PendingPackages == null ? null : false;

    /// <summary>Whether Windows waits for a restart: any part says so; null when none does and one could not be read</summary>
    public bool? Pending => UpdateAgent == true || UpdateKey == true || Servicing == true ? true
        : UpdateAgent == null || UpdateKey == null || Servicing == null ? null : false;

    public override string ToString() => string.Join(", ",
        $"Windows Update {Say(UpdateAgent)}", $"RebootRequired key {Say(UpdateKey)}", $"servicing key {Say(ServicingKey)}",
        PendingPackages == null ? "cumulative update packages not read"
            : PendingPackages.Count == 0 ? "no cumulative update package pending" : $"pending: {string.Join(", ", PendingPackages)}");

    private static string Say(bool? value) => value switch { true => "yes", false => "no", null => "not read" };
}

/// <summary>
/// Octofleet's rule (its own, not a sentence from Microsoft's documentation): no cumulative update is installed while
/// Windows waits for a restart - never one on top of another that still waits to finish. Not knowing whether a restart
/// is pending counts as pending.
///
/// Microsoft gives an update no property "this is a cumulative update", and the title is in the node's language. So the
/// rule is turned around: an update is held unless something that does not depend on the language says it is none -
/// its classification ID (definition update, driver) or the product name ".NET", which no language translates.
/// </summary>
public static class PendingRestart
{
    public const string Postponed =
        "Windows waits for a restart: no cumulative update is installed before it. Restart the node, then install it again";
    public const string PostponedUnknown =
        "Not known whether Windows waits for a restart (it could not be read): no cumulative update is installed then. Restart the node, then install it again";

    private static readonly Regex DotNet = new(@"(?<![\w])\.NET\b", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    /// <summary>The Malicious Software Removal Tool: always this KB, a program that runs once</summary>
    private const string RemovalTool = "KB890830";

    /// <summary>Whether the update may be an operating system cumulative update (anything not known to be none)</summary>
    public static bool MayBeCumulative(string? key, string? title, IEnumerable<string?>? categoryIds)
    {
        foreach (var raw in categoryIds ?? Array.Empty<string?>())
        {
            var id = raw?.Trim().Trim('{', '}');
            if (UpdateClassifications.DefinitionUpdates.Equals(id, StringComparison.OrdinalIgnoreCase)
                || UpdateClassifications.Drivers.Equals(id, StringComparison.OrdinalIgnoreCase)) return false;
        }
        if (RemovalTool.Equals(key, StringComparison.OrdinalIgnoreCase)) return false;
        return title == null || !DotNet.IsMatch(title);
    }

    /// <summary>Why a cumulative update must not go in now; null: it may. <paramref name="before"/> is what was read when
    /// this installation began, <paramref name="now"/> right before the installer call. The updates installed in between by
    /// the same job (SQL Server, which goes first) may set Windows Update's own flag - that alone does not hold the
    /// cumulative update; servicing waiting for a restart always does.</summary>
    public static string? Hold(PendingRestartRead before, PendingRestartRead now)
    {
        if (before.Pending == true || now.Servicing == true) return Postponed;
        if (before.Pending == null || now.Servicing == null) return PostponedUnknown;
        return null;
    }

    /// <summary>The key names of the cumulative update packages that wait for a restart (CBS states install pending and
    /// uninstall pending, as DISM shows them), from every package key with its CurrentState</summary>
    public static List<string> PendingRollups(IEnumerable<(string Name, int? State)> packages) =>
        packages.Where(p => p.Name.StartsWith("Package_for_RollupFix", StringComparison.OrdinalIgnoreCase)
                && Inventory.CbsPackages.StateName(p.State) is ("installPending" or "uninstallPending"))
            .Select(p => p.Name).ToList();
}
