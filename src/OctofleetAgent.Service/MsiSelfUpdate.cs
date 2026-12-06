using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using OctofleetAgent.Service.Inventory;

namespace OctofleetAgent.Service;

/// <summary>The last MSI self-update this agent started, kept in update\last-update.json.</summary>
public sealed class MsiUpdateState
{
    public string Version { get; set; } = "";
    public DateTime StartedAt { get; set; }
    /// <summary>started, succeeded or failed</summary>
    public string Result { get; set; } = "started";
    public DateTime? FinishedAt { get; set; }
    public string? Message { get; set; }
    public string? LogPath { get; set; }
}

/// <summary>
/// Rules of the agent's self-update with the MSI (agents the MSI installed): whether it may update
/// itself, how a started upgrade ended, and when a failed version is tried again. No I/O except the
/// state file and the msiexec log, both by path, so the rules run in the tests.
/// </summary>
public static class MsiSelfUpdate
{
    /// <summary>A started upgrade that has not brought the new version after this long has failed.</summary>
    public static readonly TimeSpan StartedTimeout = TimeSpan.FromMinutes(30);
    /// <summary>A version whose upgrade failed is tried again after this long (another installation running: at the next check).</summary>
    public static readonly TimeSpan RetryAfterFailure = TimeSpan.FromHours(24);
    public const int MaxMessage = 256;

    /// <summary>
    /// Whether the agent may install a newer MSI itself, and why not. A deployment that installs the
    /// agent again (Group Policy Software Installation, Intune, a scheduled task that runs again, or a
    /// startup script that may) owns the version: the agent leaves the upgrade to it, or the tool
    /// would see its package missing and install the old one again. A Group Policy Preferences item
    /// applied once, or a copied file, does not.
    /// </summary>
    public static (bool Allowed, string? Reason) Decide(AgentInstallationInfo info)
    {
        if (info.Method != "msi")
            return (false, "not installed by the MSI");
        var owner = info.DeployedBy.FirstOrDefault(d => d.ComesBack != false);
        if (owner != null)
            return (false, $"deployed by {owner.Kind}{(owner.Name != null ? " \"" + owner.Name + "\"" : "")}: that deployment installs new versions");
        return (true, null);
    }

    /// <summary>
    /// The state of the last upgrade, seen from this agent running <paramref name="currentVersion"/>
    /// with Windows Installer's registered product at <paramref name="installedMsiVersion"/>
    /// (null: none). A started upgrade succeeded only when both have reached its version: a new
    /// service can run before Windows Installer has finished, and a rollback that could not stop
    /// it left the new version running without a registered product (VM, 2026-12-06). One that
    /// has not arrived after <see cref="StartedTimeout"/> failed, with the reason from its msiexec
    /// log. A recorded success that does not hold (an older version runs, or nothing is
    /// registered) is corrected to failed. Returns the state unchanged otherwise.
    /// </summary>
    public static MsiUpdateState? Evaluate(MsiUpdateState? state, string currentVersion, string? installedMsiVersion,
        DateTime now, Func<string, string?> readLog)
    {
        if (state == null)
            return state;
        var running = Reached(currentVersion, state.Version);
        var registered = installedMsiVersion != null && Reached(installedMsiVersion, state.Version);
        if (state.Result == "succeeded" && !(running && registered))
        {
            state.Result = "failed";
            state.FinishedAt = now;
            state.Message = Clip(NotInstalled(state.Version, running, installedMsiVersion));
            return state;
        }
        if (state.Result != "started")
            return state;
        if (running && registered)
        {
            state.Result = "succeeded";
            state.FinishedAt = now;
            state.Message = null;
            return state;
        }
        if (now - state.StartedAt < StartedTimeout)
            return state;
        string? log = null;
        if (state.LogPath != null)
        {
            try { log = readLog(state.LogPath); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        }
        state.Result = "failed";
        state.FinishedAt = now;
        state.Message = Clip(ErrorFromLog(log)
            ?? (running ? NotInstalled(state.Version, running, installedMsiVersion)
                        : $"version {state.Version} did not start within {StartedTimeout.TotalMinutes:0} min (no reason in the msiexec log)"));
        return state;
    }

    /// <summary>true if <paramref name="version"/> is <paramref name="target"/> or newer (x.y.z; a 4th part is ignored)</summary>
    private static bool Reached(string version, string target) =>
        System.Version.TryParse(version, out var v) && System.Version.TryParse(target, out var t)
        && new System.Version(v.Major, v.Minor, Math.Max(v.Build, 0)) >= new System.Version(t.Major, t.Minor, Math.Max(t.Build, 0));

    private static string NotInstalled(string version, bool running, string? installedMsiVersion) =>
        running
            ? $"version {version} runs, but Windows Installer has {(installedMsiVersion != null ? "version " + installedMsiVersion : "no agent MSI")} registered (rolled back?)"
            : $"version {version} was recorded as installed, but an older version runs";

    /// <summary>Whether <paramref name="version"/> may be installed now, given the last attempt.</summary>
    public static bool MayTry(MsiUpdateState? state, string version, DateTime now)
    {
        if (state == null || !string.Equals(state.Version, version, StringComparison.OrdinalIgnoreCase))
            return true;
        return state.Result switch
        {
            "started" => now - state.StartedAt >= StartedTimeout,
            // 1618: another installation was running (Windows Update, a software deployment) - not this package's fault
            "failed" => (state.Message?.Contains("1618", StringComparison.Ordinal) ?? false)
                        || now - (state.FinishedAt ?? state.StartedAt) >= RetryAfterFailure,
            _ => true,
        };
    }

    private static readonly Regex ProductError = new(@"Product: .*? -- (Error \d{4}\..*)$", RegexOptions.Multiline);
    private static readonly Regex PlainError = new(@"^(?:MSI \([cs]\) \([0-9A-F:]+\) \[[0-9:]+\]: )?(Error \d{4}\..*)$", RegexOptions.Multiline);
    private static readonly Regex Returning = new(@"MainEngineThread is returning (\d+)");

    /// <summary>
    /// The reason in an msiexec /l*v log: the first "Error NNNN." line Windows Installer wrote to the
    /// event log ("Product: ... -- Error 1920. ..."), else the first error line, else the exit code
    /// (1618: another installation was running). Null when the log has none of them.
    /// </summary>
    public static string? ErrorFromLog(string? log)
    {
        if (string.IsNullOrEmpty(log))
            return null;
        var product = ProductError.Match(log);
        if (product.Success)
            return product.Groups[1].Value.Trim();
        var plain = PlainError.Match(log);
        if (plain.Success)
            return plain.Groups[1].Value.Trim();
        var codes = Returning.Matches(log).Select(m => m.Groups[1].Value).Where(c => c != "0" && c != "3010").ToList();
        if (codes.Count > 0)
            return codes.Contains("1618")
                ? "msiexec ended with 1618: another installation was running"
                : $"msiexec ended with {codes.Last()}";
        return null;
    }

    public static MsiUpdateState? ReadState(string path)
    {
        try
        {
            if (!File.Exists(path))
                return null;
            return JsonSerializer.Deserialize<MsiUpdateState>(File.ReadAllText(path));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            return null;
        }
    }

    public static void WriteState(string path, MsiUpdateState state)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var temp = path + ".tmp";
        File.WriteAllText(temp, JsonSerializer.Serialize(state));
        File.Move(temp, path, overwrite: true);
    }

    /// <summary>What the node page shows: how this agent updates and how its last MSI upgrade ended.</summary>
    public static AgentSelfUpdate? Report(AgentInstallationInfo info, MsiUpdateState? state)
    {
        if (info.Method == "script")
            return new AgentSelfUpdate { Mode = "zip" };
        if (info.Method != "msi")
            return null;
        var (allowed, reason) = Decide(info);
        var report = new AgentSelfUpdate { Mode = allowed ? "msi" : "off", OffReason = Clip(reason) };
        if (state != null && !string.IsNullOrEmpty(state.Version))
        {
            report.Version = Clip(state.Version);
            report.Result = state.Result;
            report.At = state.FinishedAt ?? state.StartedAt;
            report.Message = Clip(state.Message);
        }
        return report;
    }

    /// <summary>true if <paramref name="candidate"/> is a higher x.y.z version than <paramref name="current"/>.</summary>
    public static bool IsNewer(string candidate, string current) =>
        System.Version.TryParse(candidate, out var a) && System.Version.TryParse(current, out var b) && a > b;

    private static string? Clip(string? s) => s == null ? null : s.Length <= MaxMessage ? s : s.Substring(0, MaxMessage);
}
