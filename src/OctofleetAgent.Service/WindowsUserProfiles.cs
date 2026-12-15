using Microsoft.Win32;

namespace OctofleetAgent.Service;

/// <summary>
/// Names of local profile folders for helpdesk search. Windows can relocate ProfilesDirectory;
/// read the configured path instead of assuming C:\Users. No files inside a profile are read.
/// </summary>
public static class WindowsUserProfiles
{
    private static readonly TimeSpan MaxAge = TimeSpan.FromMinutes(10);
    private static readonly object Gate = new();
    private static DateTime _readAt = DateTime.MinValue;
    private static List<string>? _cached;
    private static readonly HashSet<string> Excluded = new(StringComparer.OrdinalIgnoreCase)
    {
        "All Users", "Default", "Default User", "Public", "desktop.ini"
    };

    public static List<string>? Get()
    {
        if (!OperatingSystem.IsWindows()) return null;
        lock (Gate)
        {
            if (DateTime.UtcNow - _readAt < MaxAge) return _cached;
            try { _cached = ReadNow(); }
            catch { _cached = null; }
            _readAt = DateTime.UtcNow;
            return _cached;
        }
    }

    private static List<string> ReadNow()
    {
        var configured = Registry.GetValue(
            @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList",
            "ProfilesDirectory", null) as string;
        var root = !string.IsNullOrWhiteSpace(configured)
            ? Environment.ExpandEnvironmentVariables(configured)
            : Path.Combine(Path.GetPathRoot(Environment.SystemDirectory) ?? @"C:\", "Users");
        return Directory.EnumerateDirectories(root)
            .Select(path => new DirectoryInfo(path))
            .Where(dir => !Excluded.Contains(dir.Name) && dir.Name.Length <= 256 &&
                          !dir.Attributes.HasFlag(FileAttributes.ReparsePoint))
            .Select(dir => dir.Name)
            .OrderBy(name => name, StringComparer.OrdinalIgnoreCase)
            .Take(1000)
            .ToList();
    }
}
