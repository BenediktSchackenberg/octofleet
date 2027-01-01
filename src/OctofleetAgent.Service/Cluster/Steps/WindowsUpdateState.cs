using System.Diagnostics;
using System.Globalization;
using System.Management;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>
/// The update check's reads on Windows (read only): the registry (build, pending restart, the WSUS server), a Windows
/// Update search from the node's configured source (the same plan as the agent's own scans: WSUS when configured,
/// nothing online when a policy blocks it) for the installed and the pending updates, and Win32_QuickFixEngineering.
/// The search runs on its own thread within the time limit; one that does not finish is a failed scan (the COM call
/// cannot be cancelled and ends in the background).
/// </summary>
public sealed class WindowsUpdateState : IUpdateStateReader
{
    public UpdateState ReadLocal()
    {
        var reg = ClusterInventoryProbe.ReadRegistry();
        var reasons = new List<string>();
        if (reg.WuRebootRequired) reasons.Add("Windows Update: RebootRequired");
        if (reg.CbsRebootPending) reasons.Add("servicing (CBS): RebootPending");
        string? build = int.TryParse(reg.CurrentBuildNumber, NumberStyles.Integer, CultureInfo.InvariantCulture, out var b)
            ? (reg.Ubr is { } u ? string.Create(CultureInfo.InvariantCulture, $"{b}.{u}") : b.ToString(CultureInfo.InvariantCulture))
            : null;
        return new UpdateState
        {
            Build = build,
            RestartPending = reg.WuRebootRequired || reg.CbsRebootPending,
            RestartReasons = reasons,
            PendingRollups = reg.PendingRollups?.ToList(),
            Source = reg.UseWuServer == 1 && !string.IsNullOrWhiteSpace(reg.WuServer) ? $"WSUS {reg.WuServer.Trim()}" : "Windows Update",
        };
    }

    public UpdateState Scan(TimeSpan limit, CancellationToken ct)
    {
        var local = ReadLocal();
        var watch = Stopwatch.StartNew();
        HashSet<string>? installed = null, pending = null;
        string? error = null;
        try
        {
            var plan = PatchScanner.CurrentPlan();
            if (plan.Blocked)
                error = UpdateSearchPlan.BlockedError;
            else
            {
                var search = Task.Run(() => Search(plan.Criteria, plan.ServerSelection), CancellationToken.None);
                var index = Task.WaitAny(new Task[] { search }, (int)Math.Min(limit.TotalMilliseconds, int.MaxValue), ct);
                if (index < 0)
                {
                    _ = search.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
                    error = string.Create(CultureInfo.InvariantCulture, $"the Windows Update search did not finish within {limit.TotalSeconds:0} s");
                }
                else if (search.Result.Error is { } e)
                    error = e;
                else
                    (installed, pending) = (search.Result.Installed, search.Result.Pending);
            }
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            error = $"{ex.GetType().Name}: {ex.Message}";
        }
        // the OS's own hotfix list: a cumulative update the search no longer lists as installed is still here
        var qfe = Hotfixes();
        if (qfe != null)
        {
            installed ??= new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            installed.UnionWith(qfe);
        }
        return new UpdateState
        {
            Build = local.Build, RestartPending = local.RestartPending, RestartReasons = local.RestartReasons, PendingRollups = local.PendingRollups, Source = local.Source,
            InstalledKbs = installed, PendingKbs = error == null ? pending : null, ScanError = error,
            ScanSeconds = Math.Round(watch.Elapsed.TotalSeconds, 1),
        };
    }

    private sealed record SearchResult(HashSet<string>? Installed, HashSet<string>? Pending, string? Error);

    /// <summary>One search: the plan's "not installed" criteria OR installed (WUA allows OR at the top level)</summary>
    private static SearchResult Search(string criteria, int serverSelection)
    {
        var sessionType = Type.GetTypeFromProgID("Microsoft.Update.Session");
        if (sessionType == null)
            return new(null, null, "Windows Update Session COM not available");
        dynamic? session = Activator.CreateInstance(sessionType);
        if (session == null)
            return new(null, null, "Windows Update Session could not be created");
        dynamic searcher = session.CreateUpdateSearcher();
        searcher.ServerSelection = serverSelection;
        dynamic result = searcher.Search($"{criteria} OR IsInstalled=1");
        var code = (int)result.ResultCode;
        if (code is not (2 or 3))
            return new(null, null, string.Create(CultureInfo.InvariantCulture, $"the Windows Update search failed (result code {code})"));
        var installed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var pending = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        int count = result.Updates.Count;
        for (var i = 0; i < count; i++)
        {
            dynamic update = result.Updates.Item(i);
            bool isInstalled = update.IsInstalled;
            int kbCount = update.KBArticleIDs.Count;
            for (var k = 0; k < kbCount; k++)
            {
                var kb = UpdateCheckRules.Kb((string)update.KBArticleIDs.Item(k));
                if (kb != null)
                    (isInstalled ? installed : pending).Add(kb);
            }
        }
        return new(installed, pending, null);
    }

    private static HashSet<string>? Hotfixes()
    {
        try
        {
            using var searcher = new ManagementObjectSearcher(@"root\cimv2", "SELECT HotFixID FROM Win32_QuickFixEngineering");
            searcher.Options.Timeout = TimeSpan.FromSeconds(60);
            var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var item in searcher.Get())
                using (item)
                    if (UpdateCheckRules.Kb(item["HotFixID"] as string) is { } kb)
                        set.Add(kb);
            return set;
        }
        catch (Exception ex) when (ex is ManagementException or UnauthorizedAccessException or System.Runtime.InteropServices.COMException)
        {
            return null;
        }
    }
}
