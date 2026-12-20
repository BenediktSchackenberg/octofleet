using System.Diagnostics;
using System.Text;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>The one thing a cluster step does that changes the cluster: run its PowerShell command. Kept apart from the
/// pretend run (Cluster/Run): the pretend code does not compile against this (OctofleetAgent.ClusterRun.Tests).</summary>
public interface IClusterActions
{
    ActionResult Run(string command, TimeSpan timeout, CancellationToken ct);
}

/// <param name="TimedOut">the command did not end within its time limit and was stopped (ExitCode -1)</param>
public sealed record ActionResult(int ExitCode, string Output, string? Error, long DurationMs, bool TimedOut = false);

/// <summary>Runs a step's command in Windows PowerShell (the FailoverClusters and Storage modules), with a time limit;
/// the output is kept short. The command comes from ClusterStepRules only (built from names the agent read itself, each
/// quoted) - the server sends the step, never a command.</summary>
public sealed class ClusterActions : IClusterActions
{
    public const int MaxOutput = 4000;
    /// <summary>The exit code when PowerShell is not in FullLanguage mode (PSLanguageMode, Codes/PsLanguageMode.cs -
    /// Constrained Language Mode through AppLocker or WDAC): the command is not run. Decided by this code, never by an
    /// error text.</summary>
    public const int LanguageModeExit = 97;

    /// <summary>powershell.exe's arguments for a step's command: no profile, no prompts, every error terminating (exit 1),
    /// and first the language-mode guard</summary>
    public static IReadOnlyList<string> Arguments(string command) => new[]
    {
        "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
        "$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; " +
        $"if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {{ exit {LanguageModeExit} }}; " + command,
    };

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
        foreach (var arg in Arguments(command))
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
                ct.ThrowIfCancellationRequested();   // the job was cancelled (agent stopping), not the time limit
                var partial = stderr.ToString().Trim();
                return new ActionResult(-1, Cut(stdout.ToString()), partial.Length == 0 ? null : Cut(partial), watch.ElapsedMilliseconds, TimedOut: true);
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
