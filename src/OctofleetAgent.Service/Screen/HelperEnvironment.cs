using System;
using System.Collections.Generic;
using System.Linq;

namespace OctofleetAgent.Service.Screen;

/// <summary>
/// How the screen helper is started in the signed-in user's session: its environment and which running
/// helper may be used. Plain logic without Windows calls, so it is tested on any platform.
/// </summary>
public static class HelperEnvironment
{
    public const string BundleExtractVariable = "DOTNET_BUNDLE_EXTRACT_BASE_DIR";

    /// <summary>
    /// The user's environment (CreateEnvironmentBlock: the machine's variables and the user's own) with
    /// DOTNET_BUNDLE_EXTRACT_BASE_DIR pointing to the user's own %LOCALAPPDATA%\Octofleet\extract. The agent's
    /// installers set that variable machine-wide to %ProgramData%\Octofleet\extract, a folder only SYSTEM and
    /// administrators may write; started as the signed-in user the helper failed at once there ("Failed to
    /// create directory [C:\ProgramData\Octofleet\extract\] for extracting bundled files"). The helper is a
    /// single-file .NET app that unpacks all its assemblies once (IncludeAllContentForSelfExtract, see
    /// BundleExtract) - into a folder of the user that Windows does not clean up like %TEMP%. Without
    /// LOCALAPPDATA the variable is left out and .NET uses the user's %TEMP%\.net.
    /// </summary>
    public static List<string> ForUserSession(IEnumerable<string> variables)
    {
        var result = variables.Where(v => !string.IsNullOrEmpty(v)
                                          && !v.StartsWith(BundleExtractVariable + "=", StringComparison.OrdinalIgnoreCase))
                              .ToList();
        var localAppData = result.FirstOrDefault(v => v.StartsWith("LOCALAPPDATA=", StringComparison.OrdinalIgnoreCase));
        var folder = localAppData?.Substring("LOCALAPPDATA=".Length).TrimEnd('\\');
        if (!string.IsNullOrEmpty(folder))
            result.Add($"{BundleExtractVariable}={folder}\\Octofleet\\extract");
        return result;
    }

    /// <summary>The variables of a Windows environment block ("A=1\0B=2\0\0").</summary>
    public static List<string> Parse(string block)
    {
        var result = new List<string>();
        foreach (var entry in block.Split('\0'))
        {
            if (entry.Length == 0)
                break;   // the empty entry ends the block
            result.Add(entry);
        }
        return result;
    }

    /// <summary>A Windows environment block of the variables: each ends with \0, the block with another \0.</summary>
    public static string ToBlock(IEnumerable<string> variables)
    {
        var entries = string.Concat(variables.Where(v => !string.IsNullOrEmpty(v))
            .OrderBy(v => v, StringComparer.OrdinalIgnoreCase).Select(v => v + "\0"));
        return entries.Length == 0 ? "\0\0" : entries + "\0";
    }

    /// <summary>
    /// Which running helpers to use or stop for a viewer of <paramref name="activeSession"/>. Only a helper in
    /// that session sees its desktop. A helper anywhere else (session 0 from an older agent's scheduled task,
    /// a user who has switched away) captures nothing the viewer wants, and it holds the single pipe
    /// instance and the helper's global mutex, so a new helper for the active session would exit at once.
    /// </summary>
    public static (int? Reuse, IReadOnlyList<int> Stop) ChooseHelper(int activeSession, IEnumerable<(int Pid, int? Session)> running)
    {
        int? reuse = null;
        var stop = new List<int>();
        foreach (var (pid, session) in running)
        {
            if (reuse == null && session == activeSession)
                reuse = pid;
            else
                stop.Add(pid);   // another session, a second helper in the same session, or its session unknown
        }
        return (reuse, stop);
    }

    /// <summary>
    /// The sessions a user is signed on to and sees (active, with a user name), the console first: each gets the
    /// restart card (one notify helper per session). Disconnected sessions do not - their user gets it on reconnecting.
    /// </summary>
    public static List<int> SignedOnSessions(uint consoleSession, IEnumerable<(int Session, bool Active, bool HasUser)> sessions)
    {
        var list = sessions.ToList();
        var signedOn = list.Where(s => s.Active && s.HasUser && s.Session != 0).Select(s => s.Session).ToList();
        var console = signedOn.Contains((int)consoleSession) ? consoleSession : 0xFFFFFFFF;
        return CandidateSessions(console, signedOn.Select(s => (s, true)));
    }

    /// <summary>
    /// The sessions to try for the helper, best first: the console session, then the active remote sessions.
    /// Session 0 (services) is never one: no one sees a desktop there. 0xFFFFFFFF means "no console session".
    /// </summary>
    public static List<int> CandidateSessions(uint consoleSession, IEnumerable<(int Session, bool Active)> sessions)
    {
        var result = new List<int>();
        if (consoleSession != 0xFFFFFFFF && consoleSession != 0)
            result.Add((int)consoleSession);
        foreach (var (session, active) in sessions)
            if (active && session != 0 && !result.Contains(session))
                result.Add(session);
        return result;
    }
}
