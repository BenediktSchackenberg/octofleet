using System.Diagnostics;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// The cluster read's only calls beyond WMI SELECTs and registry reads - each one read-only and pinned by the pretend run's
/// source scan (OctofleetAgent.ClusterRun.Tests: this file and nothing else may start a process; the script is a
/// constant that is scanned too). Q5 (round 10): the language mode the run's own PowerShell gets and AppLocker's
/// effective policy, read in a PowerShell started exactly like the run's commands (NodeLocal.PolicyReadScript).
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
}
