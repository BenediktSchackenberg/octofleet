namespace OctofleetAgent.Service.Inventory;

/// <summary>A component's patch level: the highest file version of its files ("4.8.9366.0").</summary>
public class ComponentVersion
{
    public string Component { get; set; } = "";
    public string Version { get; set; } = "";
}

/// <summary>
/// Patch levels the program list does not show, sent with the software inventory, for the vulnerability check
/// against Microsoft's data (which names the fixed build of each update as a file version):
/// - netfx4: the .NET Framework 4.x (in-box, no program list entry): the highest 4.x file version in
///   Framework64\v4.0.30319 and its WPF folder - every monthly update, security or preview, raises it.
/// - netfx2: the .NET Framework 3.5 (CLR 2.0, a Windows feature): the highest 2.0.50727.x file version in
///   Framework64\v2.0.50727, only while 3.5 is installed (mscorwks.dll present).
/// - sharepoint: SharePoint Server 2016 / 2019 / Subscription Edition: the highest 16.0.x file version of
///   ISAPI\Microsoft.SharePoint*.dll - the program list entry keeps the version it was installed with.
/// Missing folders or unreadable files are left out; nothing is reported for a component without files.
/// </summary>
public static class ComponentVersions
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(ComponentVersions));

    public static List<ComponentVersion> Collect()
    {
        var result = new List<ComponentVersion>();
        try
        {
            var windows = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
            var framework = Path.Combine(windows, "Microsoft.NET", Environment.Is64BitOperatingSystem ? "Framework64" : "Framework");
            var v4 = Path.Combine(framework, "v4.0.30319");
            Add(result, "netfx4", HighestVersion(FileVersions(v4, "*.dll").Concat(FileVersions(Path.Combine(v4, "WPF"), "*.dll")), 4));
            var v2 = Path.Combine(framework, "v2.0.50727");
            if (File.Exists(Path.Combine(v2, "mscorwks.dll")))
                Add(result, "netfx2", HighestVersion(FileVersions(v2, "*.dll"), 2, 0, 50727));
            var isapi = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonProgramFiles),
                "microsoft shared", "Web Server Extensions", "16", "ISAPI");
            Add(result, "sharepoint", HighestVersion(FileVersions(isapi, "Microsoft.SharePoint*.dll"), 16, 0));
        }
        catch (Exception ex)
        {
            Log.Warning("Component versions not collected: {Error}", ex.Message);
        }
        return result;
    }

    private static void Add(List<ComponentVersion> result, string component, string? version)
    {
        if (version != null)
            result.Add(new ComponentVersion { Component = component, Version = version });
    }

    private static IEnumerable<string?> FileVersions(string folder, string pattern)
    {
        if (!Directory.Exists(folder))
            yield break;
        foreach (var file in Directory.EnumerateFiles(folder, pattern, SearchOption.TopDirectoryOnly))
        {
            string? version = null;
            try { version = System.Diagnostics.FileVersionInfo.GetVersionInfo(file).FileVersion; }
            catch (Exception ex) { Log.Debug("No file version of {File}: {Error}", file, ex.Message); }
            yield return version;
        }
    }

    /// <summary>
    /// The highest of the file versions ("4.8.9366.0 built by: NET481REL1LAST_C") whose leading parts are the
    /// given ones (major, then minor and build where given), as four numbers; null when none is.
    /// </summary>
    public static string? HighestVersion(IEnumerable<string?> fileVersions, int major, int? minor = null, int? build = null)
    {
        Version? highest = null;
        foreach (var text in fileVersions)
        {
            var plain = (text ?? "").Trim().Split(' ', StringSplitOptions.RemoveEmptyEntries).FirstOrDefault() ?? "";
            if (!Version.TryParse(plain, out var version) || version.Major != major)
                continue;
            if ((minor.HasValue && version.Minor != minor) || (build.HasValue && version.Build != build))
                continue;
            if (highest == null || version > highest)
                highest = version;
        }
        if (highest == null)
            return null;
        return $"{highest.Major}.{highest.Minor}.{Math.Max(highest.Build, 0)}.{Math.Max(highest.Revision, 0)}";
    }
}
