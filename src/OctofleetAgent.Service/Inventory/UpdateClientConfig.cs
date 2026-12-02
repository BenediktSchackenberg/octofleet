using System.Text;

namespace OctofleetAgent.Service.Inventory;

/// <summary>
/// How the Windows Update client is configured, as raw values with where each comes from: the update
/// policies (Group Policy registry keys, the MDM PolicyManager keys), the update services registered with the
/// Windows Update Agent (which one is the default for Automatic Updates), Automatic Updates' own state, the
/// services the client needs, ConfigMgr/WSUS hints. Registry and the Windows Update Agent COM API only - no
/// PowerShell, no WMI. The server translates the values into setting names and meanings
/// (backend/wu_policy_catalog.py); the agent only reads.
/// </summary>
public class UpdateClientInfo
{
    /// <summary>Every value of the policy keys (see <see cref="UpdateClientConfig.PolicyKeys"/>) with its origin</summary>
    public List<UpdatePolicyValue> Policies { get; set; } = new();
    /// <summary>The update services registered with the Windows Update Agent, the default for Automatic Updates first</summary>
    public List<UpdateServiceInfo> Services { get; set; } = new();
    public AutoUpdateInfo? AutoUpdate { get; set; }
    /// <summary>wuauserv, UsoSvc, BITS, DoSvc: state and start type</summary>
    public List<WindowsServiceState> WindowsServices { get; set; } = new();
    /// <summary>Windows Update or component servicing waits for a reboot; null when not readable</summary>
    public bool? RebootPending { get; set; }
    /// <summary>The ConfigMgr client (service ccmexec) is installed: ConfigMgr manages the updates</summary>
    public bool ConfigMgrClient { get; set; }
    /// <summary>The node is itself a WSUS server (service WsusService)</summary>
    public bool WsusServer { get; set; }
    /// <summary>Display names of the domain Group Policy objects the registry extension applied (bounded)</summary>
    public List<string> GroupPolicyObjects { get; set; } = new();
    /// <summary>The cached domain Group Policy files could be read (origins "gpo" are confirmed by them)</summary>
    public bool GroupPolicyCacheRead { get; set; }
    /// <summary>CurrentBuild of the OS (the product name says "Windows 10" on Windows 11)</summary>
    public int? OsBuild { get; set; }
    public string? OsDisplayVersion { get; set; }
    public string? OsEdition { get; set; }
    /// <summary>Parts that could not be read ("services: ..."); the others are still reported</summary>
    public List<string> Errors { get; set; } = new();
}

public class UpdatePolicyValue
{
    /// <summary>The key's short name: WindowsUpdate, AU, DeliveryOptimization, MdmUpdate, MdmDeliveryOptimization, UX</summary>
    public string Key { get; set; } = "";
    public string Name { get; set; } = "";
    /// <summary>A number (DWORD/QWORD) or a text (REG_SZ; a multi-string joined by ';'); binary values as hex</summary>
    public object? Value { get; set; }
    /// <summary>gpo (a domain Group Policy object sets it), gpoProbable (domain GPOs were applied but their
    /// files were not readable), localGpo (the local Group Policy), mdm (Intune/MDM), local (the Settings
    /// app), unknown (written directly or left behind)</summary>
    public string Origin { get; set; } = "unknown";
}

public class UpdateServiceInfo
{
    public string? Name { get; set; }
    public string? ServiceId { get; set; }
    public bool? IsDefaultAUService { get; set; }
    public bool? IsManaged { get; set; }
    public bool? IsRegisteredWithAU { get; set; }
    public string? ServiceUrl { get; set; }
}

public class AutoUpdateInfo
{
    public bool? ServiceEnabled { get; set; }
    /// <summary>0 not configured, 1 disabled, 2 notify before download, 3 notify before installation, 4 scheduled installation</summary>
    public int? NotificationLevel { get; set; }
    public DateTime? LastSearchSuccess { get; set; }
    public DateTime? LastInstallSuccess { get; set; }
}

public class WindowsServiceState
{
    public string Name { get; set; } = "";
    public bool Installed { get; set; }
    /// <summary>Running, Stopped, ... (ServiceControllerStatus)</summary>
    public string? State { get; set; }
    /// <summary>Automatic, Manual, Disabled, ... (ServiceStartMode)</summary>
    public string? StartType { get; set; }
}

/// <summary>What <see cref="UpdateClientConfig.Build"/> reads; the agent's implementation is
/// UpdateClientCollector (registry, files, COM), the tests use fakes.</summary>
public interface IUpdateClientSource
{
    /// <summary>The values of HKLM\<paramref name="path"/> by name; null when the key does not exist</summary>
    IReadOnlyDictionary<string, object?>? RegistryValues(string path);
    /// <summary>The names of the subkeys of HKLM\<paramref name="path"/> (empty when it does not exist)</summary>
    IReadOnlyList<string> RegistrySubKeys(string path);
    bool RegistryKeyExists(string path);
    /// <summary>The local Group Policy's machine Registry.pol; null when there is none</summary>
    byte[]? LocalPolicyFile();
    /// <summary>The machine Registry.pol files of the cached domain Group Policy objects; null when the cache
    /// is not there or not readable</summary>
    IReadOnlyList<byte[]>? DomainPolicyFiles();
    /// <summary>A COM object by ProgID (Microsoft.Update.ServiceManager, Microsoft.Update.AutoUpdate); null if not registered</summary>
    object? CreateCom(string progId);
    /// <summary>null when the service is not installed</summary>
    WindowsServiceState? Service(string name);
}

/// <summary>Builds <see cref="UpdateClientInfo"/> from an <see cref="IUpdateClientSource"/>. Each part is read
/// on its own: one that fails (a COM error, a throwing property, a broken policy file) is named in Errors and
/// the rest is still reported.</summary>
public static class UpdateClientConfig
{
    public const string PolicyRoot = @"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate";

    /// <summary>The keys read, by short name; the policy keys under SOFTWARE\Policies take their origin from the
    /// Group Policy files, the PolicyManager keys are MDM, UX\Settings is the Settings app; the Wua keys are
    /// Windows Update's own values (what it applies and remembers - no policies), shown apart on the page</summary>
    public static readonly (string Key, string Path, string? FixedOrigin)[] PolicyKeys =
    {
        ("WindowsUpdate", PolicyRoot, null),
        ("AU", PolicyRoot + @"\AU", null),
        ("DeliveryOptimization", @"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization", null),
        ("MdmUpdate", @"SOFTWARE\Microsoft\PolicyManager\current\device\Update", "mdm"),
        ("MdmDeliveryOptimization", @"SOFTWARE\Microsoft\PolicyManager\current\device\DeliveryOptimization", "mdm"),
        ("UX", @"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings", "local"),
        ("WuaPolicyState", @"SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\PolicyState", "wua"),
        ("WuaAutoUpdate", @"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update", "wua"),
    };

    /// <summary>The registry client side extension's history: one subkey per applied GPO
    /// (DisplayName, GPOLink: 1 local, 2 site, 3 domain, 4 organizational unit)</summary>
    public const string RegistryCseHistory = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\History\{35378EAC-683F-11D2-A89A-00C04FBBCFA2}";

    public static readonly string[] RebootKeys =
    {
        @"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
        @"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
    };

    public static readonly string[] ClientServices = { "wuauserv", "UsoSvc", "BITS", "DoSvc" };

    public const int MaxValuesPerKey = 100;
    public const int MaxText = 512;
    public const int MaxServices = 20;
    public const int MaxGpos = 50;

    public static UpdateClientInfo Build(IUpdateClientSource source)
    {
        var info = new UpdateClientInfo();
        void Part(string name, Action read)
        {
            try { read(); }
            catch (Exception ex) { info.Errors.Add($"{name}: {Short(ex)}"); }
        }

        // Group Policy files: which policy values a GPO sets (key\name, lower case)
        HashSet<string>? domain = null, local = null;
        var domainGposApplied = false;
        Part("groupPolicy", () =>
        {
            foreach (var sub in source.RegistrySubKeys(RegistryCseHistory).Take(MaxGpos * 2))
            {
                var v = source.RegistryValues(RegistryCseHistory + "\\" + sub);
                if (LapsPolicy.Int(v, "GPOLink") is int link && link > 1)
                {
                    domainGposApplied = true;
                    var display = Clip(LapsPolicy.Text(v, "DisplayName"));
                    if (display != null && info.GroupPolicyObjects.Count < MaxGpos && !info.GroupPolicyObjects.Contains(display))
                        info.GroupPolicyObjects.Add(display);
                }
            }
        });
        Part("localPolicyFile", () =>
        {
            var file = source.LocalPolicyFile();
            if (file != null) local = PolicyNames(RegistryPol.Parse(file));
        });
        Part("domainPolicyFiles", () =>
        {
            var files = source.DomainPolicyFiles();
            if (files == null) return;
            domain = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var file in files)
            {
                try { domain.UnionWith(PolicyNames(RegistryPol.Parse(file))); }
                catch (Exception ex) { info.Errors.Add($"domainPolicyFile: {Short(ex)}"); }
            }
            info.GroupPolicyCacheRead = files.Count > 0;
        });

        foreach (var (key, path, fixedOrigin) in PolicyKeys)
        {
            Part($"registry {key}", () =>
            {
                var values = source.RegistryValues(path);
                if (values == null) return;
                foreach (var (name, raw) in values.OrderBy(v => v.Key, StringComparer.OrdinalIgnoreCase).Take(MaxValuesPerKey))
                {
                    if (string.IsNullOrEmpty(name)) continue;  // the key's (Default) value
                    info.Policies.Add(new UpdatePolicyValue
                    {
                        Key = key, Name = name, Value = Value(raw),
                        Origin = fixedOrigin ?? Origin($@"{path}\{name}", domain, local, domainGposApplied),
                    });
                }
            });
        }

        Part("updateServices", () => info.Services = ReadServices(source.CreateCom("Microsoft.Update.ServiceManager"), info.Errors));
        Part("autoUpdate", () => info.AutoUpdate = ReadAutoUpdate(source.CreateCom("Microsoft.Update.AutoUpdate"), info.Errors));
        foreach (var name in ClientServices)
            Part($"service {name}", () => info.WindowsServices.Add(source.Service(name) ?? new WindowsServiceState { Name = name }));
        Part("configMgr", () => info.ConfigMgrClient = source.Service("ccmexec") != null);
        Part("wsusServer", () => info.WsusServer = source.Service("WsusService") != null);
        Part("rebootPending", () => info.RebootPending = RebootKeys.Any(source.RegistryKeyExists));
        Part("os", () =>
        {
            var os = source.RegistryValues(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion");
            info.OsBuild = LapsPolicy.Int(os, "CurrentBuild") ?? LapsPolicy.Int(os, "CurrentBuildNumber");
            info.OsDisplayVersion = Clip(LapsPolicy.Text(os, "DisplayVersion"));
            info.OsEdition = Clip(LapsPolicy.Text(os, "EditionID"));
        });
        return info;
    }

    /// <summary>gpo when a cached domain GPO file sets the value; localGpo when the local Group Policy does;
    /// gpoProbable when domain GPOs were applied but their files could not be read; unknown otherwise (set
    /// directly, by a script, or left behind by a removed policy)</summary>
    public static string Origin(string fullName, ISet<string>? domain, ISet<string>? local, bool domainGposApplied)
    {
        if (domain != null && domain.Contains(fullName)) return "gpo";
        if (local != null && local.Contains(fullName)) return "localGpo";
        if (domain == null && domainGposApplied) return "gpoProbable";
        return "unknown";
    }

    private static HashSet<string> PolicyNames(IEnumerable<RegistryPol.Entry> entries)
    {
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var e in entries)
        {
            // "**del.Name" / "**DeleteValues" remove values: they set nothing
            if (e.ValueName.StartsWith("**", StringComparison.Ordinal) || e.ValueName.Length == 0) continue;
            names.Add($@"{e.Key.TrimStart('\\')}\{e.ValueName}");
        }
        return names;
    }

    /// <summary>A registry value as JSON can carry it: numbers stay numbers, texts are clipped, multi-strings joined, binaries as hex</summary>
    public static object? Value(object? raw) => raw switch
    {
        null => null,
        int or long => raw,
        uint u => (long)u,
        ulong ul => ul <= long.MaxValue ? (long)ul : ul.ToString(),
        string s => Clip(s),
        string[] list => Clip(string.Join(";", list)),
        byte[] bytes => Clip(Convert.ToHexString(bytes)),
        _ => Clip(raw.ToString()),
    };

    /// <summary>The registered update services, the default for Automatic Updates first. A property that
    /// throws leaves that property empty, never the service out.</summary>
    public static List<UpdateServiceInfo> ReadServices(object? serviceManager, List<string> errors)
    {
        var list = new List<UpdateServiceInfo>();
        if (serviceManager == null) { errors.Add("updateServices: Microsoft.Update.ServiceManager not available"); return list; }
        dynamic sm = serviceManager;
        System.Collections.IEnumerable services = sm.Services;
        foreach (dynamic s in services)
        {
            if (list.Count >= MaxServices) break;
            list.Add(new UpdateServiceInfo
            {
                Name = Clip(ReadText(() => (object?)s.Name)),
                ServiceId = Clip(ReadText(() => (object?)s.ServiceID)),
                IsDefaultAUService = Read<bool>(() => (object?)s.IsDefaultAUService),
                IsManaged = Read<bool>(() => (object?)s.IsManaged),
                IsRegisteredWithAU = Read<bool>(() => (object?)s.IsRegisteredWithAU),
                ServiceUrl = Clip(ReadText(() => (object?)s.ServiceUrl)),
            });
        }
        // stable: the default first, then in the order Windows lists them
        return list.Select((svc, i) => (svc, i)).OrderBy(x => x.svc.IsDefaultAUService == true ? 0 : 1).ThenBy(x => x.i).Select(x => x.svc).ToList();
    }

    public static AutoUpdateInfo? ReadAutoUpdate(object? autoUpdate, List<string> errors)
    {
        if (autoUpdate == null) { errors.Add("autoUpdate: Microsoft.Update.AutoUpdate not available"); return null; }
        dynamic au = autoUpdate;
        return new AutoUpdateInfo
        {
            ServiceEnabled = Read<bool>(() => (object?)au.ServiceEnabled),
            NotificationLevel = Read<int>(() => (object?)au.Settings.NotificationLevel),
            // IAutomaticUpdates2.Results; a date that was never set comes back as the COM zero date or throws
            LastSearchSuccess = Date(Read<DateTime>(() => (object?)au.Results.LastSearchSuccessDate)),
            LastInstallSuccess = Date(Read<DateTime>(() => (object?)au.Results.LastInstallationSuccessDate)),
        };
    }

    /// <summary>One property read: an exception or a value of another type gives null (never the caller's
    /// whole item). Takes object, not dynamic: a dynamic result must never reach an indexer or a range.</summary>
    public static T? Read<T>(Func<object?> read) where T : struct => ReadValue(read) switch
    {
        T value => value,
        IConvertible c when typeof(T) != typeof(DateTime) => TryConvert<T>(c),
        _ => null,
    };

    public static string? ReadText(Func<object?> read) => ReadValue(read) is { } value ? value.ToString() : null;

    private static object? ReadValue(Func<object?> read)
    {
        try { return read(); }
        catch { return null; }
    }

    private static T? TryConvert<T>(IConvertible c) where T : struct
    {
        try { return (T)Convert.ChangeType(c, typeof(T), System.Globalization.CultureInfo.InvariantCulture); }
        catch { return null; }
    }

    private static DateTime? Date(DateTime? d) => d is { Year: >= 1980 } value ? DateTime.SpecifyKind(value, DateTimeKind.Utc) : null;

    public static string? Clip(string? s)
    {
        if (s == null) return null;
        s = s.Replace("\0", "").Trim();
        if (s.Length == 0) return null;
        return s.Length <= MaxText ? s : s[..MaxText];
    }

    private static string Short(Exception ex) => Clip(ex.GetType().Name + ": " + ex.Message) ?? ex.GetType().Name;
}

/// <summary>Reads a Group Policy registry file (Registry.pol, "PReg" version 1): a header, then entries
/// <c>[key;value;type;size;data]</c> in UTF-16LE. Only the key and value names are needed here - which
/// values a policy object sets. A broken file throws FormatException.</summary>
public static class RegistryPol
{
    public record Entry(string Key, string ValueName, int Type, byte[] Data);

    public const int MaxEntries = 20_000;

    public static List<Entry> Parse(byte[] file)
    {
        if (file.Length < 8 || file[0] != (byte)'P' || file[1] != (byte)'R' || file[2] != (byte)'e' || file[3] != (byte)'g')
            throw new FormatException("not a PReg file");
        if (BitConverter.ToInt32(file, 4) != 1) throw new FormatException("unknown PReg version");
        var entries = new List<Entry>();
        var pos = 8;
        while (pos + 1 < file.Length)
        {
            if (entries.Count >= MaxEntries) break;
            Expect(file, ref pos, '[');
            var key = Text(file, ref pos);
            Expect(file, ref pos, ';');
            var name = Text(file, ref pos);
            Expect(file, ref pos, ';');
            var type = Int(file, ref pos);
            Expect(file, ref pos, ';');
            var size = Int(file, ref pos);
            Expect(file, ref pos, ';');
            if (size < 0 || pos + size > file.Length) throw new FormatException("data beyond the end of the file");
            var data = file[pos..(pos + size)];
            pos += size;
            Expect(file, ref pos, ']');
            entries.Add(new Entry(key, name, type, data));
        }
        return entries;
    }

    private static void Expect(byte[] f, ref int pos, char c)
    {
        if (pos + 1 >= f.Length || f[pos] != (byte)c || f[pos + 1] != 0) throw new FormatException($"expected '{c}' at {pos}");
        pos += 2;
    }

    /// <summary>A zero-terminated UTF-16LE string</summary>
    private static string Text(byte[] f, ref int pos)
    {
        var start = pos;
        while (pos + 1 < f.Length && (f[pos] != 0 || f[pos + 1] != 0)) pos += 2;
        if (pos + 1 >= f.Length) throw new FormatException("unterminated string");
        var s = Encoding.Unicode.GetString(f, start, pos - start);
        pos += 2;
        return s;
    }

    private static int Int(byte[] f, ref int pos)
    {
        if (pos + 4 > f.Length) throw new FormatException("truncated number");
        var v = BitConverter.ToInt32(f, pos);
        pos += 4;
        return v;
    }

    /// <summary>Writes a PReg file (for tests)</summary>
    public static byte[] Write(IEnumerable<(string Key, string Name, int Type, byte[] Data)> entries)
    {
        using var ms = new MemoryStream();
        void W(string s) { var b = Encoding.Unicode.GetBytes(s); ms.Write(b); }
        ms.Write("PReg"u8);
        ms.Write(BitConverter.GetBytes(1));
        foreach (var (key, name, type, data) in entries)
        {
            W("["); W(key + "\0"); W(";"); W(name + "\0"); W(";");
            ms.Write(BitConverter.GetBytes(type)); W(";");
            ms.Write(BitConverter.GetBytes(data.Length)); W(";");
            ms.Write(data); W("]");
        }
        return ms.ToArray();
    }
}
