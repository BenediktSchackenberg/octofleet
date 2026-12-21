using System.Diagnostics;
using System.Management;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// The cluster read's only calls beyond WMI SELECTs and registry reads - each one read-only and pinned by the pretend run's
/// source scan (OctofleetAgent.ClusterRun.Tests: this file and nothing else may start a process; the script is a
/// constant that is scanned too). Q5 (round 10): the language mode the run's own PowerShell gets and AppLocker's
/// effective policy, read in a PowerShell started exactly like the run's commands (NodeLocal.PolicyReadScript). Q1: the
/// Health Service's current faults - MSFT_StorageSubSystem.Diagnose, which the Health Service faults page documents as
/// the way "to get any current faults" (faults are "removed automatically only after the Health Service can no longer
/// observe the problem": reading them changes nothing).
/// </summary>
public static class ReadOnlyCalls
{
    /// <summary>Q5: powershell.exe with NodeLocal.PolicyReadScript (reads only); null: it did not start. Throws
    /// TimeoutException after the limit (the process is killed).</summary>
    public static ProcessRunner.Result? PowerShellPolicy(TimeSpan timeout)
    {
        var psi = new ProcessStartInfo { FileName = "powershell.exe" };
        foreach (var arg in new[] { "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", NodeLocal.PolicyReadScript })
            psi.ArgumentList.Add(arg);
        return ProcessRunner.Run(psi, timeout);
    }

    /// <summary>The properties of a fault the run reads (Codes/MsftStorageDiagnoseResult.cs)</summary>
    public static readonly string[] FaultProperties = { "FaultId", "FaultType", "PerceivedSeverity", "Reason", "FaultingObjectDescription",
        "FaultingObjectLocation", "RecommendedActions" };

    /// <summary>Q1: as the Health Service faults page's sample does it - the MSFT_StorageSubSystem whose FriendlyName
    /// contains "Cluster", its Diagnose method without parameters, the out parameter DiagnoseResults. No such subsystem,
    /// an error or no answer within the limit: failed (unknown is never healthy).</summary>
    public static WmiRows HealthFaults(TimeSpan timeout)
    {
        var watch = Stopwatch.StartNew();
        var task = Task.Run(() =>
        {
            var scope = new ManagementScope(@"\\.\root\Microsoft\Windows\Storage", new ConnectionOptions { Timeout = timeout });
            using var searcher = new ManagementObjectSearcher(scope, new ObjectQuery("SELECT * FROM MSFT_StorageSubSystem"),
                new System.Management.EnumerationOptions { Timeout = timeout, ReturnImmediately = false });
            var subsystems = searcher.Get().Cast<ManagementObject>().ToList();
            var cluster = subsystems.FirstOrDefault(o => Convert.ToString(o["FriendlyName"], System.Globalization.CultureInfo.InvariantCulture)
                ?.Contains("Cluster", StringComparison.Ordinal) == true);
            if (cluster == null)
                return WmiRows.Failed($"no clustered storage subsystem (MSFT_StorageSubSystem FriendlyName containing \"Cluster\") among {subsystems.Count}", watch.ElapsedMilliseconds);
            using var result = cluster.InvokeMethod("Diagnose", null, null);
            var rows = new List<IReadOnlyDictionary<string, object?>>();
            if (result?["DiagnoseResults"] is ManagementBaseObject[] faults)
                foreach (var fault in faults)
                {
                    var row = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
                    foreach (var name in FaultProperties)
                        row[name] = fault.Properties.Cast<PropertyData>().Any(p => p.Name == name) ? fault[name] : null;
                    rows.Add(row);
                }
            return new WmiRows(rows, null, watch.ElapsedMilliseconds);
        });
        try
        {
            return task.Wait(timeout) ? task.Result : WmiRows.Failed($"Diagnose did not answer within {timeout.TotalSeconds:0} s", watch.ElapsedMilliseconds);
        }
        catch (AggregateException ex)
        {
            var inner = ex.InnerException ?? ex;
            return WmiRows.Failed($"{inner.GetType().Name}: {inner.Message}", watch.ElapsedMilliseconds);
        }
    }
}
