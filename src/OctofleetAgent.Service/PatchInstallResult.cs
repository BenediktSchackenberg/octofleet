using System.Text.Json;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>An update's result: the WUA result code (2 succeeded, 3 with errors, 4 failed, 5 aborted),
/// its HRESULT, and where it comes from ("installer" or "history")</summary>
public record PatchDetail(int ResultCode, int HResult, string Source);

/// <summary>An entry of the Windows Update history (IUpdateHistoryEntry); Operation 1 = installation</summary>
public record PatchHistoryEntry(string? Kb, DateTime DateUtc, int Operation, int ResultCode, int HResult, string? UpdateId = null);

/// <summary>An update Windows knows (installed, or offered by the search): its key (KB or UPDATE-...),
/// its UpdateID and the update IDs it replaces (IUpdate.SupersededUpdateIDs)</summary>
public record KnownUpdate(string? Key, string? UpdateId, IReadOnlyList<string> Supersedes);

/// <summary>
/// What happened to one requested update: installed, failed, already_installed (Windows installed it
/// before, e.g. by itself after the list was read), replaced (a newer update supersedes it; ReplacedBy
/// when Windows says which) or not_offered (Windows no longer offers it and nothing says why).
/// </summary>
public record PatchOutcome(string Outcome, string? ReplacedBy = null, DateTime? DateUtc = null);

public class PatchInstallResult
{
    public bool Success { get; set; }
    public bool RebootRequired { get; set; }
    public List<string> InstalledKBs { get; set; } = new();
    public List<string> FailedKBs { get; set; } = new();
    /// <summary>Per KB: result code and HRESULT</summary>
    public Dictionary<string, PatchDetail> Details { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    public string? ErrorMessage { get; set; }
    /// <summary>Result of the update search after the installation (null: not run)</summary>
    public string? SearchAfter { get; set; }
    /// <summary>Result of the update search before the installation (payload "search_first"; null: not run)</summary>
    public string? SearchBefore { get; set; }
    /// <summary>Per requested update: what happened to it</summary>
    public Dictionary<string, PatchOutcome> Outcomes { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Requested updates that needed no installation (already installed, replaced, no longer offered), in words</summary>
    public string? Note { get; set; }
    /// <summary>Titles of requested updates without a KB ("UPDATE-..." keys), so the server and the UI can
    /// name them by title instead of the key</summary>
    public Dictionary<string, string> Titles { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Where the updates were searched and installed from: wsus or windows_update (the node's normal
    /// source), microsoft_update (picked from the Microsoft Update search, not approved in WSUS)</summary>
    public string? Source { get; set; }
    /// <summary>Per KB: why it failed in words, when Windows gave no code for it (e.g. "no longer offered by
    /// Microsoft Update") - the result's hint</summary>
    public Dictionary<string, string> Reasons { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Per update: the source it was installed from, when one job installed from two (WSUS and Microsoft
    /// Update, <see cref="CombinedPatchInstall"/>); empty otherwise (the job's <see cref="Source"/> holds for all)</summary>
    public Dictionary<string, string> Sources { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Windows needs a restart before anything else can install (IUpdateInstaller.RebootRequiredBeforeInstallation
    /// after this installation): a following pass of the same job is postponed. Not part of the JSON.</summary>
    public bool RebootRequiredBeforeMore { get; set; }
    /// <summary>Why the restart the updates need did not happen: "restart needed - not done: cluster node" (a failover
    /// cluster node is never restarted by Octofleet); null otherwise</summary>
    public string? RestartNote { get; set; }
    /// <summary>The job's cancel was requested and the agent stopped before some of its updates (their outcome is
    /// <see cref="InstallCancel.Outcome"/>); the job is reported as cancelled</summary>
    public bool Cancelled { get; set; }

    /// <summary>Keeps the title of a KB-less update (key "UPDATE-..."); KB updates are named by their KB</summary>
    public void AddTitle(string key, string? title)
    {
        if (!key.StartsWith("UPDATE-", StringComparison.OrdinalIgnoreCase) || string.IsNullOrWhiteSpace(title) || Titles.Count >= 200) return;
        var text = title.Trim();
        Titles[key] = text.Length > 200 ? text[..200] : text;
    }

    public string ToJson() => JsonSerializer.Serialize(new
    {
        installed = InstalledKBs,
        failed = FailedKBs,
        reboot_required = RebootRequired,
        restart_note = RestartNote,
        cancelled = Cancelled,
        error = ErrorMessage,
        search_after = SearchAfter,
        search_before = SearchBefore,
        note = Note,
        titles = Titles,
        source = Source,
        outcomes = Outcomes.ToDictionary(o => o.Key, o => new
        {
            outcome = o.Value.Outcome,
            replaced_by = o.Value.ReplacedBy,
            date = o.Value.DateUtc?.ToString("yyyy-MM-ddTHH:mm:ssZ", System.Globalization.CultureInfo.InvariantCulture),
            source = Sources.TryGetValue(o.Key, out var from) ? from : null,
            hint = (o.Value.Outcome == CombinedPatchInstall.PostponedOutcome || o.Value.Outcome == PatchInstallCheck.NotStartedOutcome
                    || o.Value.Outcome == InstallCancel.Outcome)
                && Reasons.TryGetValue(o.Key, out var why) ? why : null,
        }),
        details = Details.ToDictionary(d => d.Key, d => new
        {
            result_code = d.Value.ResultCode,
            hresult = $"0x{d.Value.HResult:X8}",
            // Windows' own message for the code, in the node's language (the server explains the codes it knows)
            hresult_text = WindowsErrorText.For(d.Value.HResult),
            source = d.Value.Source,
            hint = Reasons.TryGetValue(d.Key, out var reason) ? reason : PatchInstallCheck.Hint(d.Value.HResult),
        }),
    });

    /// <summary>A requested update that failed before the installation, with the reason in words (no code)</summary>
    public void FailBeforeInstall(string key, string reason)
    {
        if (!FailedKBs.Contains(key, StringComparer.OrdinalIgnoreCase)) FailedKBs.Add(key);
        Details[key] = new PatchDetail(PatchInstallCheck.Failed, 0, "search");
        Reasons[key] = reason;
    }
}

public static class PatchInstallCheck
{
    public const int NotStarted = 0, Failed = 4, Aborted = 5;
    /// <summary>An update Windows never started: an update before it in the same installation failed and Windows
    /// cancelled the rest (the installer's result code 0; the history says 0x80242008)</summary>
    public const string NotStartedOutcome = "not_started";
    /// <summary>WU_E_CALL_CANCELLED</summary>
    public const int CallCancelled = unchecked((int)0x8024000B);
    /// <summary>WU_E_UH_OPERATIONCANCELLED</summary>
    public const int OperationCancelled = unchecked((int)0x80242008);
    /// <summary>CBS_E_NEW_SERVICING_STACK_REQUIRED</summary>
    public const int NewServicingStackRequired = unchecked((int)0x800F0823);

    /// <summary>
    /// The installer can report an update as installed while the Windows Update history records it as
    /// failed - e.g. a cumulative update whose newer servicing stack Windows installs first
    /// (0x800F0823): it needs a restart and is offered again afterwards. Such KBs move to the failed
    /// ones, with the history's HRESULT; the error message names them.
    /// </summary>
    public static void ApplyHistory(PatchInstallResult result, IEnumerable<PatchHistoryEntry> history, DateTime sinceUtc)
    {
        var entries = history.ToList();
        var messages = new List<string>();
        foreach (var kb in result.InstalledKBs.ToList())
        {
            var entry = entries
                .Where(h => h.Operation == 1 && h.DateUtc >= sinceUtc && string.Equals(h.Kb, kb, StringComparison.OrdinalIgnoreCase))
                .OrderByDescending(h => h.DateUtc)
                .FirstOrDefault();
            if (entry == null || (entry.ResultCode != Failed && entry.ResultCode != Aborted)) continue;
            result.InstalledKBs.Remove(kb);
            result.FailedKBs.Add(kb);
            result.Details[kb] = new PatchDetail(entry.ResultCode, entry.HResult, "history");
            messages.Add($"{kb}: 0x{entry.HResult:X8}" + (Hint(entry.HResult) is string hint ? $" – {hint}" : ""));
        }
        if (messages.Count > 0)
            result.ErrorMessage = string.Join("; ", new[] { result.ErrorMessage }.Where(m => !string.IsNullOrEmpty(m)).Concat(messages));
        result.Success = result.FailedKBs.Count == 0;
    }

    /// <summary>
    /// Requested updates the fresh search no longer offers: the list on the server was older than what
    /// Windows did meanwhile (it installs updates by itself, and a newer cumulative update replaces the
    /// older one). Not an installation error:
    /// - Windows reports it as installed (search IsInstalled=1, by KB or UpdateID), or the update history
    ///   has a successful installation of it -> already_installed (with the history's date);
    /// - an installed or offered update supersedes it -> replaced (by that update);
    /// - otherwise -> not_offered.
    /// <paramref name="requestedIds"/>: the UpdateID per key when the server knows it (payload update_ids);
    /// keys "UPDATE-xxxxxxxx" also match by that UpdateID prefix.
    /// </summary>
    public static Dictionary<string, PatchOutcome> ClassifyMissing(IEnumerable<string> missing,
        IReadOnlyDictionary<string, string> requestedIds, IEnumerable<KnownUpdate> installed,
        IEnumerable<KnownUpdate> offered, IEnumerable<PatchHistoryEntry> history)
    {
        var installedList = installed.ToList();
        var offeredList = offered.ToList();
        var historyList = history.ToList();
        var outcomes = new Dictionary<string, PatchOutcome>(StringComparer.OrdinalIgnoreCase);
        foreach (var key in missing)
        {
            requestedIds.TryGetValue(key, out var requestedId);
            var prefix = key.StartsWith("UPDATE-", StringComparison.OrdinalIgnoreCase) ? key.Substring(7) : null;
            bool SameUpdate(string? k, string? id) =>
                string.Equals(k, key, StringComparison.OrdinalIgnoreCase)
                || (!string.IsNullOrEmpty(id) && !string.IsNullOrEmpty(requestedId) && string.Equals(id, requestedId, StringComparison.OrdinalIgnoreCase))
                || (!string.IsNullOrEmpty(id) && !string.IsNullOrEmpty(prefix) && id.StartsWith(prefix, StringComparison.OrdinalIgnoreCase));

            var lastSuccess = historyList
                .Where(h => h.Operation == 1 && (h.ResultCode == 2 || h.ResultCode == 3) && SameUpdate(h.Kb, h.UpdateId))
                .OrderByDescending(h => h.DateUtc)
                .FirstOrDefault();
            if (installedList.Any(u => SameUpdate(u.Key, u.UpdateId)) || lastSuccess != null)
            {
                outcomes[key] = new PatchOutcome("already_installed", null, lastSuccess?.DateUtc);
                continue;
            }

            // Superseded: by the UpdateID the server sent, or (UPDATE- keys) by its prefix
            bool Replaces(KnownUpdate u) => u.Supersedes.Any(id =>
                (!string.IsNullOrEmpty(requestedId) && string.Equals(id, requestedId, StringComparison.OrdinalIgnoreCase))
                || (!string.IsNullOrEmpty(prefix) && id.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)));
            var newer = installedList.FirstOrDefault(Replaces) ?? offeredList.FirstOrDefault(Replaces);
            outcomes[key] = newer != null
                ? new PatchOutcome("replaced", newer.Key)
                : new PatchOutcome("not_offered");
        }
        return outcomes;
    }

    /// <summary>The note for requested updates that needed no installation, e.g.
    /// "KB1 already installed; KB2 replaced by KB3; KB4 no longer offered by Windows Update"</summary>
    public static string? Describe(IReadOnlyDictionary<string, PatchOutcome> outcomes)
    {
        var parts = new List<string>();
        foreach (var (key, o) in outcomes.OrderBy(o => o.Key, StringComparer.OrdinalIgnoreCase))
        {
            switch (o.Outcome)
            {
                case "already_installed":
                    parts.Add(o.DateUtc is DateTime d ? $"{key} already installed ({d:yyyy-MM-dd})" : $"{key} already installed");
                    break;
                case "replaced":
                    parts.Add(o.ReplacedBy != null ? $"{key} replaced by {o.ReplacedBy}" : $"{key} replaced by a newer update");
                    break;
                case "not_offered":
                    parts.Add($"{key} no longer offered by Windows Update");
                    break;
            }
        }
        return parts.Count == 0 ? null : string.Join("; ", parts);
    }

    /// <summary>Installed and failed updates get their outcome too (the others were classified before): a failed
    /// update the installer never started is not_started; a postponed update keeps its outcome and is no success</summary>
    public static void FillOutcomes(PatchInstallResult result)
    {
        foreach (var kb in result.InstalledKBs) result.Outcomes[kb] = new PatchOutcome("installed");
        foreach (var kb in result.FailedKBs)
            result.Outcomes[kb] = new PatchOutcome(result.Details.TryGetValue(kb, out var d) && d.Source == "installer"
                && d.ResultCode == NotStarted ? NotStartedOutcome : "failed");
        result.Success = result.FailedKBs.Count == 0
            && !result.Outcomes.Values.Any(o => o.Outcome == CombinedPatchInstall.PostponedOutcome || o.Outcome == InstallCancel.Outcome);
    }

    /// <summary>Why an update was not started, naming the update whose failure stopped the installation</summary>
    public static string NotStartedReason(string? stoppedAt) => stoppedAt != null
        ? $"Windows did not start it: the installation stopped after {stoppedAt} failed; install it again"
        : "Windows did not start it: the installation stopped before it; install it again";

    /// <summary>Whether the node needs a restart after an installation: the installation says so, an installed update
    /// says so (a cancelled installation reports false overall), or Windows waits for one after something was
    /// installed</summary>
    public static bool RebootNeeded(bool installationSays, IEnumerable<bool> installedUpdatesSay, bool installedAny, bool windowsWaits)
        => installationSays || installedUpdatesSay.Any(x => x) || (installedAny && windowsWaits);

    /// <summary>A short explanation for HRESULTs that need an action</summary>
    public static string? Hint(int hresult) => hresult switch
    {
        NewServicingStackRequired => "Windows installed a newer servicing stack first; restart the node and install this update again",
        CallCancelled => "the installation was cancelled (an installer refused to run, e.g. SQL Server setup while a restart is pending)",
        OperationCancelled => "Windows cancelled it because an update before it in the same installation failed; install it again",
        _ => null,
    };
}

/// <summary>
/// The order of one installation. SQL Server setup refuses to run while Windows waits for a restart ("A computer
/// restart is required", exit 3010; Windows Update reports 0x8024000B), and Windows then cancels every update after
/// it in the same installation (0x80242008). So SQL Server updates install first, in their own installation,
/// before a cumulative update can leave a restart pending; when Windows already waits for one, they are postponed
/// (with the reason). So is every update that may be a cumulative one (<see cref="PendingRestart"/>); the others install.
/// </summary>
public static class InstallOrder
{
    private static readonly Regex SqlServer = new(@"\bSQL Server\b", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    public const string WaitsForRestart =
        "SQL Server updates install only while Windows does not wait for a restart: restart the node, then install it again";

    /// <summary>An update whose installer refuses to run while a restart is pending</summary>
    public static bool NeedsNoPendingRestart(string? title) => title != null && SqlServer.IsMatch(title);

    /// <summary>The updates (by index, in the given order) as installations: First (SQL Server, alone), Others; and
    /// Postponed: SQL Server while Windows waits for a restart. The cumulative updates among Others are held right
    /// before their installer call (<see cref="Split"/>), not here: the state may change until then.</summary>
    public static (List<int> First, List<int> Others, List<int> Postponed) Plan(IReadOnlyList<string?> titles, bool restartPending)
    {
        var first = new List<int>();
        var rest = new List<int>();
        var postponed = new List<int>();
        for (int i = 0; i < titles.Count; i++)
        {
            if (!NeedsNoPendingRestart(titles[i])) rest.Add(i);
            else if (restartPending) postponed.Add(i);
            else first.Add(i);
        }
        return (first, rest, postponed);
    }

    /// <summary>One installer call's updates, decided right before it: Install, and Held - those that may be a cumulative
    /// update while <paramref name="hold"/> (PendingRestart.Hold) gives a reason</summary>
    public static (List<int> Install, List<int> Held) Split(IReadOnlyList<int> batch, Func<int, bool> mayBeCumulative, string? hold)
    {
        var install = new List<int>();
        var held = new List<int>();
        foreach (int i in batch) (hold != null && mayBeCumulative(i) ? held : install).Add(i);
        return (install, held);
    }

    /// <summary>The job's error with the postponed updates and why ("KB1, KB2: Windows waits for a restart: ..."); the error
    /// as it was when none was postponed</summary>
    public static string? PostponedMessage(PatchInstallResult result, string? error)
    {
        var parts = result.Outcomes.Where(o => o.Value.Outcome == CombinedPatchInstall.PostponedOutcome)
            .GroupBy(o => result.Reasons.GetValueOrDefault(o.Key) ?? "postponed")
            .Select(g => $"{string.Join(", ", g.Select(o => o.Key))}: {g.Key}");
        var text = string.Join("; ", new[] { error }.Where(e => !string.IsNullOrEmpty(e)).Concat(parts!));
        return text.Length == 0 ? null : text;
    }
}
