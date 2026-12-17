using System.Diagnostics;
using System.Text;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>The one thing a cluster step does that changes the cluster: run its PowerShell command. Kept apart from the
/// pretend run (Cluster/Run): the pretend code does not compile against this (OctofleetAgent.ClusterRun.Tests).</summary>
public interface IClusterActions
{
    ActionResult Run(string command, TimeSpan timeout, CancellationToken ct);
}

public sealed record ActionResult(int ExitCode, string Output, string? Error, long DurationMs);

/// <summary>Runs a step's command in Windows PowerShell (the FailoverClusters and Storage modules), with a time limit;
/// the output is kept short. The command comes from ClusterStepRules only (built from names the agent read itself, each
/// quoted) - the server sends the step, never a command.</summary>
public sealed class ClusterActions : IClusterActions
{
    public const int MaxOutput = 4000;

    public ActionResult Run(string command, TimeSpan timeout, CancellationToken ct)
    {
        var watch = Stopwatch.StartNew();
        var psi = new ProcessStartInfo
        {
            FileName = "powershell.exe",
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        foreach (var arg in new[] { "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                     "$ErrorActionPreference = 'Stop'; " + command })
            psi.ArgumentList.Add(arg);
        try
        {
            using var process = Process.Start(psi);
            if (process == null)
                return new ActionResult(-1, "", "PowerShell did not start", watch.ElapsedMilliseconds);
            var stdout = new StringBuilder();
            var stderr = new StringBuilder();
            process.OutputDataReceived += (_, e) => { if (e.Data != null && stdout.Length < MaxOutput) stdout.AppendLine(e.Data); };
            process.ErrorDataReceived += (_, e) => { if (e.Data != null && stderr.Length < MaxOutput) stderr.AppendLine(e.Data); };
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(ct);
            limit.CancelAfter(timeout);
            try
            {
                process.WaitForExitAsync(limit.Token).GetAwaiter().GetResult();
            }
            catch (OperationCanceledException)
            {
                try { process.Kill(entireProcessTree: true); } catch (InvalidOperationException) { }
                return new ActionResult(-1, Cut(stdout.ToString()), $"the command did not finish within {timeout.TotalSeconds:0} s (stopped)", watch.ElapsedMilliseconds);
            }
            var error = stderr.ToString().Trim();
            return new ActionResult(process.ExitCode, Cut(stdout.ToString()), error.Length == 0 ? null : Cut(error), watch.ElapsedMilliseconds);
        }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            return new ActionResult(-1, "", $"{ex.GetType().Name}: {ex.Message}", watch.ElapsedMilliseconds);
        }
    }

    private static string Cut(string text) => text.Length <= MaxOutput ? text.Trim() : text[..MaxOutput] + " ...";
}
