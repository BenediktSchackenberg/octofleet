using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>An update the Windows Update search offers (one row of the node's update list)</summary>
public class PendingPatch
{
    public string KbId { get; set; } = "";
    public string Title { get; set; } = "";
    public string? Description { get; set; }
    /// <summary>MSRC severity (critical, important, moderate, low); null when Microsoft gives none
    /// (drivers, most non-security updates) - never a default</summary>
    public string? Severity { get; set; }
    public string Category { get; set; } = "security";
    public long DownloadSizeBytes { get; set; }
    public bool IsMandatory { get; set; }
    public string? UpdateId { get; set; }
    /// <summary>never, always, can (may request one) or unknown</summary>
    public string RebootBehavior { get; set; } = "unknown";
    /// <summary>The update IDs this update replaces (IUpdate.SupersededUpdateIDs): the server hides the
    /// replaced ones it lists for the node</summary>
    public List<string> SupersededIds { get; set; } = new();
    /// <summary>A driver's device and version facts (IWindowsDriverUpdate); null for other updates</summary>
    public DriverInfo? Driver { get; set; }
    /// <summary>When Microsoft published the update or last changed its deployment
    /// (IUpdate.LastDeploymentChangeTime), "yyyy-MM-dd"; null if unknown</summary>
    public string? ReleaseDate { get; set; }
}

/// <summary>IWindowsDriverUpdate of a driver update: the device it is for (hardware ID, model, class),
/// who made it and the driver's date - the newest driver per device is the one to offer</summary>
public record DriverInfo(string? HardwareId, string? Model, string? Class, string? Provider, string? VerDate);

/// <summary>
/// Reads Windows Update COM objects (IUpdate, passed as <c>dynamic</c>). Every property is read on its own
/// and as a plain .NET value first: a <c>dynamic</c> expression stays <c>dynamic</c> to the end, so e.g.
/// <c>update.Identity.UpdateID?.ToString()?[..8]</c> was bound at run time, where the range indexer on a
/// string does not exist (RuntimeBinderException) - and the whole update was skipped. One unreadable
/// property costs that property, never the update.
/// </summary>
public static class WindowsUpdateItems
{
    private static readonly Regex Kb = new(@"KB(\d+)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>"KB5034123" from a title like "2024-01 Cumulative Update ... (KB5034123)", else null</summary>
    public static string? ExtractKbId(string? title)
    {
        if (string.IsNullOrEmpty(title)) return null;
        var match = Kb.Match(title);
        return match.Success ? $"KB{match.Groups[1].Value}" : null;
    }

    /// <summary>
    /// The key an update is listed and installed by: the KB in its title, else the KB Windows Update gives for
    /// it (IUpdate.KBArticleIDs - feature updates like "Windows 11, version 26H2" have one but not in the
    /// title), else "UPDATE-" and the first eight characters of its UpdateID (drivers and Store apps have no
    /// KB). The title comes first, so every update that had a KB key keeps it. Null when nothing is known.
    /// </summary>
    public static string? UpdateKey(object updateObject, string? title, string? updateId, Action<string>? debug = null) =>
        ExtractKbId(title) ?? KbArticle(updateObject, debug) ?? UpdateKey(title, updateId);

    /// <summary>The CategoryID of each entry of IUpdate.Categories (GUIDs, the same in every language); what could be read</summary>
    public static List<string?> CategoryIds(object updateObject)
    {
        var ids = new List<string?>();
        try
        {
            dynamic update = updateObject;
            if ((object?)update.Categories is System.Collections.IEnumerable items)
                foreach (object? item in items)
                {
                    if (item is null) continue;
                    dynamic category = item;
                    ids.Add(Read(() => Text((object?)category.CategoryID), null, "category ID"));
                }
        }
        catch (Exception) { /* not readable: the caller treats the update as unknown */ }
        return ids;
    }

    /// <summary>The first KB number in IUpdate.KBArticleIDs as "KB" and digits; null if none, not a number or unreadable</summary>
    public static string? KbArticle(object updateObject, Action<string>? debug = null)
    {
        dynamic update = updateObject;
        try
        {
            object? collection = (object?)update.KBArticleIDs;
            if (collection is System.Collections.IEnumerable items)
                foreach (object? item in items)
                {
                    var value = Text(item)?.Trim();
                    if (string.IsNullOrEmpty(value)) continue;
                    var digits = value.StartsWith("KB", StringComparison.OrdinalIgnoreCase) ? value.Substring(2) : value;
                    if (digits.Length > 0 && digits.Length <= 10 && digits.All(char.IsDigit)) return "KB" + digits;
                }
        }
        catch (Exception ex) { debug?.Invoke($"KBArticleIDs not readable: {ex.Message}"); }
        return null;
    }

    /// <summary>
    /// The key from the title and UpdateID only - the key agents before KBArticleIDs used. The installer
    /// still accepts it, so a job queued with an "UPDATE-..." key finds an update that is now keyed by its KB.
    /// </summary>
    public static string? UpdateKey(string? title, string? updateId)
    {
        var kb = ExtractKbId(title);
        if (kb != null) return kb;
        if (string.IsNullOrWhiteSpace(updateId)) return null;
        var id = updateId.Trim();
        return $"UPDATE-{id.Substring(0, Math.Min(8, id.Length))}";
    }

    /// <summary>The MSRC severity Windows Update names (critical, important, moderate, low), else null:
    /// drivers and most other non-security updates have none, and none is made up</summary>
    public static string? Severity(string? msrcSeverity) => msrcSeverity?.Trim().ToLowerInvariant() switch
    {
        "critical" => "critical",
        "important" => "important",
        "moderate" => "moderate",
        "low" => "low",
        _ => null,
    };

    /// <summary>A property read that may throw (COM error, missing member): the fallback instead</summary>
    public static T Read<T>(Func<T> read, T fallback, string what, Action<string>? debug = null)
    {
        try { return read(); }
        catch (Exception ex)
        {
            debug?.Invoke($"{what} not readable: {ex.GetType().Name}: {ex.Message}");
            return fallback;
        }
    }

    /// <summary>A COM value as a string (null for null/DBNull)</summary>
    public static string? Text(object? value) => value is null || value is DBNull ? null : Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture);

    /// <summary>The update's UpdateID (IUpdate.Identity.UpdateID), null if unreadable</summary>
    public static string? UpdateId(object updateObject, Action<string>? debug = null)
    {
        dynamic update = updateObject;
        object? identity = Read<object?>(() => (object?)update.Identity, null, "Identity", debug);
        if (identity is null) return null;
        dynamic id = identity;
        return Read(() => Text((object?)id.UpdateID), null, "UpdateID", debug);
    }

    /// <summary>The update IDs this update replaces (IUpdate.SupersededUpdateIDs), empty if unreadable</summary>
    public static List<string> SupersededIds(object updateObject, Action<string>? debug = null)
    {
        dynamic update = updateObject;
        var ids = new List<string>();
        try
        {
            object? collection = (object?)update.SupersededUpdateIDs;
            if (collection is System.Collections.IEnumerable items)
                foreach (object? item in items)
                    if (Text(item) is string id && id.Length > 0) ids.Add(id);
        }
        catch (Exception ex) { debug?.Invoke($"SupersededUpdateIDs not readable: {ex.Message}"); }
        return ids;
    }

    /// <summary>
    /// One update of a search result as a list row. Null only when neither a title nor an UpdateID can be
    /// read (nothing to list or install it by).
    /// </summary>
    public static PendingPatch? ReadPending(object updateObject, Action<string>? debug = null)
    {
        dynamic update = updateObject;
        string? rawTitle = Read(() => Text((object?)update.Title), null, "Title", debug);
        string title = string.IsNullOrWhiteSpace(rawTitle) ? "Unknown Update" : rawTitle!;
        void Debug(string message) => debug?.Invoke($"Update {title}: {message}");

        string? updateId = UpdateId(updateObject, Debug);
        string? key = UpdateKey(updateObject, rawTitle, updateId, Debug);
        if (key == null) return null;

        string? description = Read(() => Text((object?)update.Description), null, "Description", Debug);

        string? severity = Severity(Read(() => Text((object?)update.MsrcSeverity), null, "MsrcSeverity", Debug));

        var categories = new List<UpdateCategory>();
        try
        {
            object? collection = (object?)update.Categories;
            if (collection is System.Collections.IEnumerable items)
            {
                foreach (object? cat in items)
                {
                    if (cat is null) continue;
                    dynamic c = cat;
                    // each property on its own: one unreadable property costs that property only
                    categories.Add(new UpdateCategory(
                        Read(() => Text((object?)c.CategoryID), null, "category ID", Debug),
                        Read(() => Text((object?)c.Type), null, "category type", Debug),
                        Read(() => Text((object?)c.Name), null, "category name", Debug)));
                }
            }
        }
        catch (Exception ex) { Debug($"categories not readable: {ex.Message}"); }
        string category = UpdateClassifications.Category(categories);

        // MaxDownloadSize is a DECIMAL in COM
        long downloadSize = Read(() => Convert.ToInt64((object?)update.MaxDownloadSize ?? 0L, System.Globalization.CultureInfo.InvariantCulture), 0L, "MaxDownloadSize", Debug);
        bool isMandatory = Read(() => Convert.ToBoolean((object?)update.IsMandatory ?? false), false, "IsMandatory", Debug);
        bool autoSelect = Read(() => Convert.ToBoolean((object?)update.AutoSelectOnWebSites ?? false), false, "AutoSelectOnWebSites", Debug);

        // Whether installing it needs a reboot: 0 never, 1 always, 2 can request one
        string rebootBehavior = Read(() =>
        {
            object? behavior = (object?)update.InstallationBehavior;
            if (behavior is null) return "unknown";
            dynamic b = behavior;
            return Convert.ToInt32((object?)b.RebootBehavior ?? -1) switch { 0 => "never", 1 => "always", 2 => "can", _ => "unknown" };
        }, "unknown", "RebootBehavior", Debug);

        // Drivers: the device facts (properties of IWindowsDriverUpdate, which driver updates implement)
        DriverInfo? driver = null;
        if (category == "driver")
        {
            string? Prop(Func<object?> read, string what) => Read(() => Text(read())?.Trim(), null, what, Debug) is { Length: > 0 } v ? v : null;
            string? verDate = Read(() => (object?)update.DriverVerDate is DateTime d
                ? d.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture) : null, null, "DriverVerDate", Debug);
            driver = new DriverInfo(Prop(() => (object?)update.DriverHardwareID, "DriverHardwareID"),
                Prop(() => (object?)update.DriverModel, "DriverModel"), Prop(() => (object?)update.DriverClass, "DriverClass"),
                Prop(() => (object?)update.DriverProvider, "DriverProvider"), verDate);
        }

        // DATE in COM; 0001-01-01 / 1899-12-30 when Windows Update has none
        string? releaseDate = Read(() => (object?)update.LastDeploymentChangeTime is DateTime d && d.Year > 1900
            ? d.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture) : null, null, "LastDeploymentChangeTime", Debug);

        return new PendingPatch
        {
            KbId = key,
            Title = title,
            Description = description,
            Severity = severity,
            Category = category,
            DownloadSizeBytes = downloadSize,
            IsMandatory = isMandatory || autoSelect,
            UpdateId = updateId,
            RebootBehavior = rebootBehavior,
            SupersededIds = SupersededIds(updateObject, Debug),
            Driver = driver,
            ReleaseDate = releaseDate,
        };
    }
}

/// <summary>One entry of IUpdate.Categories: CategoryID (a GUID), Type ("UpdateClassification", "Product",
/// ...) and Name (localised by Windows: "Drivers" / "Treiber")</summary>
public record UpdateCategory(string? Id, string? Type, string? Name);

/// <summary>
/// The update's classification by Microsoft's fixed, language-independent classification IDs. The names
/// are localised ("Treiber" on a German Windows), so they are only a fallback when no known ID is there.
/// IDs: "WSUS Classification GUIDs"
/// (https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ff357803(v=vs.85): Security
/// Updates, Critical Updates, Definition Updates, Feature Packs, Update Rollups, Service Packs, Updates),
/// [MS-WSUSAR] "List Update Classifications"
/// (https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-wsusar/c0859ba8-7589-45bb-9198-ed22ccfa99ce)
/// and Get-WsusClassification (Drivers), Update Policy CSP DeferUpdatePeriod
/// (https://learn.microsoft.com/en-us/windows/client-management/mdm/policy-csp-update: Upgrades).
/// </summary>
public static class UpdateClassifications
{
    public const string Drivers = "ebfc1fc5-71a4-4f7b-9aca-3b9a503104a0";
    public const string SecurityUpdates = "0fa1201d-4330-4fa8-8ae9-b877473b6441";
    public const string CriticalUpdates = "e6cf1350-c01b-414d-a61f-263d14d133b4";
    public const string DefinitionUpdates = "e0789628-ce08-4437-be74-2495b842f43b";
    public const string FeaturePacks = "b54e7d24-7add-428f-8b75-90a396fa584f";
    public const string UpdateRollups = "28bc880e-0592-4cbf-8f95-c79b17911d5f";
    public const string ServicePacks = "68c5b0a3-d1a6-4553-ae49-01d3a7827828";
    public const string Updates = "cd5ffd1e-e932-4e3a-bf74-18bf0b1bbd83";
    public const string Upgrades = "3689bdc8-b205-4af4-8d4a-a63924c5e9d5";

    /// <summary>The server's category (driver, feature, security) per classification ID. The server
    /// knows only these three (patch_catalog's check); every other classification stays "security", as
    /// before</summary>
    private static readonly Dictionary<string, string> ById = new(StringComparer.OrdinalIgnoreCase)
    {
        [Drivers] = "driver",
        [FeaturePacks] = "feature",
        [Upgrades] = "feature",
        [SecurityUpdates] = "security",
        [CriticalUpdates] = "security",
        [DefinitionUpdates] = "security",
        [UpdateRollups] = "security",
        [ServicePacks] = "security",
        [Updates] = "security",
    };

    /// <summary>driver / feature / security from the update's categories: the classification ID first
    /// (any category with a known ID - only classifications have these IDs), the English name only when
    /// no category has a known ID (older or unusual data)</summary>
    public static string Category(IEnumerable<UpdateCategory> categories)
    {
        var list = categories.ToList();
        foreach (var c in list)
        {
            var id = c.Id?.Trim().Trim('{', '}');
            if (id != null && ById.TryGetValue(id, out var category)) return category;
        }
        foreach (var c in list)
        {
            var name = c.Name?.ToLowerInvariant() ?? "";
            if (name.Contains("driver")) return "driver";
            if (name.Contains("feature") || name.Contains("upgrade")) return "feature";
            if (name.Contains("security")) return "security";
        }
        return "security";
    }
}
