using System.ComponentModel;
using System.Diagnostics;
using System.Net.Http.Json;
using System.Text;

namespace OctofleetAgent.Service;

/// <summary>
/// Carries out a <see cref="ServiceReconcilePlan"/> on this Windows node (the service_reconcile job of
/// <see cref="JobPoller"/>), and installs packages for <see cref="ServiceReconciliationPoller"/>.
/// Every process gets an argument list (never one command line built from text) and a time limit;
/// a process past its limit is ended with its child processes.
/// </summary>
public static class ServiceReconcileRunner
{
    /// <summary>
    /// One reconcile at a time on this node: the job and the assignment poller can reconcile the same
    /// service, and two package installs at once fail (Windows Installer runs one at a time).
    /// </summary>
    public static readonly SemaphoreSlim Gate = new(1, 1);

    private const int MaxOutputChars = 4000;
    private static readonly TimeSpan ServiceStartWait = TimeSpan.FromSeconds(60);

    // winget: "already installed" and "no newer version" (the package is there).
    private static readonly int[] WingetAlreadyInstalled = { unchecked((int)0x8A150061), unchecked((int)0x8A15002B) };

    public static async Task<CommandResult> RunAsync(
        ServiceReconcilePlan plan, string baseUrl, HttpClient http, ILogger logger, CancellationToken ct)
    {
        var output = new StringBuilder();
        var errors = new StringBuilder();
        output.AppendLine($"=== Reconciling Service: {plan.ServiceName} (role: {plan.Role}) ===");
        output.AppendLine($"Time limit: {plan.TimeoutSeconds} s");

        using var limit = CancellationTokenSource.CreateLinkedTokenSource(ct);
        limit.CancelAfter(TimeSpan.FromSeconds(plan.TimeoutSeconds));
        var deadline = DateTime.UtcNow.AddSeconds(plan.TimeoutSeconds);
        TimeSpan Left() { var left = deadline - DateTime.UtcNow; return left > TimeSpan.Zero ? left : TimeSpan.Zero; }

        var succeeded = false;
        var health = "unknown";
        string message;
        var gateTaken = false;
        try
        {
            try { await Gate.WaitAsync(limit.Token); gateTaken = true; }
            catch (OperationCanceledException) when (!ct.IsCancellationRequested)
            {
                errors.AppendLine("Another service reconcile on this node did not finish within this job's time limit: nothing was done");
                return Result(output, errors, 1);
            }

            output.AppendLine();
            output.AppendLine("--- Step 1: Installing packages ---");
            if (plan.Packages.Count == 0) output.AppendLine("No packages required");
            foreach (var id in plan.Packages)
            {
                var install = await InstallPackageAsync(id, Left(), wingetFirst: false, limit.Token);
                output.AppendLine(install.Ok ? $"Installed via {install.Tool}: {id}" : $"FAILED to install {id}");
                if (!install.Ok)
                {
                    errors.AppendLine($"Package install failed: {id}");
                    errors.AppendLine(Tail(install.Output));
                    message = $"Package installation failed: {id}";
                    await ReportAsync(plan, baseUrl, http, logger, false, "unhealthy", message, ct);
                    return Result(output, errors, 1);
                }
            }

            if (plan.Files.Count > 0 || plan.Commands.Count > 0 || plan.SkippedFiles.Count > 0)
            {
                output.AppendLine();
                output.AppendLine("--- Step 2: Applying configuration ---");
                foreach (var skipped in plan.SkippedFiles)
                    output.AppendLine($"Skipped (no Windows path): {skipped}");
                foreach (var file in plan.Files)
                {
                    output.AppendLine($"Writing config: {file.Path}");
                    var dir = Path.GetDirectoryName(file.Path);
                    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                    await File.WriteAllTextAsync(file.Path, file.Content, limit.Token);
                }
                foreach (var command in plan.Commands)
                {
                    output.AppendLine($"Running: {command}");
                    var run = await RunAsync("powershell.exe",
                        new[] { "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command }, Left(), limit.Token);
                    if (run.ExitCode != 0)
                    {
                        errors.AppendLine($"Config command failed (exit {run.ExitCode}): {Tail(run.Output)}");
                        await ReportAsync(plan, baseUrl, http, logger, false, "unhealthy", "Config command failed", ct);
                        return Result(output, errors, 1);
                    }
                }
            }

            if (plan.Health?.Type == "service")
            {
                output.AppendLine();
                output.AppendLine("--- Step 3: Starting service ---");
                output.AppendLine(StartWindowsService(plan.Health.ServiceName!, Min(ServiceStartWait, Left())));
            }

            output.AppendLine();
            output.AppendLine("--- Step 4: Health check ---");
            if (plan.Health == null)
            {
                output.AppendLine("No health check defined");
                message = "Reconciliation completed, no health check defined";
            }
            else
            {
                (health, var detail) = await CheckHealthAsync(plan.Health, Min(TimeSpan.FromSeconds(10), Left()), limit.Token);
                output.AppendLine($"Health: {health}{(detail.Length > 0 ? " (" + detail + ")" : "")}");
                message = health == "healthy" ? "Reconciliation completed" : $"Health check failed: {detail}";
            }
            succeeded = true;
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            errors.AppendLine($"Reconciliation did not finish within the job's time limit of {plan.TimeoutSeconds} s");
            await ReportAsync(plan, baseUrl, http, logger, false, "unhealthy", "Time limit reached", ct);
            return Result(output, errors, 1);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            errors.AppendLine($"Reconciliation error: {ex.Message}");
            await ReportAsync(plan, baseUrl, http, logger, false, "unhealthy", $"Reconciliation error: {ex.Message}", ct);
            return Result(output, errors, 1);
        }
        finally
        {
            if (gateTaken) Gate.Release();
        }

        await ReportAsync(plan, baseUrl, http, logger, succeeded, health, message, ct);
        output.AppendLine();
        output.AppendLine("=== Reconciliation complete ===");
        return Result(output, errors, 0);
    }

    /// <summary>
    /// Installs a package: choco, then winget (<paramref name="wingetFirst"/>: the other way round, as the
    /// assignment poller always did). A tool that is not installed counts as failed and the next is tried.
    /// The id is checked again here; anything but a plain package id is refused without running anything.
    /// </summary>
    public static async Task<(bool Ok, string Tool, string Output)> InstallPackageAsync(
        string id, TimeSpan limit, bool wingetFirst, CancellationToken ct)
    {
        if (!ServiceReconcilePlan.IsPlainPackageId(id))
            return (false, "", $"Refused package name: not a plain package id");

        var started = DateTime.UtcNow;
        var log = new StringBuilder();
        foreach (var tool in wingetFirst ? new[] { "winget", "choco" } : new[] { "choco", "winget" })
        {
            var left = limit - (DateTime.UtcNow - started);
            if (left <= TimeSpan.Zero) break;
            var args = tool == "choco" ? ServiceReconcilePlan.ChocoInstallArguments(id) : ServiceReconcilePlan.WingetInstallArguments(id);
            // the full path: the agent runs as SYSTEM, which does not have winget on its PATH
            var run = await RunAsync(PackageManagerPaths.Resolve(tool), args, left, ct);
            log.AppendLine($"{tool}: exit {run.ExitCode}");
            log.AppendLine(Tail(run.Output));
            if (run.ExitCode == 0
                || (tool == "winget" && (WingetAlreadyInstalled.Contains(run.ExitCode)
                    || run.Output.Contains("already installed", StringComparison.OrdinalIgnoreCase))))
                return (true, tool, log.ToString());
        }
        return (false, "", log.ToString());
    }

    /// <summary>
    /// Runs a program with an argument list and a time limit. Output and errors are read at the same time
    /// (one full pipe cannot block the other). Exit code -1 when the program is missing or the limit is
    /// reached; then the process and its children are ended.
    /// </summary>
    public static async Task<(int ExitCode, string Output)> RunAsync(
        string fileName, IReadOnlyList<string> args, TimeSpan limit, CancellationToken ct)
    {
        if (limit <= TimeSpan.Zero) return (-1, "No time left within the job's time limit");
        var psi = new ProcessStartInfo
        {
            FileName = fileName,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        foreach (var a in args) psi.ArgumentList.Add(a);
        // winget from its WindowsApps folder needs its own and the VCLibs folders on PATH (0xC0000135)
        var searchPath = PackageManagerPaths.WingetSearchPath(fileName, PackageManagerPaths.Architecture,
            Directory.EnumerateDirectories);
        if (searchPath.Count > 0)
        {
            psi.WorkingDirectory = searchPath[0];
            psi.Environment["PATH"] = string.Join(Path.PathSeparator, searchPath)
                + Path.PathSeparator + (Environment.GetEnvironmentVariable("PATH") ?? "");
        }

        Process? process;
        try { process = Process.Start(psi); }
        catch (Win32Exception ex) { return (-1, $"{fileName} could not be started: {ex.Message}"); }
        if (process == null) return (-1, $"{fileName} could not be started");

        using (process)
        using (var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct))
        {
            timeout.CancelAfter(limit);
            var stdout = process.StandardOutput.ReadToEndAsync(timeout.Token);
            var stderr = process.StandardError.ReadToEndAsync(timeout.Token);
            try
            {
                await process.WaitForExitAsync(timeout.Token);
                return (process.ExitCode, await stdout + await stderr);
            }
            catch (OperationCanceledException)
            {
                try { process.Kill(entireProcessTree: true); } catch { /* already gone */ }
                ct.ThrowIfCancellationRequested();
                return (-1, $"{fileName} did not finish within {(int)limit.TotalSeconds} s and was ended");
            }
        }
    }

    private static string StartWindowsService(string name, TimeSpan wait)
    {
        try
        {
            using var sc = new System.ServiceProcess.ServiceController(name);
            if (sc.Status == System.ServiceProcess.ServiceControllerStatus.Running) return $"{name} is running";
            if (sc.Status == System.ServiceProcess.ServiceControllerStatus.Stopped) sc.Start();
            sc.WaitForStatus(System.ServiceProcess.ServiceControllerStatus.Running, wait);
            return $"{name} started";
        }
        catch (Exception ex)
        {
            return $"{name} could not be started: {ex.Message}";
        }
    }

    private static async Task<(string Health, string Detail)> CheckHealthAsync(
        ServiceReconcilePlan.HealthCheck check, TimeSpan limit, CancellationToken ct)
    {
        if (limit <= TimeSpan.Zero) return ("unhealthy", "no time left within the job's time limit");
        try
        {
            switch (check.Type)
            {
                case "http":
                {
                    using var client = AgentHttp.Create(limit);
                    using var response = await client.GetAsync($"http://localhost:{check.Port}{check.Path}", ct);
                    var code = (int)response.StatusCode;
                    return code == check.ExpectedStatus ? ("healthy", $"HTTP {code}") : ("unhealthy", $"HTTP {code}, expected {check.ExpectedStatus}");
                }
                case "tcp":
                {
                    using var client = new System.Net.Sockets.TcpClient();
                    using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
                    timeout.CancelAfter(limit);
                    await client.ConnectAsync("localhost", check.Port, timeout.Token);
                    return ("healthy", $"port {check.Port} answers");
                }
                case "service":
                {
                    using var sc = new System.ServiceProcess.ServiceController(check.ServiceName!);
                    return sc.Status == System.ServiceProcess.ServiceControllerStatus.Running
                        ? ("healthy", $"{check.ServiceName} running")
                        : ("unhealthy", $"{check.ServiceName} {sc.Status}");
                }
            }
        }
        catch (Exception ex) when (!ct.IsCancellationRequested)
        {
            return ("unhealthy", ex.Message);
        }
        return ("unknown", "");
    }

    /// <summary>
    /// Reports the state to POST /api/v1/services/{serviceId}/nodes/{node}/status, like the Linux agent's
    /// report_service_status, with this computer's name as the node. Best effort: one request with the
    /// client's time limit; a failure is logged and does not change the job result.
    /// </summary>
    private static async Task ReportAsync(ServiceReconcilePlan plan, string baseUrl, HttpClient http, ILogger logger,
        bool succeeded, string health, string message, CancellationToken ct)
    {
        var (status, healthStatus, stateVersion, result) = ServiceReconcilePlan.StatusReport(succeeded, health, plan.DesiredStateVersion);
        var url = $"{baseUrl}/api/v1/services/{Uri.EscapeDataString(plan.ServiceId)}/nodes/{Uri.EscapeDataString(Environment.MachineName.ToUpperInvariant())}/status";
        try
        {
            using var response = await http.PostAsJsonAsync(url, new
            {
                status,
                healthStatus,
                stateVersion,
                message,
                action = "reconcile",
                result,
            }, ct);
            if (!response.IsSuccessStatusCode)
                logger.LogWarning("Service status for {Service} not stored: {StatusCode}", plan.ServiceName, (int)response.StatusCode);
        }
        catch (Exception ex) when (!ct.IsCancellationRequested)
        {
            logger.LogWarning("Service status for {Service} not sent: {Message}", plan.ServiceName, ex.Message);
        }
    }

    private static CommandResult Result(StringBuilder output, StringBuilder errors, int exitCode) =>
        new() { ExitCode = exitCode, Stdout = output.ToString(), Stderr = errors.ToString() };

    private static TimeSpan Min(TimeSpan a, TimeSpan b) => a < b ? a : b;

    private static string Tail(string text) =>
        text.Length <= MaxOutputChars ? text.TrimEnd() : "..." + text[^MaxOutputChars..].TrimEnd();
}
