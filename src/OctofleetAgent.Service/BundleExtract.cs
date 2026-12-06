namespace OctofleetAgent.Service;

/// <summary>
/// The Windows agent is a .NET single-file exe published with IncludeAllContentForSelfExtract: on its
/// first start .NET unpacks the assemblies to C:\ProgramData\Octofleet\extract\OctofleetAgent.Service\&lt;id&gt;
/// (DOTNET_BUNDLE_EXTRACT_BASE_DIR) and loads them from there. Before, the runtime opened the 170 MB exe
/// again for every assembly and Microsoft Defender scanned each open in full: 36 scans of ~0.9 s, longer
/// than the 30 s Windows waits for a service to start. Every agent version unpacks to its own folder;
/// the folders of older versions are deleted at start.
/// </summary>
public static class BundleExtract
{
    /// <summary>
    /// Deletes the other version folders next to <paramref name="currentDir"/> (default: the folder this
    /// agent runs from). Does nothing unless that folder is a bundle folder below "extract\&lt;app name&gt;",
    /// so a build that runs from its install folder deletes nothing. A folder in use stays and is tried
    /// again at the next start. Returns a note for the log, or null if there was nothing to do.
    /// </summary>
    public static string? PruneOldVersions(string? currentDir = null, string appName = "OctofleetAgent.Service")
    {
        try
        {
            var current = Path.TrimEndingDirectorySeparator(Path.GetFullPath(currentDir ?? AppContext.BaseDirectory));
            var appDir = Path.GetDirectoryName(current);
            if (appDir == null
                || !string.Equals(Path.GetFileName(appDir), appName, StringComparison.OrdinalIgnoreCase)
                || !string.Equals(Path.GetFileName(Path.GetDirectoryName(appDir)), "extract", StringComparison.OrdinalIgnoreCase))
                return null;

            int deleted = 0, kept = 0;
            foreach (var dir in Directory.EnumerateDirectories(appDir))
            {
                if (string.Equals(Path.TrimEndingDirectorySeparator(dir), current, StringComparison.OrdinalIgnoreCase)) continue;
                try { Directory.Delete(dir, recursive: true); deleted++; }
                catch (Exception) { kept++; }
            }
            if (deleted == 0 && kept == 0) return null;
            return kept == 0
                ? $"Deleted {deleted} unpacked folder(s) of older agent versions in {appDir}"
                : $"Deleted {deleted} unpacked folder(s) of older agent versions in {appDir}; {kept} in use, tried again at the next start";
        }
        catch (Exception ex)
        {
            return $"Could not clean up unpacked folders of older agent versions: {ex.Message}";
        }
    }
}
