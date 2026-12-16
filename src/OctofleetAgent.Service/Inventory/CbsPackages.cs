using System.Text.RegularExpressions;
using System.Xml;

namespace OctofleetAgent.Service.Inventory;

/// <summary>What a KB's servicing package says about itself: its name and kind.</summary>
/// <param name="Kb">The KB the package installs (its manifest's package identifier)</param>
/// <param name="Title">The manifest's display name ("Servicing Stack 10.0.26100.9971", "Feature Update for
/// Windows 11 25H2 via Enablement Package (KB5054156)"); null when it has none ("default")</param>
/// <param name="Kind">servicingStack, enablement, cumulative, dotnet - or null</param>
/// <param name="ReleaseType">The manifest's releaseType ("Security Update", "Update", "Feature Pack")</param>
/// <param name="State">The package's servicing state, as DISM shows it (CbsPackages.StateName): installed, installPending
/// (waits for the restart), partiallyInstalled, uninstallPending, permanent</param>
/// <param name="TitleFromBuild">The title is Octofleet's own, made from the OS build (FromLocation), not Microsoft's:
/// a title of the Windows Update history for the same KB replaces it (HistoryTitle)</param>
public record CbsPackageInfo(string Kb, string? Title, string? Kind, string? ReleaseType, string State = CbsPackages.InstalledState,
    bool TitleFromBuild = false);

/// <summary>
/// Names of installed KBs from Component Based Servicing. Win32_QuickFixEngineering lists a servicing stack
/// update or an enablement package only as "Update" / "Security Update", and the Windows Update history often
/// has no entry for them (installed with a cumulative update or offline). Their package does name them:
/// the key under <c>Component Based Servicing\Packages</c> (<c>Package_for_KB5054156~...</c>,
/// <c>Package_for_ServicingStack_9971~...</c>, <c>Package_for_RollupFix~...</c>,
/// <c>Package_for_DotNetRollup_481~...</c>) and its manifest (<c>C:\Windows\servicing\Packages\*.mum</c>):
/// <c>assembly/@displayName</c> and <c>package/@identifier</c> (the KB), <c>@releaseType</c>.
/// The manifests are written in English by Microsoft, on every Windows language. A node has a handful of
/// these packages (6 on a Windows 11 workstation, out of ~5000 keys): only their manifests are read.
/// This class only parses; reading the registry and the files is in HotfixCollector.
/// </summary>
public static class CbsPackages
{
    /// <summary>CBS state "installed" (CurrentState 112 = 0x70)</summary>
    public const int Installed = 112;
    public const string InstalledState = "installed";

    /// <summary>The CBS states (the package key's CurrentState) of a package that is on the node or about to change,
    /// by the names DISM shows for them (dism /online /get-packages, Get-WindowsPackage): what the agent reports per KB.
    /// Absent, resolved, staged and superseded packages are not installed and are left out. The values are Microsoft's
    /// "Applicable/Current State" chart (0 absent, 5 uninstall pending, 16 resolving, 32 resolved, 48 staging, 64 staged,
    /// 80 superseded, 96 install pending, 101 partially installed, 112 installed, 128 permanent):
    /// https://learn.microsoft.com/en-us/archive/blogs/tip_of_the_day/tip-of-the-day-cbs-servicing-states-chart-refresher
    /// - not CbsApi.dll's enumeration on the same page, where 80 means "uninstall requested".</summary>
    private static readonly Dictionary<int, string> States = new()
    {
        [0x05] = "uninstallPending",
        [0x60] = "installPending",
        [0x65] = "partiallyInstalled",
        [Installed] = InstalledState,
        [0x80] = "permanent",
    };

    /// <summary>The state name of a package that is installed or about to change; null for any other state</summary>
    public static string? StateName(int? state) => state is int s && States.TryGetValue(s, out var name) ? name : null;

    /// <summary>At most this many packages are read</summary>
    public const int MaxPackages = 64;

    /// <summary>Only the start of a manifest is read: its assembly and package elements come first. A cumulative
    /// update's manifest is about 1.7 MB (it lists every component), its package element within the first kilobyte;
    /// a limit on the whole file left out every cumulative update.</summary>
    public const int ManifestStartChars = 64 * 1024;

    /// <summary>The first <see cref="ManifestStartChars"/> characters of a manifest (FromManifest stops at the package
    /// element and gives nothing when the start does not reach it)</summary>
    public static string ReadStart(TextReader reader)
    {
        var buffer = new char[ManifestStartChars];
        int length = reader.ReadBlock(buffer, 0, buffer.Length);
        return new string(buffer, 0, length);
    }

    // The KB-level packages only: "Package_for_..." (not "Package_10_for_KB..." parts, not language packs)
    private static readonly Regex Candidate = new(@"^Package_for_(KB\d+|RollupFix|ServicingStack(_\d+)?|DotNetRollup[^~]*)~",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex LanguageVariant = new(@"~[a-z]{2,3}-[A-Za-z]{2,4}~", RegexOptions.CultureInvariant);
    private static readonly Regex KbNumber = new(@"^KB\d{6,8}$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>Whether a key under Component Based Servicing\Packages is a KB's own package</summary>
    public static bool IsCandidate(string? keyName) =>
        !string.IsNullOrEmpty(keyName) && Candidate.IsMatch(keyName) && !LanguageVariant.IsMatch(keyName);

    /// <summary>The package's kind from its key name, else from its display name</summary>
    public static string? Kind(string keyName, string? displayName)
    {
        if (keyName.StartsWith("Package_for_ServicingStack", StringComparison.OrdinalIgnoreCase)) return "servicingStack";
        if (keyName.StartsWith("Package_for_RollupFix", StringComparison.OrdinalIgnoreCase)) return "cumulative";
        if (keyName.StartsWith("Package_for_DotNetRollup", StringComparison.OrdinalIgnoreCase)) return "dotnet";
        if (displayName != null && displayName.Contains("Enablement", StringComparison.OrdinalIgnoreCase)) return "enablement";
        return null;
    }

    /// <summary>The package from its key name and manifest XML; null when the manifest names no KB.
    /// No DTD, no external entities; only the first assembly and package element are read.</summary>
    public static CbsPackageInfo? FromManifest(string keyName, string? xml)
    {
        if (string.IsNullOrWhiteSpace(xml)) return null;
        string? displayName = null, identifier = null, releaseType = null;
        bool assemblySeen = false;
        try
        {
            var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null, IgnoreComments = true };
            using var reader = XmlReader.Create(new StringReader(xml), settings);
            while (reader.Read())
            {
                if (reader.NodeType != XmlNodeType.Element) continue;
                if (!assemblySeen && reader.LocalName == "assembly")
                {
                    assemblySeen = true;
                    displayName = reader.GetAttribute("displayName");
                }
                else if (assemblySeen && reader.LocalName == "package")
                {
                    identifier = reader.GetAttribute("identifier");
                    releaseType = reader.GetAttribute("releaseType");
                    break;
                }
            }
        }
        catch (XmlException)
        {
            return null;
        }
        if (identifier == null || !KbNumber.IsMatch(identifier.Trim())) return null;
        var title = string.IsNullOrWhiteSpace(displayName) || displayName.Trim().Equals("default", StringComparison.OrdinalIgnoreCase)
            ? null : displayName.Trim();
        return new CbsPackageInfo(identifier.Trim().ToUpperInvariant(), title, Kind(keyName, title), string.IsNullOrWhiteSpace(releaseType) ? null : releaseType.Trim());
    }

    // The KB in the last folder of InstallLocation: "...\\metadata\\Windows11.0-KB5143899-x64\\"
    private static readonly Regex LocationKb = new(@"(?<![A-Za-z0-9])KB(\d{6,8})(?!\d)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex KeyKb = new(@"^Package_for_KB(\d{6,8})~", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    // The build in the key name: "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.10253.1.1" -> 26100.10253
    private static readonly Regex KeyBuild = new(@"~(\d{4,6})\.(\d{1,6})\.\d+\.\d+$", RegexOptions.CultureInvariant);

    /// <summary>The package without a manifest that names its KB: Windows 11 installs a cumulative update through its
    /// unified update platform (InstallClient "UpdateAgent") and leaves no manifest in the servicing folder (seen
    /// 2026-12-15, build 26100.10253); the KB is then only in the key name or in InstallLocation. A cumulative update is
    /// named by its OS build, as Microsoft's support pages do; other packages get no title, only their kind.
    /// Null when neither names a KB.</summary>
    public static CbsPackageInfo? FromLocation(string keyName, string? installLocation)
    {
        string? kb = null;
        var fromKey = KeyKb.Match(keyName);
        if (fromKey.Success) kb = "KB" + fromKey.Groups[1].Value;
        else if (!string.IsNullOrWhiteSpace(installLocation))
        {
            var folder = installLocation.TrimEnd('\\', '/');
            folder = folder[(Math.Max(folder.LastIndexOf('\\'), folder.LastIndexOf('/')) + 1)..];
            var m = LocationKb.Match(folder);
            if (m.Success) kb = "KB" + m.Groups[1].Value;
        }
        if (kb == null) return null;
        var kind = Kind(keyName, null);
        var build = KeyBuild.Match(keyName);
        var title = kind == "cumulative" && build.Success ? $"Cumulative Update (OS Build {build.Groups[1].Value}.{build.Groups[2].Value})" : null;
        return new CbsPackageInfo(kb, title, kind, null, TitleFromBuild: title != null);
    }

    /// <summary>The Windows Update history's title for a KB (the history is read newest first: the newest entry with a
    /// title), or null. Microsoft's title, in the node's language ("2026-12 Cumulative Update for Windows 11, version
    /// 26H2 ... (KB5143579)"), names the update better than one made from the OS build.</summary>
    public static string? HistoryTitle(string kb, IEnumerable<(string? KbId, string? Title)> history)
    {
        foreach (var (kbId, title) in history)
            if (kbId != null && kbId.Equals(kb, StringComparison.OrdinalIgnoreCase) && !string.IsNullOrWhiteSpace(title))
                return title.Trim();
        return null;
    }

    /// <summary>KB -> package, from the candidate packages that are installed or about to change (StateName).
    /// <paramref name="packages"/> gives each key's name, CurrentState and InstallName; <paramref name="readManifest"/>
    /// the manifest's text by InstallName (null when missing or too large). A KB with several packages keeps a pending
    /// one (installPending, uninstallPending: the change Windows waits to finish), else the one with a title.</summary>
    public static Dictionary<string, CbsPackageInfo> Resolve(IEnumerable<(string Name, int? State, string? InstallName)> packages,
        Func<string, string?> readManifest) =>
        Resolve(packages.Select(p => (p.Name, p.State, p.InstallName, (string?)null)), readManifest);

    /// <summary>As above, with each key's InstallLocation: when the package has no manifest that names its KB, the KB
    /// comes from its key name (<c>Package_for_KB...</c>) or from InstallLocation (FromLocation).</summary>
    public static Dictionary<string, CbsPackageInfo> Resolve(
        IEnumerable<(string Name, int? State, string? InstallName, string? InstallLocation)> packages, Func<string, string?> readManifest)
    {
        var result = new Dictionary<string, CbsPackageInfo>(StringComparer.OrdinalIgnoreCase);
        int read = 0;
        foreach (var (name, state, installName, installLocation) in packages)
        {
            if (read >= MaxPackages) break;
            var stateName = StateName(state);
            if (stateName == null || !IsCandidate(name) || string.IsNullOrWhiteSpace(installName)) continue;
            // InstallName is a file name in the servicing folder, never a path
            if (installName.IndexOfAny(new[] { '\\', '/', ':' }) >= 0 || !installName.EndsWith(".mum", StringComparison.OrdinalIgnoreCase)) continue;
            read++;
            string? xml;
            try { xml = readManifest(installName); }
            catch (Exception) { xml = null; }
            var info = FromManifest(name, xml) ?? FromLocation(name, installLocation);
            if (info == null) continue;
            info = info with { State = stateName };
            if (!result.TryGetValue(info.Kb, out var known))
            {
                result[info.Kb] = info;
                continue;
            }
            bool pending = Pending(info.State), knownPending = Pending(known.State);
            if (pending && !knownPending)
                result[info.Kb] = info with { Title = info.Title ?? known.Title };
            else if (pending == knownPending && known.Title == null && info.Title != null)
                result[info.Kb] = info;
        }
        return result;
    }

    private static bool Pending(string state) => state is "installPending" or "uninstallPending";
}
