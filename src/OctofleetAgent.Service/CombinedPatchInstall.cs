using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>One pass of a patch_install job: the updates of one source, installed by one installer call</summary>
/// <param name="Source">wsus (the node's normal search: WSUS or Windows Update) or microsoft_update (picked from
/// the Microsoft Update search, not approved in WSUS)</param>
/// <param name="KbIds">The requested keys (KB or UPDATE-...)</param>
/// <param name="UpdateIds">The update ID per key, as the server knows it</param>
/// <param name="IncludeDrivers">Drivers chosen by their update ID ("Include drivers this time")</param>
/// <param name="IgnoreAccessPolicy">Microsoft Update only: the comparison it was picked from was made past the
/// access policy ("Search anyway"); the server sets it</param>
public sealed record InstallPass(string Source, List<string> KbIds, Dictionary<string, string> UpdateIds,
    bool IncludeDrivers, bool IgnoreAccessPolicy);

/// <summary>
/// One installation for updates ticked in both lists of a WSUS node: a patch_install job whose payload has the
/// WSUS part as always (<c>kb_ids</c>, <c>update_ids</c>) and a <c>microsoft_update</c> object
/// (<c>{kb_ids, update_ids, ignore_access_policy?}</c>) with the updates picked from the "Not offered by WSUS"
/// block.
/// - Two passes, one after the other, never one installer call for updates of two services: first the WSUS
///   updates (the normal search and installer), then the Microsoft Update ones (as an installation from
///   Microsoft Update alone: ssOthers + the Microsoft Update service, selected by update ID, one Microsoft Update
///   search at a time).
/// - A failed pass does not skip the other - unless Windows says after the first pass that it needs a restart
///   before anything else can install (IUpdateInstaller.RebootRequiredBeforeInstallation): then the second pass
///   is not started and its updates are reported "postponed" (<see cref="Postponed"/>).
/// - One reboot decision at the end: the passes install without restarting; a restart required by either pass
///   gets the job's reboot policy once.
/// - The result has one outcome per update and its source (<see cref="PatchInstallResult.Sources"/>).
/// A payload without <c>microsoft_update</c> (one source per job, older servers) is installed exactly as before.
/// Windows-free: the passes and the reboot are delegates (PatchInstaller on the node, fakes in the tests).
/// </summary>
public static class CombinedPatchInstall
{
    /// <summary>The payload key of the Microsoft Update part</summary>
    public const string PayloadKey = "microsoft_update";
    /// <summary>The source of the Microsoft Update pass (= MicrosoftUpdateInstall.Source)</summary>
    public const string MicrosoftUpdate = "microsoft_update";
    /// <summary>The source of the first pass when the installer does not name one</summary>
    public const string Wsus = "wsus";
    /// <summary>The outcome of an update whose pass was not started because Windows needs a restart first</summary>
    public const string PostponedOutcome = "postponed";
    public const string Postponed = "postponed until after the restart: Windows needs a restart before more updates can install";

    /// <summary>The Microsoft Update part of a patch_install payload; null when there is none (a job with one
    /// source, as before) or it names no update</summary>
    public static InstallPass? MicrosoftUpdatePart(JsonElement payload)
    {
        if (payload.ValueKind != JsonValueKind.Object || !payload.TryGetProperty(PayloadKey, out var part)
            || part.ValueKind != JsonValueKind.Object)
            return null;
        var kbs = Keys(part);
        if (kbs.Count == 0) return null;
        return new InstallPass(MicrosoftUpdate, kbs, UpdateIds(part), True(part, "include_drivers"), True(part, "ignore_access_policy"));
    }

    /// <summary>The <c>kb_ids</c> of a payload or part (strings only, each once, in order)</summary>
    public static List<string> Keys(JsonElement element)
    {
        var keys = new List<string>();
        if (element.ValueKind == JsonValueKind.Object && element.TryGetProperty("kb_ids", out var arr) && arr.ValueKind == JsonValueKind.Array)
            foreach (var item in arr.EnumerateArray())
                if (item.ValueKind == JsonValueKind.String && item.GetString() is { Length: > 0 } s
                    && !keys.Contains(s, StringComparer.OrdinalIgnoreCase))
                    keys.Add(s);
        return keys;
    }

    /// <summary>The <c>update_ids</c> object of a payload or part: update ID per key</summary>
    public static Dictionary<string, string> UpdateIds(JsonElement element)
    {
        var ids = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (element.ValueKind == JsonValueKind.Object && element.TryGetProperty("update_ids", out var obj) && obj.ValueKind == JsonValueKind.Object)
            foreach (var p in obj.EnumerateObject())
                if (p.Value.ValueKind == JsonValueKind.String && p.Value.GetString() is { Length: > 0 } id)
                    ids[p.Name] = id;
        return ids;
    }

    private static bool True(JsonElement element, string name) =>
        element.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.True;

    /// <summary>
    /// Runs the passes in order - <paramref name="wsus"/> (skipped when it names no update), then
    /// <paramref name="microsoftUpdate"/> - with <paramref name="install"/> (which must not restart the node),
    /// then calls <paramref name="decideReboot"/> once with whether either pass needs a restart. Returns the
    /// merged result.
    /// </summary>
    public static async Task<PatchInstallResult> RunAsync(InstallPass wsus, InstallPass microsoftUpdate,
        Func<InstallPass, Task<PatchInstallResult>> install, Action<bool> decideReboot, Action<string>? log = null,
        InstallCancel? cancel = null)
    {
        var results = new List<(InstallPass Pass, PatchInstallResult Result)>();
        bool postpone = false;
        if (wsus.KbIds.Count > 0)
        {
            var first = await RunPass(wsus, install, log);
            results.Add((wsus, first));
            postpone = first.RebootRequiredBeforeMore;
        }
        if (!postpone && cancel?.StopBefore("the Microsoft Update pass") == true)
        {
            // the job's cancel was requested: the Microsoft Update pass does not start
            var stopped = new PatchInstallResult { Source = microsoftUpdate.Source };
            InstallCancel.MarkCancelled(stopped, microsoftUpdate.KbIds);
            results.Add((microsoftUpdate, stopped));
        }
        else if (postpone)
        {
            log?.Invoke($"Windows needs a restart before more updates can install: the Microsoft Update pass is postponed ({string.Join(", ", microsoftUpdate.KbIds)})");
            results.Add((microsoftUpdate, PostponedResult(microsoftUpdate)));
        }
        else
        {
            results.Add((microsoftUpdate, await RunPass(microsoftUpdate, install, log)));
        }
        var merged = Merge(results);
        decideReboot(merged.RebootRequired);
        return merged;
    }

    /// <summary>One pass; an exception fails its updates (with the message) and does not stop the next pass</summary>
    private static async Task<PatchInstallResult> RunPass(InstallPass pass, Func<InstallPass, Task<PatchInstallResult>> install, Action<string>? log)
    {
        log?.Invoke($"Installing {pass.KbIds.Count} update(s) from {(pass.Source == MicrosoftUpdate ? "Microsoft Update (not approved in WSUS)" : "the node's update source")}: {string.Join(", ", pass.KbIds)}");
        try
        {
            return await install(pass);
        }
        catch (Exception ex)
        {
            log?.Invoke($"The {pass.Source} pass failed: {ex.Message}");
            var failed = new PatchInstallResult { ErrorMessage = ex.Message };
            foreach (var kb in pass.KbIds) failed.FailBeforeInstall(kb, ex.Message);
            PatchInstallCheck.FillOutcomes(failed);
            return failed;
        }
    }

    private static PatchInstallResult PostponedResult(InstallPass pass)
    {
        var r = new PatchInstallResult { Source = pass.Source };
        foreach (var kb in pass.KbIds)
        {
            r.Outcomes[kb] = new PatchOutcome(PostponedOutcome);
            r.Reasons[kb] = Postponed;
        }
        return r;
    }

    /// <summary>The passes' results as one: every list and map joined, each update with its pass's source; the
    /// error and note per source; a restart when either needs one; success only when every update is
    /// installed or needed nothing (a postponed update is not a success)</summary>
    public static PatchInstallResult Merge(IReadOnlyList<(InstallPass Pass, PatchInstallResult Result)> results)
    {
        var merged = new PatchInstallResult();
        var errors = new List<string>();
        var notes = new List<string>();
        var postponed = new List<string>();
        foreach (var (pass, r) in results)
        {
            string source = pass.Source == MicrosoftUpdate ? MicrosoftUpdate : r.Source ?? Wsus;
            string label = pass.Source == MicrosoftUpdate ? "Microsoft Update" : "WSUS";
            merged.Source ??= source;
            merged.RebootRequired |= r.RebootRequired;
            merged.RebootRequiredBeforeMore |= r.RebootRequiredBeforeMore;
            merged.Cancelled |= r.Cancelled;
            foreach (var kb in r.InstalledKBs) if (!merged.InstalledKBs.Contains(kb, StringComparer.OrdinalIgnoreCase)) merged.InstalledKBs.Add(kb);
            foreach (var kb in r.FailedKBs) if (!merged.FailedKBs.Contains(kb, StringComparer.OrdinalIgnoreCase)) merged.FailedKBs.Add(kb);
            foreach (var (k, v) in r.Details) merged.Details[k] = v;
            foreach (var (k, v) in r.Outcomes) merged.Outcomes[k] = v;
            foreach (var (k, v) in r.Reasons) merged.Reasons[k] = v;
            foreach (var (k, v) in r.Titles) merged.Titles[k] = v;
            foreach (var kb in pass.KbIds.Concat(r.Outcomes.Keys)) merged.Sources[kb] = source;
            postponed.AddRange(r.Outcomes.Where(o => o.Value.Outcome == PostponedOutcome).Select(o => o.Key));
            if (!string.IsNullOrEmpty(r.ErrorMessage)) errors.Add($"{label}: {r.ErrorMessage}");
            if (!string.IsNullOrEmpty(r.Note)) notes.Add($"{label}: {r.Note}");
            merged.SearchBefore ??= r.SearchBefore;
        }
        if (postponed.Count > 0) errors.Add($"Microsoft Update: {string.Join(", ", postponed)} {Postponed}");
        merged.ErrorMessage = errors.Count > 0 ? string.Join("; ", errors) : null;
        merged.Note = notes.Count > 0 ? string.Join("; ", notes) : null;
        merged.Success = merged.FailedKBs.Count == 0 && postponed.Count == 0 && !merged.Cancelled;
        return merged;
    }
}
