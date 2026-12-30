using System.Text;
using OctofleetAgent.Service.Inventory;

// How the Windows Update client is configured (UpdateClientConfig.Build), from a fake registry, fake Group
// Policy files and fake Windows Update Agent COM objects: a WSUS server by domain Group Policy, a Windows 11
// workstation with automatic updates off by local Group Policy, Windows Update with nothing set, Windows Update
// for Business by MDM next to Group Policy whose files are not cached, and parts that throw.

var failures = 0;
void Assert(bool ok, string what)
{
    Console.WriteLine($"{(ok ? "ok  " : "FAIL")} {what}");
    if (!ok) failures++;
}

const string WuGuid = "9482f4b4-e343-43b6-b170-9a65bc822c77";
const string MuGuid = "7971f918-a847-4430-9279-4a52d1efe18d";
const string WsusGuid = "3da21691-e39d-4da6-8a4b-b43877bcb1b7";
const string Wu = UpdateClientConfig.PolicyRoot;
const string Au = UpdateClientConfig.PolicyRoot + @"\AU";
const string Do = @"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization";
const string Mdm = @"SOFTWARE\Microsoft\PolicyManager\current\device\Update";
const string Os = @"SOFTWARE\Microsoft\Windows NT\CurrentVersion";

static byte[] Dword(int v) => BitConverter.GetBytes(v);
static byte[] Sz(string s) => Encoding.Unicode.GetBytes(s + "\0");

// ---- the Group Policy file format
var pol = RegistryPol.Write(new[]
{
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "NoAutoUpdate", 4, Dword(1)),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate", "WUServer", 1, Sz("https://wsus.example.test:8531")),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate", "**del.WUStatusServer", 1, Sz(" ")),
});
var parsed = RegistryPol.Parse(pol);
Assert(parsed.Count == 3 && parsed[0].ValueName == "NoAutoUpdate" && BitConverter.ToInt32(parsed[0].Data) == 1, "PReg: entries with key, name, type and data");
Assert(parsed[1].Key.EndsWith("WindowsUpdate") && parsed[1].Type == 1, "PReg: a string entry");
Assert(Throws(() => RegistryPol.Parse(Encoding.ASCII.GetBytes("not a policy file"))), "PReg: a file without the PReg header is refused");
Assert(Throws(() => RegistryPol.Parse(pol[..(pol.Length - 7)])), "PReg: a truncated file is refused");
Assert(RegistryPol.Parse(RegistryPol.Write(Array.Empty<(string, string, int, byte[])>())).Count == 0, "PReg: an empty policy file");

// ---- origins
var dom = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { $@"{Au}\UseWUServer" };
var loc = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { $@"{Au}\NoAutoUpdate", $@"{Au}\UseWUServer" };
Assert(UpdateClientConfig.Origin($@"{Au}\USEWUSERVER", dom, loc, true) == "gpo", "origin: a cached domain GPO sets it (wins over the local GPO, case-insensitive)");
Assert(UpdateClientConfig.Origin($@"{Au}\NoAutoUpdate", dom, loc, true) == "localGpo", "origin: only the local Group Policy sets it");
Assert(UpdateClientConfig.Origin($@"{Au}\AUOptions", dom, loc, true) == "unknown", "origin: domain files read, not in them: unknown (set directly or left behind)");
Assert(UpdateClientConfig.Origin($@"{Au}\AUOptions", null, null, true) == "gpoProbable", "origin: domain GPOs applied, files not cached: probably Group Policy");
Assert(UpdateClientConfig.Origin($@"{Au}\AUOptions", null, null, false) == "unknown", "origin: no GPO at all: unknown");

// ---- 1. a WSUS server by domain Group Policy (it is a WSUS server itself), Microsoft Update registered as well
var wsusPol = RegistryPol.Write(new[]
{
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate", "WUServer", 1, Sz("https://wsus.example.test:8531")),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate", "WUStatusServer", 1, Sz("https://wsus.example.test:8531")),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate", "TargetGroupEnabled", 4, Dword(1)),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate", "TargetGroup", 1, Sz("server")),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "UseWUServer", 4, Dword(1)),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "AUOptions", 4, Dword(7)),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "ScheduledInstallDay", 4, Dword(0)),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "ScheduledInstallTime", 4, Dword(3)),
    (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "DetectionFrequency", 4, Dword(6)),
});
var server = new FakeSource
{
    Registry =
    {
        [Wu] = Vals(("WUServer", "https://wsus.example.test:8531"), ("WUStatusServer", "https://wsus.example.test:8531"), ("TargetGroupEnabled", 1), ("TargetGroup", "server")),
        [Au] = Vals(("UseWUServer", 1), ("AUOptions", 7), ("ScheduledInstallDay", 0), ("ScheduledInstallTime", 3), ("DetectionFrequency", 6), ("DetectionFrequencyEnabled", 1)),
        [Do] = Vals(("DODownloadMode", 1)),
        [Os] = Vals(("CurrentBuild", "20348"), ("EditionID", "ServerStandard")),
        [UpdateClientConfig.RegistryCseHistory + @"\0"] = Vals(("DisplayName", "Server updates"), ("GPOLink", 3)),
        [UpdateClientConfig.RegistryCseHistory + @"\1"] = Vals(("DisplayName", "Local Group Policy"), ("GPOLink", 1)),
    },
    SubKeys = { [UpdateClientConfig.RegistryCseHistory] = new[] { "0", "1" } },
    Domain = new[] { wsusPol },
    Com =
    {
        ["Microsoft.Update.ServiceManager"] = new FakeServiceManager(
            new FakeService("Microsoft Update", MuGuid, false, false, true, ""),
            new FakeService("Windows Server Update Service", WsusGuid, true, true, true, "")),
        ["Microsoft.Update.AutoUpdate"] = new FakeAutoUpdate(true, 4, new DateTime(2026, 11, 30, 3, 0, 0), new DateTime(1899, 12, 30)),
    },
    Services = { ["wuauserv"] = Svc("wuauserv", "Running", "Manual"), ["BITS"] = Svc("BITS", "Running", "Manual"), ["WsusService"] = Svc("WsusService", "Running", "Automatic") },
    Keys = { UpdateClientConfig.RebootKeys[0] },
};
var s = UpdateClientConfig.Build(server);
Assert(s.Errors.Count == 0, "WSUS server: no errors (" + string.Join("; ", s.Errors) + ")");
Assert(s.Services.Count == 2 && s.Services[0].ServiceId == WsusGuid && s.Services[0].IsDefaultAUService == true && s.Services[0].IsManaged == true, "WSUS server: the default service for Automatic Updates (WSUS) is listed first");
Assert(P(s, "WindowsUpdate", "WUServer")?.Origin == "gpo" && (string?)P(s, "WindowsUpdate", "WUServer")?.Value == "https://wsus.example.test:8531", "WSUS server: WUServer from a domain GPO, value as text");
Assert(P(s, "AU", "AUOptions")?.Origin == "gpo" && P(s, "AU", "AUOptions")?.Value is int and 7, "WSUS server: AUOptions 7 from a domain GPO, as a number");
Assert(P(s, "AU", "DetectionFrequencyEnabled")?.Origin == "unknown", "WSUS server: a value no GPO file sets is unknown");
Assert(P(s, "DeliveryOptimization", "DODownloadMode")?.Value is int and 1, "WSUS server: Delivery Optimization download mode");
Assert(s.GroupPolicyObjects.SequenceEqual(new[] { "Server updates" }) && s.GroupPolicyCacheRead, "WSUS server: the domain GPO is named, the local one is not");
Assert(s.WsusServer && !s.ConfigMgrClient && s.RebootPending == true, "WSUS server: is a WSUS server, no ConfigMgr, reboot pending");
Assert(s.AutoUpdate?.ServiceEnabled == true && s.AutoUpdate.NotificationLevel == 4 && s.AutoUpdate.LastSearchSuccess?.Day == 30, "WSUS server: Automatic Updates enabled, scheduled installation, last search");
Assert(s.AutoUpdate?.LastInstallSuccess == null, "WSUS server: the COM zero date is no installation date");
Assert(s.WindowsServices.Select(w => w.Name).SequenceEqual(UpdateClientConfig.ClientServices), "WSUS server: the four client services in order");
Assert(s.WindowsServices.Single(w => w.Name == "UsoSvc") is { Installed: false, State: null }, "WSUS server: a missing service is reported as not installed");
Assert(s.OsBuild == 20348 && s.OsEdition == "ServerStandard", "WSUS server: build from a REG_SZ CurrentBuild");

// ---- 2. a Windows 11 workstation: automatic updates off by the local Group Policy, Microsoft Update default
var localPol = RegistryPol.Write(new[]
{
    (@"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "NoAutoUpdate", 4, Dword(1)),
    (@"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate", "DisableWindowsUpdateAccess", 4, Dword(1)),
});
var workstation = new FakeSource
{
    Registry =
    {
        [Wu] = Vals(("DisableWindowsUpdateAccess", 1)),
        [Au] = Vals(("NoAutoUpdate", 1)),
        [Os] = Vals(("CurrentBuild", "26100"), ("DisplayVersion", "24H2"), ("EditionID", "Professional")),
    },
    Local = localPol,
    Com =
    {
        ["Microsoft.Update.ServiceManager"] = new FakeServiceManager(
            new FakeService("Windows Update", WuGuid, false, false, false, ""),
            new FakeService("Microsoft Update", MuGuid, true, false, true, "https://fe2.update.microsoft.com/v6/")),
        ["Microsoft.Update.AutoUpdate"] = new FakeAutoUpdate(true, 1, null, null),
    },
    Services = { ["wuauserv"] = Svc("wuauserv", "Stopped", "Manual"), ["UsoSvc"] = Svc("UsoSvc", "Running", "Automatic"), ["BITS"] = Svc("BITS", "Stopped", "Manual"), ["DoSvc"] = Svc("DoSvc", "Running", "Automatic") },
};
var w = UpdateClientConfig.Build(workstation);
Assert(w.Errors.Count == 0, "workstation: no errors");
Assert(P(w, "AU", "NoAutoUpdate") is { Origin: "localGpo", Value: 1 }, "workstation: NoAutoUpdate 1 from the local Group Policy");
Assert(P(w, "WindowsUpdate", "DisableWindowsUpdateAccess")?.Origin == "localGpo", "workstation: Windows Update access disabled by the local Group Policy");
Assert(w.Services[0].ServiceId == MuGuid && w.Services[1].ServiceId == WuGuid, "workstation: Microsoft Update (default) first, Windows Update after it");
Assert(w.AutoUpdate?.NotificationLevel == 1 && w.AutoUpdate.LastSearchSuccess == null, "workstation: notification level 1 (disabled), no last search");
Assert(w.GroupPolicyObjects.Count == 0 && !w.GroupPolicyCacheRead && !w.WsusServer && !w.ConfigMgrClient && w.RebootPending == false, "workstation: no domain GPO, no WSUS, no ConfigMgr, no reboot pending");
Assert(w.OsBuild == 26100 && w.OsDisplayVersion == "24H2", "workstation: build 26100 (Windows 11) and display version");

// ---- 3. nothing set: Windows Update, no policies at all
var plain = new FakeSource
{
    Com =
    {
        ["Microsoft.Update.ServiceManager"] = new FakeServiceManager(new FakeService("Windows Update", WuGuid, true, false, true, "")),
        ["Microsoft.Update.AutoUpdate"] = new FakeAutoUpdate(true, 0, null, null),
    },
};
var n = UpdateClientConfig.Build(plain);
Assert(n.Errors.Count == 0 && n.Policies.Count == 0 && n.Services.Single().ServiceId == WuGuid, "nothing set: no policies, Windows Update is the default service");
Assert(n.OsBuild == null && n.RebootPending == false && n.WindowsServices.All(x => !x.Installed), "nothing set: no OS key, nothing installed: empty, no error");

// ---- 4. Windows Update for Business by MDM next to domain Group Policy whose files are not cached
var mixed = new FakeSource
{
    Registry =
    {
        [Wu] = Vals(("DeferFeatureUpdates", 1), ("DeferFeatureUpdatesPeriodInDays", 30), ("", "default value")),
        [Mdm] = Vals(("AllowAutoUpdate", 2), ("AllowAutoUpdate_ProviderSet", 1), ("DeferQualityUpdatesPeriodInDays", 7), ("ActiveHoursStart", 8u)),
        [@"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"] = Vals(("ActiveHoursEnd", 17), ("SmartActiveHoursState", 1)),
        [@"SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\PolicyState"] = Vals(("DeferQualityUpdates", 1), ("PolicySources", 4)),
        [@"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update"] = Vals(("AUOptions", 2)),
        [UpdateClientConfig.RegistryCseHistory + @"\0"] = Vals(("DisplayName", "Workstation baseline"), ("GPOLink", 4)),
    },
    SubKeys = { [UpdateClientConfig.RegistryCseHistory] = new[] { "0" } },
    Com = { ["Microsoft.Update.ServiceManager"] = new FakeServiceManager(new FakeService("Windows Update", WuGuid, true, false, true, "")) },
};
var m = UpdateClientConfig.Build(mixed);
Assert(P(m, "WindowsUpdate", "DeferFeatureUpdatesPeriodInDays") is { Origin: "gpoProbable", Value: 30 }, "mixed: Group Policy value without cached files: probably Group Policy");
Assert(P(m, "MdmUpdate", "AllowAutoUpdate") is { Origin: "mdm", Value: 2 } && P(m, "MdmUpdate", "AllowAutoUpdate_ProviderSet") != null, "mixed: MDM values with origin mdm (helper values too - the server leaves them out)");
Assert(P(m, "MdmUpdate", "ActiveHoursStart")?.Value is long and 8, "mixed: a uint value becomes a number");
Assert(P(m, "UX", "ActiveHoursEnd")?.Origin == "local", "mixed: the Settings app's values are local");
Assert(P(m, "WuaPolicyState", "PolicySources") is { Origin: "wua", Value: 4 } && P(m, "WuaAutoUpdate", "AUOptions")?.Origin == "wua",
    "mixed: Windows Update's own values (policy state, Auto Update) are read with origin wua");
Assert(!m.Policies.Any(p => p.Name == ""), "mixed: the key's default value is left out");
Assert(m.AutoUpdate == null && m.Errors.Count == 1 && m.Errors[0].StartsWith("autoUpdate"), "mixed: no AutoUpdate object: named in the errors, the rest reported");

// ---- 5. parts that throw: one bad property, one bad key, one bad policy file, a COM object that fails
var broken = new FakeSource
{
    Registry =
    {
        [Au] = Vals(("UseWUServer", 1)),
        [Do] = Vals(("DODownloadMode", 0)),
        [Wu] = Vals(("Multi", new[] { "a", "b" }), ("Binary", new byte[] { 0xAB, 0x01 }), ("Long", new string('x', 2000)), ("Nul", "ab\0c"), ("Big", ulong.MaxValue)),
    },
    ThrowOn = { Do },
    Local = Encoding.ASCII.GetBytes("garbage"),
    Domain = new[] { Encoding.ASCII.GetBytes("broken"), RegistryPol.Write(new[] { (@"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "UseWUServer", 4, Dword(1)) }) },
    Com =
    {
        ["Microsoft.Update.ServiceManager"] = new FakeServiceManager(
            new FakeService("Windows Server Update Service", WsusGuid, true, true, true, "") { ThrowManaged = true },
            new FakeService(null, MuGuid, false, false, true, "")),
    },
    ThrowCom = { "Microsoft.Update.AutoUpdate" },
    ThrowService = { "BITS" },
};
var b = UpdateClientConfig.Build(broken);
Assert(b.Services.Count == 2 && b.Services[0].IsManaged == null && b.Services[0].Name == "Windows Server Update Service", "throwing: a property that throws is empty, the service is kept");
Assert(b.Services[1].Name == null && b.Services[1].ServiceId == MuGuid, "throwing: a null name does not lose the service");
Assert(P(b, "AU", "UseWUServer")?.Origin == "gpo", "throwing: a broken domain policy file does not lose the readable one");
Assert(b.Errors.Any(e => e.StartsWith("localPolicyFile")) && b.Errors.Any(e => e.StartsWith("domainPolicyFile")), "throwing: the broken policy files are named");
Assert(b.Errors.Any(e => e.StartsWith("registry DeliveryOptimization")) && P(b, "DeliveryOptimization", "DODownloadMode") == null, "throwing: an unreadable key is named, the others are read");
Assert(b.Errors.Any(e => e.StartsWith("autoUpdate")) && b.AutoUpdate == null, "throwing: a failing COM object is named");
Assert(b.Errors.Any(e => e.StartsWith("service BITS")) && b.WindowsServices.Count == 3, "throwing: a failing service query is named, the other services are reported");
Assert((string?)P(b, "WindowsUpdate", "Multi")?.Value == "a;b" && (string?)P(b, "WindowsUpdate", "Binary")?.Value == "AB01", "values: multi-string joined, binary as hex");
Assert(((string?)P(b, "WindowsUpdate", "Long")?.Value)?.Length == UpdateClientConfig.MaxText && (string?)P(b, "WindowsUpdate", "Nul")?.Value == "abc", "values: long texts clipped, NUL removed");
Assert((string?)P(b, "WindowsUpdate", "Big")?.Value == ulong.MaxValue.ToString(), "values: a QWORD beyond long as text");

// ---- bounds: at most MaxValuesPerKey values per key, MaxServices services
var many = new FakeSource { Registry = { [Wu] = Enumerable.Range(0, 500).ToDictionary(i => $"V{i:000}", i => (object?)i, StringComparer.OrdinalIgnoreCase) } };
var manyServices = Enumerable.Range(0, 50).Select(i => new FakeService($"S{i}", Guid.NewGuid().ToString(), false, false, false, "")).ToArray();
many.Com["Microsoft.Update.ServiceManager"] = new FakeServiceManager(manyServices);
var big = UpdateClientConfig.Build(many);
Assert(big.Policies.Count == UpdateClientConfig.MaxValuesPerKey && big.Services.Count == UpdateClientConfig.MaxServices, "bounds: values per key and services are capped");

// ---- reading values never goes through a dynamic indexer: a wrong type gives null
Assert(UpdateClientConfig.Read<int>(() => "7") == 7 && UpdateClientConfig.Read<int>(() => "x") == null && UpdateClientConfig.Read<bool>(() => throw new InvalidCastException()) == null, "Read: converts, or null on a wrong type or an exception");
Assert(UpdateClientConfig.Read<DateTime>(() => "2026-01-01") == null, "Read: a text is not taken as a date");

// ---- AUOptions 7 (job set_au_options): only a server, only where nothing else controls it
FakeSource Server(int? build = 20348, params (string Name, object? Value)[] au)
{
    var source = new FakeSource { Registry = { [Os] = Vals(("CurrentBuild", build?.ToString())) } };
    if (au.Length > 0) source.Registry[Au] = Vals(au);
    return source;
}
AuOptionsResult Set(FakeSource source, bool? server = true, bool kept = true) => AuOptions.Apply(() => UpdateClientConfig.Build(source), server, (name, value) =>
{
    if (!kept) return;
    if (!source.Registry.ContainsKey(Au)) source.Registry[Au] = Vals();
    source.Registry[Au][name] = (int)value;
});
var none = Server();
var set = Set(none);
Assert(set is { Result: "set", Old: { AuOptions: null, NoAutoUpdate: null }, New.AuOptions: 7 } && set.Success && !none.Registry[Au].ContainsKey("NoAutoUpdate"), "AUOptions: nothing set - 7, nothing else is written");
var direct = Server(14393, ("AUOptions", 3), ("NoAutoUpdate", 1));
set = Set(direct);
Assert(set is { Result: "set", Old: { AuOptions: 3, NoAutoUpdate: 1 }, New: { AuOptions: 7, NoAutoUpdate: 0 } }, "AUOptions: 3 and off, set directly - 7 and on, the old values are kept in the answer");
Assert(set.ToJson() == "{\"result\":\"set\",\"reason\":null,\"origin\":\"unknown\",\"old\":{\"AUOptions\":3,\"NoAutoUpdate\":1},\"new\":{\"AUOptions\":7,\"NoAutoUpdate\":0}}", "AUOptions: the answer as the server reads it");
Assert(Set(Server(20348, ("AUOptions", 7), ("NoAutoUpdate", 0))).Result == "already", "AUOptions: 7 already - nothing is written");
var gpo = Server(20348, ("AUOptions", 4));
gpo.Domain = new[] { RegistryPol.Write(new[] { (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "AUOptions", 4, Dword(4)) }) };
Assert(Set(gpo) is { Result: "refused", Reason: "policy", Origin: "gpo" } && (int?)gpo.Registry[Au]["AUOptions"] == 4, "AUOptions: a domain Group Policy sets it - never changed");
var local7 = Server(20348, ("AUOptions", 3));
local7.Local = RegistryPol.Write(new[] { (@"Software\Policies\Microsoft\Windows\WindowsUpdate\AU", "AUOptions", 4, Dword(3)) });
Assert(Set(local7) is { Result: "refused", Origin: "localGpo" }, "AUOptions: the local Group Policy sets it - never changed");
var mdm = Server();
mdm.Registry[Mdm] = Vals(("AllowAutoUpdate", 1));
Assert(Set(mdm) is { Result: "refused", Origin: "mdm" }, "AUOptions: an MDM sets it - never changed");
var unreadable = Server(20348, ("AUOptions", 3));
unreadable.Domain = new[] { new byte[] { 1, 2, 3 } };
Assert(Set(unreadable) is { Result: "refused", Reason: "not_readable" } && (int?)unreadable.Registry[Au]["AUOptions"] == 3, "AUOptions: a policy file not readable - who controls it is not known, nothing is written");
Assert(Set(Server(), false).Reason == "not_a_server" && Set(Server(), null).Reason == "not_readable", "AUOptions: never on a client, nor when that is not known");
Assert(Set(Server(9600)).Reason == "os_too_old" && Set(Server(null)).Reason == "not_readable", "AUOptions: 7 exists from Windows Server 2016");
Assert(Set(Server(), true, kept: false) is { Result: "failed", Reason: "not_kept", Success: false }, "AUOptions: written but not there afterwards - failed, never 'set'");

Console.WriteLine(failures == 0 ? "All update client tests passed" : $"{failures} update client test(s) FAILED");
return failures == 0 ? 0 : 1;

static UpdatePolicyValue? P(UpdateClientInfo info, string key, string name) => info.Policies.SingleOrDefault(p => p.Key == key && p.Name == name);
static Dictionary<string, object?> Vals(params (string Name, object? Value)[] values) => values.ToDictionary(v => v.Name, v => v.Value, StringComparer.OrdinalIgnoreCase);
static WindowsServiceState Svc(string name, string state, string start) => new() { Name = name, Installed = true, State = state, StartType = start };
static bool Throws(Action a) { try { a(); return false; } catch (FormatException) { return true; } }

public class FakeSource : IUpdateClientSource
{
    public Dictionary<string, Dictionary<string, object?>> Registry { get; } = new(StringComparer.OrdinalIgnoreCase);
    public Dictionary<string, string[]> SubKeys { get; } = new(StringComparer.OrdinalIgnoreCase);
    public HashSet<string> Keys { get; } = new(StringComparer.OrdinalIgnoreCase);
    public HashSet<string> ThrowOn { get; } = new(StringComparer.OrdinalIgnoreCase);
    public byte[]? Local { get; set; }
    public byte[][]? Domain { get; set; }
    public Dictionary<string, object> Com { get; } = new();
    public HashSet<string> ThrowCom { get; } = new();
    public Dictionary<string, WindowsServiceState> Services { get; } = new(StringComparer.OrdinalIgnoreCase);
    public HashSet<string> ThrowService { get; } = new(StringComparer.OrdinalIgnoreCase);

    public IReadOnlyDictionary<string, object?>? RegistryValues(string path) =>
        ThrowOn.Contains(path) ? throw new UnauthorizedAccessException("denied") : Registry.TryGetValue(path, out var v) ? v : null;
    public IReadOnlyList<string> RegistrySubKeys(string path) => SubKeys.TryGetValue(path, out var v) ? v : Array.Empty<string>();
    public bool RegistryKeyExists(string path) => Keys.Contains(path) || Registry.ContainsKey(path);
    public byte[]? LocalPolicyFile() => Local;
    public IReadOnlyList<byte[]>? DomainPolicyFiles() => Domain;
    public object? CreateCom(string progId) =>
        ThrowCom.Contains(progId) ? throw new System.Runtime.InteropServices.COMException("class not registered") : Com.GetValueOrDefault(progId);
    public WindowsServiceState? Service(string name) =>
        ThrowService.Contains(name) ? throw new InvalidOperationException("no access") : Services.GetValueOrDefault(name);
}

public class FakeService
{
    public FakeService(string? name, string id, bool isDefault, bool managed, bool registered, string url)
    { Name = name; ServiceID = id; IsDefaultAUService = isDefault; managedValue = managed; IsRegisteredWithAU = registered; ServiceUrl = url; }
    private readonly bool managedValue;
    public bool ThrowManaged { get; set; }
    public string? Name { get; }
    public string ServiceID { get; }
    public bool IsDefaultAUService { get; }
    public bool IsManaged => ThrowManaged ? throw new System.Runtime.InteropServices.COMException("0x80240007") : managedValue;
    public bool IsRegisteredWithAU { get; }
    public string ServiceUrl { get; }
}

public class FakeServiceManager
{
    public FakeServiceManager(params FakeService[] services) => Services = services.ToList();
    public List<FakeService> Services { get; }
}

public class FakeAutoUpdate
{
    public FakeAutoUpdate(bool enabled, int level, DateTime? lastSearch, DateTime? lastInstall)
    { ServiceEnabled = enabled; Settings = new FakeSettings { NotificationLevel = level }; Results = new FakeResults(lastSearch, lastInstall); }
    public bool ServiceEnabled { get; }
    public FakeSettings Settings { get; }
    public FakeResults Results { get; }
}

public class FakeSettings { public int NotificationLevel { get; set; } }

public class FakeResults
{
    private readonly DateTime? search, install;
    public FakeResults(DateTime? search, DateTime? install) { this.search = search; this.install = install; }
    // a date that was never set: the real object throws or returns the COM zero date
    public DateTime LastSearchSuccessDate => search ?? throw new System.Runtime.InteropServices.COMException("not set");
    public DateTime LastInstallationSuccessDate => install ?? throw new System.Runtime.InteropServices.COMException("not set");
}
