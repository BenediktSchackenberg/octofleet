using System.Runtime.InteropServices;

namespace OctofleetAgent.Service;

/// <summary>
/// Where winget and Chocolatey are for the agent, which runs as SYSTEM. winget (App Installer) is installed
/// per user, so "winget.exe" is not on SYSTEM's PATH; its package folder under %ProgramFiles%\WindowsApps is
/// (Microsoft documents running winget.exe from there in the SYSTEM context). Chocolatey's bin folder is on
/// the machine PATH, but a service started before Chocolatey was installed does not have it yet. The lookups
/// are passed in, so this is tested anywhere; a name that is not found stays the plain file name (PATH).
/// </summary>
public static class PackageManagerPaths
{
    private const string WingetPrefix = "Microsoft.DesktopAppInstaller_";
    private const string WingetSuffix = "__8wekyb3d8bbwe";

    /// <summary>winget.exe in the newest App Installer package for <paramref name="architecture"/> (x64,
    /// arm64) under <paramref name="programFiles"/>\WindowsApps; "winget.exe" when there is none.</summary>
    public static string Winget(string programFiles, string architecture,
        Func<string, IEnumerable<string>> listDirectories, Func<string, bool> fileExists)
    {
        List<string> dirs;
        try { dirs = listDirectories(Path.Combine(programFiles, "WindowsApps")).ToList(); }
        catch { return "winget.exe"; }  // not readable: PATH as before
        string? best = null;
        Version? bestVersion = null;
        foreach (var dir in dirs)
        {
            // Microsoft.DesktopAppInstaller_<version>_<architecture>__8wekyb3d8bbwe
            var name = LastSegment(dir);
            if (!name.StartsWith(WingetPrefix, StringComparison.OrdinalIgnoreCase)
                || !name.EndsWith(WingetSuffix, StringComparison.OrdinalIgnoreCase)
                || name.Length <= WingetPrefix.Length + WingetSuffix.Length) continue;
            var parts = name[WingetPrefix.Length..^WingetSuffix.Length].Split('_');
            if (parts.Length != 2 || !parts[1].Equals(architecture, StringComparison.OrdinalIgnoreCase)
                || !Version.TryParse(parts[0], out var version)) continue;
            var exe = Path.Combine(dir, "winget.exe");
            bool exists;
            try { exists = fileExists(exe); } catch { exists = false; }
            if (!exists) continue;
            // numerically: 1.29 is newer than 1.9 (a text sort says otherwise)
            if (bestVersion == null || version > bestVersion) (best, bestVersion) = (exe, version);
        }
        return best ?? "winget.exe";
    }

    private static readonly string[] WingetFrameworks =
        { "Microsoft.VCLibs.140.00.UWPDesktop_", "Microsoft.VCLibs.140.00_" };

    /// <summary>
    /// Folders to put first on PATH when <paramref name="exe"/> is winget.exe from a WindowsApps package:
    /// its own folder and the newest VCLibs framework packages for <paramref name="architecture"/>. Started
    /// from there outside a user's package context, winget does not find these DLLs and exits with
    /// 0xC0000135 (STATUS_DLL_NOT_FOUND, seen on a Windows 11 VM with winget 1.29). Empty for any other program.
    /// </summary>
    public static IReadOnlyList<string> WingetSearchPath(string exe, string architecture,
        Func<string, IEnumerable<string>> listDirectories)
    {
        var dir = Path.GetDirectoryName(exe);
        if (string.IsNullOrEmpty(dir) || !LastSegment(dir).StartsWith(WingetPrefix, StringComparison.OrdinalIgnoreCase))
            return Array.Empty<string>();
        var windowsApps = Path.GetDirectoryName(dir.TrimEnd('\\', '/'));
        var result = new List<string> { dir };
        if (string.IsNullOrEmpty(windowsApps)) return result;
        List<string> dirs;
        try { dirs = listDirectories(windowsApps).ToList(); }
        catch { return result; }
        foreach (var prefix in WingetFrameworks)
        {
            string? best = null;
            Version? bestVersion = null;
            foreach (var candidate in dirs)
            {
                // <prefix><version>_<architecture>__8wekyb3d8bbwe
                var name = LastSegment(candidate);
                if (!name.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)
                    || !name.EndsWith(WingetSuffix, StringComparison.OrdinalIgnoreCase)
                    || name.Length <= prefix.Length + WingetSuffix.Length) continue;
                var parts = name[prefix.Length..^WingetSuffix.Length].Split('_');
                if (parts.Length != 2 || !parts[1].Equals(architecture, StringComparison.OrdinalIgnoreCase)
                    || !Version.TryParse(parts[0], out var version)) continue;
                if (bestVersion == null || version > bestVersion) (best, bestVersion) = (candidate, version);
            }
            if (best != null) result.Add(best);
        }
        return result;
    }

    /// <summary>
    /// Starts <paramref name="psi"/> so that winget.exe from a WindowsApps folder (<paramref name="wingetExe"/>)
    /// finds its DLLs: its folder and the VCLibs folders first on PATH, its folder as working directory.
    /// Nothing changes when <paramref name="wingetExe"/> is not such a path.
    /// </summary>
    public static void ApplyWingetSearchPath(System.Diagnostics.ProcessStartInfo psi, string wingetExe,
        string architecture, Func<string, IEnumerable<string>> listDirectories)
    {
        var searchPath = WingetSearchPath(wingetExe, architecture, listDirectories);
        if (searchPath.Count == 0) return;
        psi.WorkingDirectory = searchPath[0];
        psi.Environment["PATH"] = string.Join(Path.PathSeparator, searchPath)
            + Path.PathSeparator + (Environment.GetEnvironmentVariable("PATH") ?? "");
    }

    /// <summary>The machine's architecture as package folders name it</summary>
    public static string Architecture =>
        RuntimeInformation.OSArchitecture == System.Runtime.InteropServices.Architecture.Arm64 ? "arm64" : "x64";

    /// <summary>choco.exe under %ChocolateyInstall%\bin or %ProgramData%\chocolatey\bin; "choco.exe"
    /// when neither has it.</summary>
    public static string Choco(string? chocolateyInstall, string programData, Func<string, bool> fileExists)
    {
        foreach (var root in new[] { chocolateyInstall, Path.Combine(programData, "chocolatey") })
        {
            if (string.IsNullOrWhiteSpace(root)) continue;
            var exe = Path.Combine(root, "bin", "choco.exe");
            bool exists;
            try { exists = fileExists(exe); } catch { exists = false; }
            if (exists) return exe;
        }
        return "choco.exe";
    }

    /// <summary>The program to start for "winget" or "choco" on this machine</summary>
    public static string Resolve(string tool) => tool switch
    {
        "winget" => Winget(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            Architecture, Directory.EnumerateDirectories, File.Exists),
        "choco" => Choco(Environment.GetEnvironmentVariable("ChocolateyInstall"),
            Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), File.Exists),
        _ => tool + ".exe",
    };

    private static string LastSegment(string path)
    {
        var trimmed = path.TrimEnd('\\', '/');
        var cut = trimmed.LastIndexOfAny(new[] { '\\', '/' });
        return cut < 0 ? trimmed : trimmed[(cut + 1)..];
    }

    /// <summary>
    /// After an Auto-Fix "winget upgrade --id X --exact ..." that had nothing to install (exit code 1): the command
    /// that shows the version winget's catalog offers, "winget show --id X --exact --accept-source-agreements", so the
    /// server can say "winget offers nothing newer than &lt;catalog version&gt;". Null for any other command (by name,
    /// Chocolatey, a package's own command) - only an exact id names one catalog entry.
    /// </summary>
    public static string? WingetShowCommand(string fixCommand)
    {
        var parts = fixCommand.Split(' ', StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length < 4 || !parts[0].Equals("winget", StringComparison.OrdinalIgnoreCase)
            || !parts[1].Equals("upgrade", StringComparison.OrdinalIgnoreCase)
            || !parts.Contains("--exact", StringComparer.OrdinalIgnoreCase))
            return null;
        var at = Array.FindIndex(parts, p => p.Equals("--id", StringComparison.OrdinalIgnoreCase));
        if (at < 0 || at + 1 >= parts.Length)
            return null;
        var id = parts[at + 1];
        // a winget id: letters, digits, dots, hyphens, underscores, plus - nothing PowerShell would read as code
        if (id.Length > 128 || !id.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '-' or '_' or '+'))
            return null;
        return $"winget show --id {id} --exact --accept-source-agreements";
    }
}
