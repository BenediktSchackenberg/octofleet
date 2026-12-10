namespace OctofleetAgent.Service;

/// <summary>An update picked for installation from Microsoft Update: the requested key (KB or UPDATE-...), its
/// update ID, title and the found IUpdate</summary>
public sealed record MicrosoftUpdatePick(string Key, string UpdateId, string? Title, object Update);

/// <summary>What the Microsoft Update search found of the picked updates</summary>
public sealed class MicrosoftUpdateSelection
{
    /// <summary>Found by their update ID, in the requested order</summary>
    public List<MicrosoftUpdatePick> Picked { get; } = new();
    /// <summary>Requested keys Microsoft Update no longer offers (no found update has their ID)</summary>
    public List<string> NotOffered { get; } = new();
    /// <summary>Requested keys the payload gives no update ID for: never installed by KB or title</summary>
    public List<string> WithoutId { get; } = new();
}

/// <summary>
/// "Install from Microsoft Update": updates picked from the "Not offered by WSUS" block (the comparison search,
/// <see cref="MicrosoftUpdateComparison"/>) are installed from Microsoft Update on this node only - a
/// patch_install job with <c>source: "microsoft_update"</c>, KBs and their update IDs.
/// - The search is the comparison's: ssOthers with the Microsoft Update service ID, the plan's criteria (drivers
///   only when the job asks for them); the service is registered for the Windows Update API only when it is
///   missing and removed again after the installation. Nothing persistent: no policy or registry value is
///   changed, the node stays a WSUS client and Automatic Updates keep WSUS.
/// - Selected by update ID only (the payload's ID per key - the server accepts only IDs of the node's last
///   comparison): an update is never picked by its KB or title. An ID Microsoft Update no longer offers fails
///   with <see cref="NoLongerOffered"/>.
/// - The same policies as the comparison: never past "Turn off access to all Windows Update features" (unless
///   the job carries <c>ignore_access_policy</c>, as the comparison it was picked from) or "Do not connect to any
///   Windows Update Internet locations"; a driver policy as for any installation
///   (<see cref="UpdateSearchPolicy.MayInstall"/>).
/// Agents before this ignore <c>source</c> and would search WSUS: the server sends it only to agents that have it.
/// Windows-free (COM objects as <c>dynamic</c>), tested with plain .NET fakes.
/// </summary>
public static class MicrosoftUpdateInstall
{
    /// <summary>The patch_install payload's <c>source</c> for an installation from Microsoft Update</summary>
    public const string Source = "microsoft_update";
    /// <summary>Why a picked update failed: Microsoft Update does not offer it any more</summary>
    public const string NoLongerOffered = "no longer offered by Microsoft Update";
    /// <summary>Why a picked update failed: the job names no update ID for it</summary>
    public const string NoUpdateId = "no update ID in the job - pick it again from the Microsoft Update search";
    public const string NotWsus = "The node does not get its updates from WSUS: install the update from its normal update list";

    /// <summary>The payload's source names Microsoft Update</summary>
    public static bool Requested(string? source) => string.Equals(source?.Trim(), Source, StringComparison.OrdinalIgnoreCase);

    /// <summary>Why the installation may not search Microsoft Update on this node (null: it may) - the
    /// comparison's rules</summary>
    public static string? NotAllowed(UpdateSearchPlan plan) =>
        MicrosoftUpdateComparison.NotAllowed(plan) is { } refused ? (refused.Reason == "not_wsus" ? NotWsus : refused.Error) : null;

    /// <summary>
    /// The picked updates among <paramref name="found"/> (the Microsoft Update search's updates): by the update ID
    /// <paramref name="updateIds"/> gives per key (case-insensitive), never by KB or title. A driver only when
    /// <see cref="UpdateSearchPolicy.MayInstall"/> allows it (chosen by its update ID).
    /// </summary>
    public static MicrosoftUpdateSelection Select(IEnumerable<object> found, IEnumerable<string> keys,
        IReadOnlyDictionary<string, string> updateIds, UpdateSearchPlan plan, Action<string>? log = null)
    {
        var byId = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
        foreach (var update in found)
        {
            var id = WindowsUpdateItems.UpdateId(update, log);
            if (id != null && !byId.ContainsKey(id)) byId[id] = update;
        }
        var selection = new MicrosoftUpdateSelection();
        foreach (var key in keys.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            if (!updateIds.TryGetValue(key, out var id) || string.IsNullOrWhiteSpace(id))
            {
                selection.WithoutId.Add(key);
                continue;
            }
            id = id.Trim();
            if (!byId.TryGetValue(id, out var update))
            {
                selection.NotOffered.Add(key);
                continue;
            }
            dynamic u = update;
            int type = WindowsUpdateItems.Read(() => Convert.ToInt32((object?)u.Type ?? 1), 1, "Type", log);
            if (!UpdateSearchPolicy.MayInstall(plan, type, id, updateIds.Values))
            {
                selection.NotOffered.Add(key);
                continue;
            }
            string? title = WindowsUpdateItems.Read(() => WindowsUpdateItems.Text((object?)u.Title), null, "Title", log);
            selection.Picked.Add(new MicrosoftUpdatePick(key, id, title, update));
        }
        return selection;
    }

    /// <summary>How long the search before an installation may take (the installation itself is never stopped)</summary>
    public static readonly TimeSpan SearchLimit = MicrosoftUpdateComparison.MaximumBudget;

    /// <summary>The search for the installation: Microsoft Update with the plan's criteria (the comparison's),
    /// asynchronously - <paramref name="control"/>'s time limit (or the agent's stop) cancels it
    /// (<see cref="MicrosoftUpdateSearchJob"/>); it returns when the search has ended. Returns the searcher, its
    /// updates and result code, or <c>Cancelled</c> (the text for the job) when it was cancelled. The caller
    /// keeps the service registered until the installation is done
    /// (<see cref="MicrosoftUpdateComparison.Unregister"/>).</summary>
    public static (object Searcher, List<object> Updates, int ResultCode, string? Cancelled) Search(object session, UpdateSearchPlan plan,
        Action<string>? log = null, SearchControl? control = null)
    {
        control ??= SearchControl.None;
        dynamic searcher = MicrosoftUpdateComparison.Searcher(session);
        var criteria = MicrosoftUpdateComparison.Criteria(plan);
        log?.Invoke($"Search against Microsoft Update for the installation ({criteria})");
        var run = MicrosoftUpdateSearchJob.Run((object)searcher, criteria, control, log);
        var updates = new List<object>();
        if (run.Result == null)
            return ((object)searcher, updates, MicrosoftUpdateSearchJob.OrcAborted, run.CancelledText(control.Limit));
        dynamic result = run.Result;
        foreach (object update in result.Updates) updates.Add(update);
        return ((object)searcher, updates, (int)result.ResultCode, null);
    }
}
