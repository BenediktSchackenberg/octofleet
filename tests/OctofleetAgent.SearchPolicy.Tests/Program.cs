using OctofleetAgent.Service;

// The client's update policies decide the agent's own Windows Update searches (UpdateSearchPolicy).
// Windows applies them only to its own scans; before, the agent searched "IsInstalled=0 AND IsHidden=0"
// and listed (and could install) drivers on a node whose policy excludes them.
const string Wu = UpdateSearchPolicyValues.WindowsUpdateKey, Au = UpdateSearchPolicyValues.AuKey,
    Ds = UpdateSearchPolicyValues.DriverSearchingKey, Mdm = UpdateSearchPolicyValues.MdmUpdateKey,
    Conflict = UpdateSearchPolicyValues.MdmConflictKey;

UpdateSearchPlan Plan(params (string Key, string Name, object Value)[] values)
{
    var map = values.ToDictionary(v => (v.Key, v.Name), v => v.Value);
    return UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((k, n) => map.TryGetValue((k, n), out var v) ? v : null));
}
var wsus = new (string, string, object)[] { (Wu, "WUServer", "https://wsus.example.test:8531"), (Au, "UseWUServer", 1) };
(string, string, object)[] With(params (string, string, object)[] extra) => wsus.Concat(extra).ToArray();

// No policy: everything, the default server selection (as before)
var none = Plan();
Assert(none.Criteria == "IsInstalled=0 AND IsHidden=0", "no policy: drivers are searched as before");
Assert(!none.DriversExcluded && none.DriversExcludedBy.Count == 0, "no policy: nothing excluded");
Assert(!none.OnlineBlocked && !none.Blocked && none.ServerSelection == 0, "no policy: default server selection, not blocked");
Assert(none.Source == "windows_update" && none.Server == null, "no policy: Windows Update");
var noneWsus = Plan(wsus);
Assert(noneWsus.Source == "wsus" && noneWsus.Server == "https://wsus.example.test:8531" && noneWsus.ServerSelection == 0, "WSUS only: searched as before (default selection)");
Assert(Plan((Wu, "WUServer", "https://wsus.example.test"), (Au, "UseWUServer", 0)).Source == "windows_update", "WUServer without UseWUServer = 1 is no WSUS");

// 1. Do not include drivers with Windows Updates - Group Policy
var gpo = Plan((Wu, "ExcludeWUDriversInQualityUpdate", 1));
Assert(gpo.Criteria == "IsInstalled=0 AND IsHidden=0 AND Type='Software'", "ExcludeWUDriversInQualityUpdate=1 (GPO): software only");
Assert(gpo.DriversExcluded && gpo.DriversExcludedBy.Single() == new DriverExclusion("excludeWuDriversInQualityUpdate", "gpo"), "GPO: reported with its origin");
Assert(!gpo.OnlineBlocked && !gpo.Blocked, "excluding drivers blocks nothing else");
Assert(!Plan((Wu, "ExcludeWUDriversInQualityUpdate", 0)).DriversExcluded, "ExcludeWUDriversInQualityUpdate=0 excludes nothing");
// ... Intune/MDM
var mdm = Plan((Mdm, "ExcludeWUDriversInQualityUpdate", 1));
Assert(mdm.DriversExcluded && mdm.DriversExcludedBy.Single() == new DriverExclusion("excludeWuDriversInQualityUpdate", "mdm"), "MDM ExcludeWUDriversInQualityUpdate=1: excluded, origin mdm");
// GPO vs MDM: Group Policy wins unless MDMWinsOverGP
Assert(!Plan((Wu, "ExcludeWUDriversInQualityUpdate", 0), (Mdm, "ExcludeWUDriversInQualityUpdate", 1)).DriversExcluded, "GPO 0 wins over MDM 1 by default");
Assert(Plan((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Mdm, "ExcludeWUDriversInQualityUpdate", 0)).DriversExcludedBy.Single().Origin == "gpo", "GPO 1 wins over MDM 0 by default");
var mdmWins = Plan((Wu, "ExcludeWUDriversInQualityUpdate", 0), (Mdm, "ExcludeWUDriversInQualityUpdate", 1), (Conflict, "MDMWinsOverGP", 1));
Assert(mdmWins.DriversExcluded && mdmWins.DriversExcludedBy.Single().Origin == "mdm", "MDMWinsOverGP: MDM 1 wins over GPO 0");
Assert(!Plan((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Mdm, "ExcludeWUDriversInQualityUpdate", 0), (Conflict, "MDMWinsOverGP", 1)).DriversExcluded, "MDMWinsOverGP: MDM 0 wins over GPO 1");
Assert(Plan((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Conflict, "MDMWinsOverGP", 1)).DriversExcludedBy.Single().Origin == "gpo", "MDMWinsOverGP without an MDM value: the GPO value applies");
Assert(Plan((Wu, "ExcludeWUDriversInQualityUpdate", "1")).DriversExcluded, "a value stored as text counts");

// 2. Turn off Windows Update device driver searching, and the driver search order
var dontSearch = Plan((Ds, "DontSearchWindowsUpdate", 1));
Assert(dontSearch.DriversExcluded && dontSearch.Criteria.EndsWith("Type='Software'") && dontSearch.DriversExcludedBy.Single().Policy == "dontSearchWindowsUpdate", "DontSearchWindowsUpdate=1: no drivers");
Assert(!Plan((Ds, "DontSearchWindowsUpdate", 0)).DriversExcluded, "DontSearchWindowsUpdate=0 excludes nothing");
Assert(Plan((Ds, "SearchOrderConfig", 0)).DriversExcludedBy.Single().Policy == "searchOrderConfig", "SearchOrderConfig=0 (do not search Windows Update): no drivers");
Assert(!Plan((Ds, "SearchOrderConfig", 1)).DriversExcluded && !Plan((Ds, "SearchOrderConfig", 2)).DriversExcluded, "SearchOrderConfig 1/2 allow Windows Update");

// 3. Turn off access to all Windows Update features
var blocked = Plan((Wu, "DisableWindowsUpdateAccess", 1));
Assert(blocked.OnlineBlocked && blocked.Blocked, "DisableWindowsUpdateAccess without WSUS: no search at all");
Assert(UpdateSearchPlan.BlockedError.StartsWith("Blocked by policy"), "the blocked search says so");
var pinned = Plan(With((Wu, "DisableWindowsUpdateAccess", 1)));
Assert(pinned.OnlineBlocked && !pinned.Blocked, "DisableWindowsUpdateAccess with WSUS: searched");
Assert(pinned.ServerSelection == UpdateSearchPolicy.SsManagedServer && pinned.Source == "wsus", "... against WSUS only (ssManagedServer), never online");
Assert(pinned.Criteria == UpdateSearchPolicy.AllUpdates, "... drivers stay unless a driver policy excludes them");
Assert(Plan((Wu, "DisableWindowsUpdateAccess", 1), (Wu, "WUServer", "https://wsus.example.test")).Blocked, "WUServer without UseWUServer: still blocked");
Assert(!Plan((Wu, "DisableWindowsUpdateAccess", 0)).OnlineBlocked, "DisableWindowsUpdateAccess=0 blocks nothing");

// The user's node: all three, with WSUS
var all = Plan(With((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Ds, "DontSearchWindowsUpdate", 1), (Wu, "DisableWindowsUpdateAccess", 1)));
Assert(all.Criteria == UpdateSearchPolicy.SoftwareOnly && all.ServerSelection == 1 && !all.Blocked, "all three with WSUS: software only, WSUS only");
Assert(all.DriversExcludedBy.Select(e => e.Policy).SequenceEqual(new[] { "excludeWuDriversInQualityUpdate", "dontSearchWindowsUpdate" }), "both driver policies are named");
Assert(Plan((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Wu, "DisableWindowsUpdateAccess", 1)).Blocked, "all without WSUS: blocked");

// "Include drivers this time" (a manual search on one node, and the installation of what it found)
UpdateSearchPlan Manual(params (string Key, string Name, object Value)[] values)
{
    var map = values.ToDictionary(v => (v.Key, v.Name), v => v.Value);
    return UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((k, n) => map.TryGetValue((k, n), out var v) ? v : null), includeDriversThisTime: true);
}
foreach (var (key, name, value, policy) in new[] {
    (Wu, "ExcludeWUDriversInQualityUpdate", (object)1, "excludeWuDriversInQualityUpdate"),
    (Mdm, "ExcludeWUDriversInQualityUpdate", (object)1, "excludeWuDriversInQualityUpdate"),
    (Ds, "DontSearchWindowsUpdate", (object)1, "dontSearchWindowsUpdate"),
    (Ds, "SearchOrderConfig", (object)0, "searchOrderConfig") })
{
    var m = Manual((key, name, value));
    Assert(m.Criteria == UpdateSearchPolicy.AllUpdates && !m.DriversExcluded && m.DriversIncludedThisTime, $"manual with drivers overrides {name} ({key.Split('\\')[^1]})");
    Assert(m.DriversExcludedBy.Single().Policy == policy, $"... and still names {policy} as the policy it overrode");
}
var manualNone = Manual();
Assert(manualNone.Criteria == UpdateSearchPolicy.AllUpdates && manualNone.DriversIncludedThisTime, "manual with drivers without a policy: everything (the server's setting is what it overrides)");
var manualPinned = Manual(With((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Wu, "DisableWindowsUpdateAccess", 1)));
Assert(manualPinned.Criteria == UpdateSearchPolicy.AllUpdates && manualPinned.ServerSelection == UpdateSearchPolicy.SsManagedServer && !manualPinned.Blocked,
    "manual with drivers and online blocked with WSUS: drivers from WSUS only, never online");
var manualBlocked = Manual((Wu, "ExcludeWUDriversInQualityUpdate", 1), (Wu, "DisableWindowsUpdateAccess", 1));
Assert(manualBlocked.Blocked && manualBlocked.OnlineBlocked, "manual with drivers never overrides a blocked online access without WSUS");
Assert(Manual((Wu, "DisableWindowsUpdateAccess", 1)).Blocked, "manual with drivers alone: still blocked without WSUS");

// Installing what such a search found: a driver only by its exact, chosen update ID
var chosen = new[] { "6F1C2E4A-1111-4222-8333-944455556666" };
Assert(UpdateSearchPolicy.MayInstall(manualNone, UpdateSearchPolicy.DriverType, "6f1c2e4a-1111-4222-8333-944455556666", chosen), "the chosen driver is installed (ID case-insensitive)");
Assert(!UpdateSearchPolicy.MayInstall(manualNone, UpdateSearchPolicy.DriverType, "6f1c2e4a-9999-4222-8333-944455556666", chosen), "a driver with the same 8-character key but another ID is not");
Assert(!UpdateSearchPolicy.MayInstall(manualNone, UpdateSearchPolicy.DriverType, null, chosen), "a driver without a readable ID is not");
Assert(UpdateSearchPolicy.MayInstall(manualNone, 1, null, chosen), "software updates are matched by their KB as before");
Assert(UpdateSearchPolicy.MayInstall(none, UpdateSearchPolicy.DriverType, "x", Array.Empty<string>()), "without 'this time' drivers install as before (policy allows them)");

// Unreadable values count as not set; the reader never throws
// The agent's log line: the values as read, and values that are there but not usable
var logged = UpdateSearchPolicyValues.Read((k, n) => (k, n) switch
{
    (Wu, "ExcludeWUDriversInQualityUpdate") => 1,
    (Ds, "DontSearchWindowsUpdate") => 1,
    (Ds, "SearchOrderConfig") => new byte[] { 0 },
    _ => null,
});
Assert(logged.Describe().Contains("GP 1") && logged.Describe().Contains("DontSearchWindowsUpdate 1"), "log: values as read");
Assert(logged.Describe().Contains("not usable: SearchOrderConfig: Byte[]"), "log: a value of another type is named, not dropped silently");
Assert(UpdateSearchPolicy.Decide(logged).DriversExcludedBy.Select(e => e.Policy).SequenceEqual(new[] { "excludeWuDriversInQualityUpdate", "dontSearchWindowsUpdate" }),
       "both GP exclusions are reported (the user's PC reported only the first)");
var unreadable = UpdateSearchPolicyValues.Read((k, n) => n == "DontSearchWindowsUpdate" ? throw new System.Security.SecurityException("denied") : null);
Assert(unreadable.Describe().Contains("DontSearchWindowsUpdate: SecurityException denied"), "log: a read error is named");
Assert(UpdateSearchPolicyValues.Read((k, n) => n == "DontSearchWindowsUpdate" ? (object)1u : null).DontSearchWindowsUpdate == 1, "a uint value counts");

var broken = UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((_, _) => throw new UnauthorizedAccessException()));
Assert(broken.Criteria == UpdateSearchPolicy.AllUpdates && !broken.Blocked, "unreadable registry: as without policy");
Assert(!Plan((Wu, "ExcludeWUDriversInQualityUpdate", new byte[] { 1 })).DriversExcluded, "a binary value is not a number");

Console.WriteLine(failures == 0 ? $"ALL {passes} PASSED" : $"{failures} FAILED, {passes} passed");
return failures == 0 ? 0 : 1;

partial class Program
{
    static int passes, failures;
    static void Assert(bool condition, string what)
    {
        if (condition) { passes++; Console.WriteLine($"PASS {what}"); }
        else { failures++; Console.WriteLine($"FAIL {what}"); }
    }
}
