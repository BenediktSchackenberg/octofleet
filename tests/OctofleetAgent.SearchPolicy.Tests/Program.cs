using System.Runtime.InteropServices;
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
var wsus = new (string, string, object)[] { (Wu, "WUServer", "https://wsus.example.com:8531"), (Au, "UseWUServer", 1) };
(string, string, object)[] With(params (string, string, object)[] extra) => wsus.Concat(extra).ToArray();

// No policy: everything, the default server selection (as before)
var none = Plan();
Assert(none.Criteria == "IsInstalled=0 AND IsHidden=0", "no policy: drivers are searched as before");
Assert(!none.DriversExcluded && none.DriversExcludedBy.Count == 0, "no policy: nothing excluded");
Assert(!none.OnlineBlocked && !none.Blocked && none.ServerSelection == 0, "no policy: default server selection, not blocked");
Assert(none.Source == "windows_update" && none.Server == null, "no policy: Windows Update");
var noneWsus = Plan(wsus);
Assert(noneWsus.Source == "wsus" && noneWsus.Server == "https://wsus.example.com:8531" && noneWsus.ServerSelection == 0, "WSUS only: searched as before (default selection)");
Assert(Plan((Wu, "WUServer", "https://wsus.example.com"), (Au, "UseWUServer", 0)).Source == "windows_update", "WUServer without UseWUServer = 1 is no WSUS");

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
Assert(Plan((Wu, "DisableWindowsUpdateAccess", 1), (Wu, "WUServer", "https://wsus.example.com")).Blocked, "WUServer without UseWUServer: still blocked");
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

// "Search anyway (ignores the policy, this time)": a manual search may ignore "Turn off access to all Windows
// Update features" (Windows itself still searches under it); every other search keeps the block
UpdateSearchPlan Anyway(bool drivers, params (string Key, string Name, object Value)[] values)
{
    var map = values.ToDictionary(v => (v.Key, v.Name), v => v.Value);
    return UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((k, n) => map.TryGetValue((k, n), out var v) ? v : null),
        includeDriversThisTime: drivers, ignoreAccessPolicy: true);
}
var byDefault = Plan((Wu, "DisableWindowsUpdateAccess", 1));
Assert(byDefault.Blocked && !byDefault.AccessPolicyOverridden, "access policy: blocked by default (no flag), not overridden");
var anyway = Anyway(false, (Wu, "DisableWindowsUpdateAccess", 1), (Au, "NoAutoUpdate", 1));
Assert(!anyway.Blocked && !anyway.OnlineBlocked && anyway.AccessPolicyOverridden, "search anyway: not blocked, and it says the policy was overridden");
Assert(anyway.ServerSelection == UpdateSearchPolicy.SsDefault && anyway.Source == "windows_update" && anyway.Criteria == UpdateSearchPolicy.AllUpdates,
    "search anyway: searched as without the policy (default selection, Windows Update)");
var anywayDrivers = Anyway(true, (Wu, "DisableWindowsUpdateAccess", 1), (Wu, "ExcludeWUDriversInQualityUpdate", 1));
Assert(!anywayDrivers.Blocked && anywayDrivers.Criteria == UpdateSearchPolicy.AllUpdates && anywayDrivers.DriversIncludedThisTime,
    "search anyway with 'Include drivers this time': drivers too, past the driver policy");
var anywayNoDrivers = Anyway(false, (Wu, "DisableWindowsUpdateAccess", 1), (Wu, "ExcludeWUDriversInQualityUpdate", 1));
Assert(anywayNoDrivers.Criteria == UpdateSearchPolicy.SoftwareOnly && anywayNoDrivers.DriversExcluded, "search anyway without drivers: a driver policy still applies");
var anywayWsus = Anyway(false, With((Wu, "DisableWindowsUpdateAccess", 1)));
Assert(!anywayWsus.OnlineBlocked && anywayWsus.ServerSelection == UpdateSearchPolicy.SsDefault && anywayWsus.Source == "wsus" && anywayWsus.AccessPolicyOverridden,
    "search anyway with WSUS: not pinned to WSUS (as without the policy)");
var anywayNoPolicy = Anyway(false, wsus);
Assert(!anywayNoPolicy.AccessPolicyOverridden && anywayNoPolicy.ServerSelection == 0 && anywayNoPolicy.Source == "wsus", "search anyway without the policy: nothing overridden, WSUS as before");
var pinnedStill = Plan(With((Wu, "DisableWindowsUpdateAccess", 1)));
Assert(pinnedStill.OnlineBlocked && pinnedStill.ServerSelection == UpdateSearchPolicy.SsManagedServer && !pinnedStill.AccessPolicyOverridden, "WSUS with the policy, no flag: pinned to WSUS as before");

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

// --- "Also search Microsoft Update (ignores WSUS)": the comparison search (MicrosoftUpdateComparison) ---
// The search runs only when asked: the policy decision alone never plans it, and a node that is no WSUS
// client or whose policy keeps it off Microsoft Update is refused before anything is searched
Assert(MicrosoftUpdateComparison.NotAllowed(Plan(wsus)) == null, "compare: allowed on a WSUS node without blocking policies");
Assert(MicrosoftUpdateComparison.NotAllowed(Plan())?.Reason == "not_wsus", "compare: not on a node without WSUS (its normal search asks Microsoft already)");
var blockedAccess = MicrosoftUpdateComparison.NotAllowed(Plan(With((Wu, "DisableWindowsUpdateAccess", 1))));
Assert(blockedAccess?.Reason == "blocked_by_policy" && blockedAccess.Error!.Contains("Turn off access to all Windows Update features"), "compare: DisableWindowsUpdateAccess refuses it with the policy's name");
var blockedInternet = MicrosoftUpdateComparison.NotAllowed(Plan(With((Wu, "DoNotConnectToWindowsUpdateInternetLocations", 1))));
Assert(blockedInternet?.Reason == "blocked_by_policy" && blockedInternet.Error!.Contains("Do not connect to any Windows Update Internet locations"), "compare: DoNotConnectToWindowsUpdateInternetLocations refuses it");
Assert(MicrosoftUpdateComparison.NotAllowed(Plan(With((Wu, "DoNotConnectToWindowsUpdateInternetLocations", 0)))) == null, "compare: the policy set to 0 does not");
Assert(MicrosoftUpdateComparison.NotAllowed(Anyway(false, With((Wu, "DisableWindowsUpdateAccess", 1)))) == null, "compare: allowed when the search ignores the access policy this time");
Assert(MicrosoftUpdateComparison.NotAllowed(Anyway(false, With((Wu, "DisableWindowsUpdateAccess", 1), (Wu, "DoNotConnectToWindowsUpdateInternetLocations", 1))))?.Reason == "blocked_by_policy",
    "compare: 'Search anyway' does not override 'Do not connect to any Windows Update Internet locations'");
Assert(Plan(wsus).ServerSelection == UpdateSearchPolicy.SsDefault, "compare: the normal search's selection is unchanged");

// It uses ssOthers + the Microsoft Update service ID with the normal search's criteria
var registered = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId.ToUpperInvariant());
var session = new FakeSession(new FakeSearchResult(2, new FakeMuUpdate("2026-12 Cumulative Update for Windows 11 Version 25H2 for x64-based Systems (KB5135566)", "aaaa1111-0000-4000-8000-000000000001", new DateTime(2026, 12, 8)),
    new FakeMuUpdate(".NET Framework 4.8.1 update (KB5135001)", "aaaa1111-0000-4000-8000-000000000002", null)));
var found = MicrosoftUpdateComparison.Search(session, registered, Plan(wsus));
Assert(session.Searcher.ServerSelection == 3 && session.Searcher.ServiceID == "7971f918-a847-4430-9279-4a52d1efe18d", "compare: ServerSelection ssOthers (3) with the Microsoft Update service ID");
Assert(session.Searcher.Criteria == UpdateSearchPolicy.SoftwareOnly, "compare: software not installed and not hidden - no drivers unless asked for this time");
Assert(found.Status == "succeeded" && found.Reason == null && found.Patches.Count == 2, "compare: its updates are read");
Assert(found.Patches[0].KbId == "KB5135566" && found.Patches[0].ReleaseDate == "2026-12-08" && found.Patches[1].ReleaseDate == null, "compare: KB and release date (LastDeploymentChangeTime) as the list shows them");
Assert(!found.ServiceRegistered && registered.Added.Count == 0 && registered.Removed.Count == 0, "compare: a registered service (ID case-insensitive) is used as it is");

// Drivers: only with "Include drivers this time" (it overrides a driver policy as for the normal search)
var driversOff = new FakeSession(new FakeSearchResult(2));
MicrosoftUpdateComparison.Search(driversOff, registered, Plan(With((Wu, "ExcludeWUDriversInQualityUpdate", 1))));
Assert(driversOff.Searcher.Criteria == UpdateSearchPolicy.SoftwareOnly, "compare: drivers excluded by policy -> software only");
var driversAllowed = new FakeSession(new FakeSearchResult(2));
MicrosoftUpdateComparison.Search(driversAllowed, registered, Plan(wsus));
Assert(driversAllowed.Searcher.Criteria == UpdateSearchPolicy.SoftwareOnly, "compare: no driver policy, not asked for drivers -> software only");
var driversAsked = new FakeSession(new FakeSearchResult(2));
MicrosoftUpdateComparison.Search(driversAsked, registered, UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((k, n) =>
    (k, n) switch { (Wu, "WUServer") => "https://wsus.example.com:8531", (Au, "UseWUServer") => 1, _ => null }), includeDriversThisTime: true));
Assert(driversAsked.Searcher.Criteria == UpdateSearchPolicy.AllUpdates, "compare: 'Include drivers this time' without a policy -> drivers too");
var driversThisTime = new FakeSession(new FakeSearchResult(2));
MicrosoftUpdateComparison.Search(driversThisTime, registered, UpdateSearchPolicy.Decide(UpdateSearchPolicyValues.Read((k, n) =>
    (k, n) switch { (Wu, "ExcludeWUDriversInQualityUpdate") => 1, (Wu, "WUServer") => "https://wsus.example.com:8531", (Au, "UseWUServer") => 1, _ => null }), includeDriversThisTime: true));
Assert(driversThisTime.Searcher.Criteria == UpdateSearchPolicy.AllUpdates, "compare: 'Include drivers this time' includes them here too");
// Drivers from Microsoft Update: a WSUS node rarely gets any from WSUS - the comparison reports them as drivers
var driverSession = new FakeSession(new FakeSearchResult(2,
    new FakeMuDriver("Intel - Display - 31.0.101.5590", "bbbb2222-0000-4000-8000-000000000001", "Display", "Intel(R) UHD Graphics"),
    new FakeMuUpdate("2026-12 Cumulative Update (KB5135566)", "aaaa1111-0000-4000-8000-000000000001", new DateTime(2026, 12, 8))));
var withDrivers = MicrosoftUpdateComparison.Search(driverSession, registered, Anyway(true, With((Wu, "ExcludeWUDriversInQualityUpdate", 1))));
Assert(driverSession.Searcher.Criteria == UpdateSearchPolicy.AllUpdates && withDrivers.Patches.Count == 2, "compare with drivers: drivers are searched and read");
var drv = withDrivers.Patches.Single(p => p.Driver != null);
Assert(drv.Category == "driver" && drv.Driver!.Class == "Display" && drv.Driver.Model == "Intel(R) UHD Graphics" && drv.KbId.StartsWith("UPDATE-"),
    "compare with drivers: the driver keeps its class and model (listed as type Driver)");
var driverPayload = System.Text.Json.JsonSerializer.Serialize(MicrosoftUpdateComparison.ToPayload(withDrivers));
Assert(driverPayload.Contains("\"category\":\"driver\"") && driverPayload.Contains("\"class\":\"Display\""), "compare with drivers: reported with category and class");
var noDriverSession = new FakeSession(new FakeSearchResult(2));
MicrosoftUpdateComparison.Search(noDriverSession, registered, Plan(With((Wu, "ExcludeWUDriversInQualityUpdate", 1))));
Assert(noDriverSession.Searcher.Criteria == UpdateSearchPolicy.SoftwareOnly, "compare without 'Include drivers this time': the driver policy is respected");

// The service is registered when missing - for the API only, not with Automatic Updates - and removed again
var missing = new FakeServiceManager("9482f4b4-e343-43b6-b170-9a65bc822c77");
var withRegistration = MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), missing, Plan(wsus));
Assert(missing.Added.SequenceEqual(new[] { ("7971f918-a847-4430-9279-4a52d1efe18d", 2) }), "compare: a missing service is registered (AddService2, asfAllowOnlineRegistration only - not with AU)");
Assert(withRegistration.ServiceRegistered && withRegistration.Status == "succeeded", "compare: the outcome says it was registered");
Assert(missing.Removed.SequenceEqual(new[] { "7971f918-a847-4430-9279-4a52d1efe18d" }), "compare: and removed again afterwards (the node stays as it was)");
var denied = new FakeServiceManager() { AddError = new COMException("Access is denied.", unchecked((int)0x80070005)) };
var deniedSession = new FakeSession(new FakeSearchResult(2));
var refusedRegistration = MicrosoftUpdateComparison.Search(deniedSession, denied, Plan(wsus));
Assert(refusedRegistration.Status == "failed" && refusedRegistration.Reason == "registration_failed" && refusedRegistration.Error!.Contains("0x80070005"), "compare: a denied registration fails with a reason");
Assert(deniedSession.Searcher.Criteria == null && denied.Removed.Count == 0, "compare: then nothing is searched and nothing removed");
var removedAfterFailure = new FakeServiceManager();
MicrosoftUpdateComparison.Search(new FakeSession(new COMException("no route", unchecked((int)0x8024402C))), removedAfterFailure, Plan(wsus));
Assert(removedAfterFailure.Removed.Count == 1, "compare: a service registered for a search that failed is removed too");

// Its failure is reported with a plain reason (the normal result is reported apart and stays as it is)
var offline = MicrosoftUpdateComparison.Search(new FakeSession(new COMException("The server name could not be resolved", unchecked((int)0x8024402C))), registered, Plan(wsus));
Assert(offline.Status == "failed" && offline.Reason == "no_connection" && offline.Error == "0x8024402C: The server name could not be resolved" && offline.Patches.Count == 0, "compare: no internet -> failed, no_connection, the HRESULT kept");
Assert(MicrosoftUpdateComparison.Search(new FakeSession(new COMException("proxy", unchecked((int)0x8024401B))), registered, Plan(wsus)).Reason == "proxy", "compare: proxy authentication -> proxy");
Assert(MicrosoftUpdateComparison.Search(new FakeSession(new COMException("disabled", unchecked((int)0x8024002E))), registered, Plan(wsus)).Reason == "blocked_by_policy", "compare: WU_E_WU_DISABLED -> blocked_by_policy");
Assert(MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(4)), registered, Plan(wsus)) is { Status: "failed", Reason: "error" } r4 && r4.Error!.Contains("result code 4"), "compare: result code 4 -> failed");
Assert(MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(3)), registered, Plan(wsus)).Status == "partial", "compare: result code 3 -> partial");
Assert(MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), null, Plan(wsus)).Reason == "registration_failed", "compare: without a service manager the missing service cannot be registered");

// The job's time limit: what is left after the normal search, less the upload, at most 20 minutes
Assert(MicrosoftUpdateComparison.Budget(TimeSpan.FromSeconds(2700), TimeSpan.FromSeconds(300)) == TimeSpan.FromMinutes(20), "budget: capped at 20 min");
Assert(MicrosoftUpdateComparison.Budget(TimeSpan.FromSeconds(1500), TimeSpan.FromSeconds(1000)) == TimeSpan.FromSeconds(440), "budget: the rest of the job's limit less 60 s for the upload");
Assert(MicrosoftUpdateComparison.Budget(TimeSpan.FromSeconds(1500), TimeSpan.FromSeconds(1400)) == TimeSpan.Zero, "budget: under a minute left -> none");
Assert(MicrosoftUpdateComparison.Budget(null, TimeSpan.FromSeconds(400)) == TimeSpan.FromSeconds(1040), "budget: without a job timeout, the page's 1500 s");
var notStarted = false;
var noTime = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => { notStarted = true; return new ComparisonOutcome(); }, TimeSpan.Zero, CancellationToken.None).GetAwaiter().GetResult();
Assert(!notStarted && noTime.Status == "failed" && noTime.Reason == "time_limit", "time limit: no time left -> not started, failed with time_limit");
var release = new ManualResetEventSlim(false);
var clock = System.Diagnostics.Stopwatch.StartNew();
var hanging = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => { release.Wait(10_000); return new ComparisonOutcome { Status = "succeeded" }; },
    TimeSpan.FromMilliseconds(300), CancellationToken.None).GetAwaiter().GetResult();
Assert(hanging.Status == "failed" && hanging.Reason == "time_limit" && clock.Elapsed < TimeSpan.FromSeconds(5), "time limit: a search that hangs is reported failed at the limit, not waited for");
release.Set();
WaitFree();
var quick = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => new ComparisonOutcome { Status = "succeeded" }, TimeSpan.FromSeconds(5), CancellationToken.None).GetAwaiter().GetResult();
Assert(quick.Status == "succeeded" && quick.DurationSeconds < 5, "time limit: a search within it is kept, with its duration");
var throwing = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => throw new COMException("timeout", unchecked((int)0x80072EE2)), TimeSpan.FromSeconds(5), CancellationToken.None).GetAwaiter().GetResult();
Assert(throwing.Status == "failed" && throwing.Reason == "no_connection", "time limit: an exception becomes a failed outcome with its reason");

// The report: a block apart from the list (an older server ignores it)
var payload = System.Text.Json.JsonSerializer.Serialize(MicrosoftUpdateComparison.ToPayload(found));
Assert(payload.Contains("\"status\":\"succeeded\"") && payload.Contains("\"kb_id\":\"KB5135566\"") && payload.Contains("\"release_date\":\"2026-12-08\""), "report: status and updates with KB and release date");

// --- "Install from Microsoft Update": updates picked from the comparison, installed by update ID (MicrosoftUpdateInstall) ---
Assert(MicrosoftUpdateInstall.Requested("microsoft_update") && MicrosoftUpdateInstall.Requested(" Microsoft_Update "), "install: source microsoft_update is asked for");
Assert(!MicrosoftUpdateInstall.Requested(null) && !MicrosoftUpdateInstall.Requested("wsus") && !MicrosoftUpdateInstall.Requested(""), "install: no source / another source is the normal installation");
Assert(MicrosoftUpdateInstall.NotAllowed(Plan(wsus)) == null, "install: allowed on a WSUS node");
Assert(MicrosoftUpdateInstall.NotAllowed(Plan()) == MicrosoftUpdateInstall.NotWsus, "install: not on a node without WSUS (its normal list has the update)");
Assert(MicrosoftUpdateInstall.NotAllowed(Plan(With((Wu, "DisableWindowsUpdateAccess", 1))))!.Contains("Turn off access to all Windows Update features"), "install: the access policy refuses it without the override");
Assert(MicrosoftUpdateInstall.NotAllowed(Anyway(false, With((Wu, "DisableWindowsUpdateAccess", 1)))) == null, "install: ignore_access_policy (the comparison was made with Search anyway) allows it");
Assert(MicrosoftUpdateInstall.NotAllowed(Anyway(false, With((Wu, "DisableWindowsUpdateAccess", 1), (Wu, "DoNotConnectToWindowsUpdateInternetLocations", 1))))!.Contains("Do not connect"),
    "install: never past 'Do not connect to any Windows Update Internet locations'");

var exchangeSu = new FakeMuUpdate("Security Update for Exchange Server Subscription Edition (KB5133455)", "cccc2222-0000-4000-8000-000000000001", new DateTime(2026, 12, 8));
var monthlySu = new FakeMuUpdate("2026-12 Security Update for Microsoft server operating system version 24H2 for x64-based Systems (KB5134635)", "CCCC2222-0000-4000-8000-000000000002", new DateTime(2026, 12, 8));
var sameKbOtherId = new FakeMuUpdate("Another package (KB5133455)", "cccc2222-0000-4000-8000-0000000000ff", null);
var muDriver = new FakeMuDriver("Intel - Display - 31.0.101.5000", "dddd3333-0000-4000-8000-000000000001", "Display", "Intel(R) UHD Graphics");
var muFound = new object[] { sameKbOtherId, exchangeSu, monthlySu, muDriver };
var picked = MicrosoftUpdateInstall.Select(muFound, new[] { "KB5133455", "KB5134635" },
    new Dictionary<string, string> { ["KB5133455"] = "cccc2222-0000-4000-8000-000000000001", ["KB5134635"] = "cccc2222-0000-4000-8000-000000000002" }, Plan(wsus));
Assert(picked.Picked.Select(p => p.Key).SequenceEqual(new[] { "KB5133455", "KB5134635" }) && picked.NotOffered.Count == 0 && picked.WithoutId.Count == 0, "install: both picks found, in the requested order");
Assert(ReferenceEquals(picked.Picked[0].Update, exchangeSu), "install: selected by update ID, not by KB (another update with the same KB is not taken)");
Assert(ReferenceEquals(picked.Picked[1].Update, monthlySu) && picked.Picked[1].UpdateId == "cccc2222-0000-4000-8000-000000000002", "install: update IDs compared case-insensitively");
Assert(picked.Picked[0].Title!.Contains("Exchange"), "install: the title is kept for the result");
var gone = MicrosoftUpdateInstall.Select(muFound, new[] { "KB5133455", "KB5999999" },
    new Dictionary<string, string> { ["KB5133455"] = "cccc2222-0000-4000-8000-000000000001", ["KB5999999"] = "eeee0000-0000-4000-8000-000000000009" }, Plan(wsus));
Assert(gone.Picked.Count == 1 && gone.NotOffered.SequenceEqual(new[] { "KB5999999" }), "install: an ID Microsoft Update no longer offers is not offered (never matched by KB)");
var noId = MicrosoftUpdateInstall.Select(muFound, new[] { "KB5133455" }, new Dictionary<string, string>(), Plan(wsus));
Assert(noId.Picked.Count == 0 && noId.WithoutId.SequenceEqual(new[] { "KB5133455" }), "install: a key without an update ID is never installed by its KB");
Assert(MicrosoftUpdateInstall.NoLongerOffered == "no longer offered by Microsoft Update", "install: the reason says Microsoft Update no longer offers it");
var driverPick = MicrosoftUpdateInstall.Select(muFound, new[] { "UPDATE-dddd3333" },
    new Dictionary<string, string> { ["UPDATE-dddd3333"] = "dddd3333-0000-4000-8000-000000000001" }, Anyway(true, With((Wu, "ExcludeWUDriversInQualityUpdate", 1))));
Assert(driverPick.Picked.Count == 1 && ReferenceEquals(driverPick.Picked[0].Update, muDriver), "install: a driver picked by its update ID (include_drivers) is installed");
var muSession = new FakeSession(new FakeSearchResult(2, exchangeSu, monthlySu));
var (muSearcher, muUpdates, muCode) = MicrosoftUpdateInstall.Search(muSession, Plan(wsus));
Assert(muSession.Searcher.ServerSelection == 3 && muSession.Searcher.ServiceID == MicrosoftUpdateComparison.MicrosoftUpdateServiceId, "install: searched against Microsoft Update (ssOthers + its service ID)");
Assert(muSession.Searcher.Criteria == UpdateSearchPolicy.SoftwareOnly && muUpdates.Count == 2 && muCode == 2 && ReferenceEquals(muSearcher, muSession.Searcher), "install: the comparison's criteria, its updates and result code");
var muDriverSession = new FakeSession(new FakeSearchResult(2));
MicrosoftUpdateInstall.Search(muDriverSession, Anyway(true, With((Wu, "ExcludeWUDriversInQualityUpdate", 1))));
Assert(muDriverSession.Searcher.Criteria == UpdateSearchPolicy.AllUpdates, "install: drivers searched when the job asks for them");
// the service is registered for the API only when missing, and removed again (nothing persistent)
var missingMu = new FakeServiceManager();
Assert(MicrosoftUpdateComparison.Register(missingMu, out var registeredForInstall) == null && registeredForInstall
    && missingMu.Added.Single() == (MicrosoftUpdateComparison.MicrosoftUpdateServiceId, 2), "install: a missing service is registered without Automatic Updates (flag 2)");
MicrosoftUpdateComparison.Unregister(missingMu, registeredForInstall);
Assert(missingMu.Removed.Single() == MicrosoftUpdateComparison.MicrosoftUpdateServiceId, "install: ... and removed again afterwards");
var presentMu = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId);
Assert(MicrosoftUpdateComparison.Register(presentMu, out var notRegistered) == null && !notRegistered && presentMu.Added.Count == 0, "install: a registered service is used as it is");
MicrosoftUpdateComparison.Unregister(presentMu, notRegistered);
Assert(presentMu.Removed.Count == 0, "install: ... and never removed");

// --- One Microsoft Update search at a time (MicrosoftUpdateGuard): a search past its time limit keeps running ---
var markerDir = Path.Combine(Path.GetTempPath(), $"octofleet-mu-{Guid.NewGuid():N}");
MicrosoftUpdateMarker.FilePath = MicrosoftUpdateMarker.PathIn(markerDir);
var slowManager = new FakeServiceManager();
var slowGate = new ManualResetEventSlim(false);
var slowSession = new FakeSession(new FakeSearchResult(2)) { Searcher = { Gate = slowGate } };
var slow = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => MicrosoftUpdateComparison.Search(slowSession, slowManager, Plan(wsus)),
    TimeSpan.FromMilliseconds(200), CancellationToken.None).GetAwaiter().GetResult();
Assert(slow.Status == "failed" && slow.Reason == "time_limit", "one at a time: a search that outlives its budget -> time_limit");
Assert(slowManager.Added.Count == 1 && slowManager.Removed.Count == 0 && MicrosoftUpdateGuard.BackgroundSearchRunning,
    "one at a time: it registered the service and still runs in the background (not removed yet)");
Assert(MicrosoftUpdateMarker.Exists, "marker: written before the registration, kept while the search runs");
var secondStarted = false;
var clock2 = System.Diagnostics.Stopwatch.StartNew();
var second = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => { secondStarted = true; return new ComparisonOutcome { Status = "succeeded" }; },
    TimeSpan.FromSeconds(5), CancellationToken.None).GetAwaiter().GetResult();
Assert(!secondStarted && second.Status == "failed" && second.Reason == "previous_still_running" && second.Error == MicrosoftUpdateGuard.PreviousStillRunning
    && clock2.Elapsed < TimeSpan.FromSeconds(2), "one at a time: a second comparison meanwhile is not started -> previous_still_running, at once");
var normalRan = false;
var (normalResult, withComparison) = MicrosoftUpdateComparison.ScanThenCompareAsync(() => { normalRan = true; return Task.FromResult("wsus list"); },
    _ => true, true, _ => MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => new ComparisonOutcome { Status = "succeeded" }, TimeSpan.FromSeconds(5), CancellationToken.None))
    .GetAwaiter().GetResult();
Assert(normalRan && normalResult == "wsus list" && withComparison?.Reason == "previous_still_running", "one at a time: the normal search of that job still runs and keeps its result");
Assert(!MicrosoftUpdateGuard.TryEnter(MicrosoftUpdateGuard.Install, out _, out var installBusy) && installBusy?.Reason == "previous_still_running",
    "one at a time: no installation from Microsoft Update meanwhile either");
slowGate.Set();
Assert(WaitFree(), "one at a time: the guard is free once the background search has returned");
Assert(slowManager.Removed.Count == 1, "one at a time: the search that registered the service removes it - exactly once");
Assert(!MicrosoftUpdateMarker.Exists, "marker: deleted after the service was removed");
var next = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => new ComparisonOutcome { Status = "succeeded" }, TimeSpan.FromSeconds(5), CancellationToken.None).GetAwaiter().GetResult();
Assert(next.Status == "succeeded", "one at a time: the next comparison runs");
// a slow search that throws releases the guard too
var throwGate = new ManualResetEventSlim(false);
var slowThrow = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => { throwGate.Wait(10_000); throw new InvalidOperationException("COM call failed"); },
    TimeSpan.FromMilliseconds(200), CancellationToken.None).GetAwaiter().GetResult();
Assert(slowThrow.Reason == "time_limit" && MicrosoftUpdateGuard.BackgroundSearchRunning, "one at a time: a slow search that will throw -> time_limit, still running");
throwGate.Set();
Assert(WaitFree(), "one at a time: a background search that throws releases the guard");
Assert(MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => new ComparisonOutcome { Status = "succeeded" }, TimeSpan.FromSeconds(5), CancellationToken.None)
    .GetAwaiter().GetResult().Status == "succeeded", "one at a time: ... and the next comparison runs");
// an installation from Microsoft Update holds it as well
Assert(MicrosoftUpdateGuard.TryEnter(MicrosoftUpdateGuard.Install, out var installLease, out _), "one at a time: an installation from Microsoft Update takes the guard");
var duringInstall = MicrosoftUpdateComparison.RunWithTimeLimitAsync(() => new ComparisonOutcome { Status = "succeeded" }, TimeSpan.FromSeconds(5), CancellationToken.None).GetAwaiter().GetResult();
Assert(duringInstall.Reason == "install_running" && duringInstall.Error == MicrosoftUpdateGuard.InstallRunning, "one at a time: a comparison during it -> install_running");
MicrosoftUpdateGuard.Exit(installLease);
Assert(MicrosoftUpdateGuard.Holder == null, "one at a time: released after the installation");

// --- No registration left behind: the marker (MicrosoftUpdateMarker) ---
var orderManager = new FakeServiceManager();
orderManager.OnAdd = () => orderManager.MarkerAtAdd = MicrosoftUpdateMarker.Exists;
MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), orderManager, Plan(wsus));
Assert(orderManager.MarkerAtAdd && orderManager.Removed.Count == 1 && !MicrosoftUpdateMarker.Exists, "marker: written before AddService2, deleted after RemoveService");
var stuckRemove = new FakeServiceManager() { RemoveError = new COMException("busy", unchecked((int)0x80240016)) };
MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), stuckRemove, Plan(wsus));
Assert(MicrosoftUpdateMarker.Exists, "marker: kept when the service could not be removed (cleaned up later)");
MicrosoftUpdateMarker.Delete();
var deniedAdd = new FakeServiceManager() { AddError = new COMException("Access is denied.", unchecked((int)0x80070005)) };
MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), deniedAdd, Plan(wsus));
Assert(!MicrosoftUpdateMarker.Exists, "marker: none left when the registration failed");
// the agent stopped mid-search: the marker is there at the next start
MicrosoftUpdateMarker.Write();
var leftWithoutAu = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId);
Assert(MicrosoftUpdateComparison.CleanUpAtStart(() => leftWithoutAu) == MicrosoftUpdateComparison.Leftover.Removed
    && leftWithoutAu.Removed.Single() == MicrosoftUpdateComparison.MicrosoftUpdateServiceId && !MicrosoftUpdateMarker.Exists,
    "leftover at start: marker + registered without Automatic Updates -> removed, marker deleted");
MicrosoftUpdateMarker.Write();
var adminOptIn = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId) { WithAu = true };
Assert(MicrosoftUpdateComparison.CleanUpAtStart(() => adminOptIn) == MicrosoftUpdateComparison.Leftover.KeptWithAutomaticUpdates
    && adminOptIn.Removed.Count == 0 && !MicrosoftUpdateMarker.Exists, "leftover at start: marker + registered with Automatic Updates -> kept, marker deleted");
MicrosoftUpdateMarker.Write();
var goneAlready = new FakeServiceManager();
Assert(MicrosoftUpdateComparison.CleanUpAtStart(() => goneAlready) == MicrosoftUpdateComparison.Leftover.NotRegistered
    && goneAlready.Removed.Count == 0 && !MicrosoftUpdateMarker.Exists, "leftover at start: marker + not registered -> marker deleted");
var noMarker = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId);
var managerAsked = false;
Assert(MicrosoftUpdateComparison.CleanUpAtStart(() => { managerAsked = true; return noMarker; }) == MicrosoftUpdateComparison.Leftover.None
    && !managerAsked && noMarker.Removed.Count == 0, "leftover at start: without a marker nothing is touched (a registration the agent did not make)");
MicrosoftUpdateMarker.Write();
Assert(MicrosoftUpdateGuard.TryEnter(MicrosoftUpdateGuard.Comparison, out var runningLease, out _), "leftover: a comparison of this process runs");
var whileRunning = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId);
Assert(MicrosoftUpdateComparison.CleanUpAtStart(() => whileRunning) == MicrosoftUpdateComparison.Leftover.Busy && whileRunning.Removed.Count == 0 && MicrosoftUpdateMarker.Exists,
    "leftover at start: not while a comparison of this process runs (it cleans up itself)");
MicrosoftUpdateGuard.Exit(runningLease);
// before each comparison: a leftover is removed, then the search registers (and removes) its own
var beforeSearch = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId);
var afterLeftover = MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), beforeSearch, Plan(wsus));
Assert(afterLeftover.Status == "succeeded" && afterLeftover.ServiceRegistered && beforeSearch.Removed.Count == 2 && beforeSearch.Services.Count == 0 && !MicrosoftUpdateMarker.Exists,
    "leftover before a comparison: removed first, the search's own registration removed after it");
MicrosoftUpdateMarker.Write();
var optInBeforeSearch = new FakeServiceManager(MicrosoftUpdateComparison.MicrosoftUpdateServiceId) { WithAu = true };
var usesOptIn = MicrosoftUpdateComparison.Search(new FakeSession(new FakeSearchResult(2)), optInBeforeSearch, Plan(wsus));
Assert(!usesOptIn.ServiceRegistered && optInBeforeSearch.Removed.Count == 0 && optInBeforeSearch.Added.Count == 0 && !MicrosoftUpdateMarker.Exists,
    "leftover before a comparison: an administrator's opt-in with Automatic Updates is used as it is and kept");
MicrosoftUpdateMarker.FilePath = null;
try { Directory.Delete(markerDir, true); } catch { }

Console.WriteLine(failures == 0 ? $"ALL {passes} PASSED" : $"{failures} FAILED, {passes} passed");
return failures == 0 ? 0 : 1;

partial class Program
{
    static int passes, failures;
    /// <summary>Waits until no Microsoft Update search of this process holds the guard (a background search returned)</summary>
    static bool WaitFree()
    {
        var until = DateTime.UtcNow.AddSeconds(10);
        while (MicrosoftUpdateGuard.Holder != null && DateTime.UtcNow < until) Thread.Sleep(10);
        return MicrosoftUpdateGuard.Holder == null;
    }
    static void Assert(bool condition, string what)
    {
        if (condition) { passes++; Console.WriteLine($"PASS {what}"); }
        else { failures++; Console.WriteLine($"FAIL {what}"); }
    }
}

public sealed class FakeSearcher
{
    private readonly object _result;
    public FakeSearcher(object result) { _result = result; }
    public int ServerSelection { get; set; }
    public string? ServiceID { get; set; }
    public string? Criteria { get; private set; }
    /// <summary>A slow search: waits for this gate before it returns</summary>
    public ManualResetEventSlim? Gate { get; set; }
    public object Search(string criteria)
    {
        Criteria = criteria;
        Gate?.Wait(10_000);
        if (_result is Exception ex) throw ex;
        return _result;
    }
}

public sealed class FakeSession
{
    public FakeSearcher Searcher { get; }
    public FakeSession(object result) { Searcher = new FakeSearcher(result); }
    public object CreateUpdateSearcher() => Searcher;
}

public sealed class FakeSearchResult
{
    public FakeSearchResult(int code, params object[] updates) { ResultCode = code; Updates = updates.ToList(); }
    public int ResultCode { get; }
    public List<object> Updates { get; }
}

public sealed class FakeMuIdentity { public string? UpdateID { get; set; } }

public sealed class FakeMuUpdate
{
    public FakeMuUpdate(string title, string id, DateTime? published)
    {
        Title = title; Identity = new FakeMuIdentity { UpdateID = id };
        if (published is DateTime d) LastDeploymentChangeTime = d;
    }
    public string Title { get; }
    public FakeMuIdentity Identity { get; }
    public object? LastDeploymentChangeTime { get; }
    public string? MsrcSeverity => "Critical";
}

public sealed class FakeMuDriver
{
    public FakeMuDriver(string title, string id, string cls, string model)
    {
        Title = title; Identity = new FakeMuIdentity { UpdateID = id }; DriverClass = cls; DriverModel = model;
    }
    public string Title { get; }
    public FakeMuIdentity Identity { get; }
    public int Type => 2;
    public string DriverClass { get; }
    public string DriverModel { get; }
    public string DriverHardwareID => "PCI\\VEN_8086&DEV_9A49";
    public string DriverProvider => "Intel";
    public object? LastDeploymentChangeTime => null;
    public List<FakeCategory> Categories { get; } = new() { new FakeCategory { CategoryID = UpdateClassifications.Drivers, Type = "UpdateClassification", Name = "Drivers" } };
}

public sealed class FakeCategory { public string CategoryID { get; set; } = ""; public string Type { get; set; } = ""; public string Name { get; set; } = ""; }

public sealed class FakeService { public string ServiceID { get; set; } = ""; public bool IsRegisteredWithAU { get; set; } }

public sealed class FakeServiceManager
{
    public FakeServiceManager(params string[] services) { Services = services.Select(id => new FakeService { ServiceID = id }).ToList(); }
    public List<FakeService> Services { get; }
    public Exception? AddError { get; set; }
    public Exception? RemoveError { get; set; }
    /// <summary>The registered services are registered with Automatic Updates (an administrator's opt-in)</summary>
    public bool WithAu { set { foreach (var s in Services) s.IsRegisteredWithAU = value; } }
    public Action? OnAdd { get; set; }
    public bool MarkerAtAdd { get; set; }
    public List<(string, int)> Added { get; } = new();
    public List<string> Removed { get; } = new();
    public object AddService2(string id, int flags, string cab)
    {
        OnAdd?.Invoke();
        if (AddError != null) throw AddError;
        Added.Add((id, flags));
        var service = new FakeService { ServiceID = id };
        Services.Add(service);
        return service;
    }
    public void RemoveService(string id)
    {
        if (RemoveError != null) throw RemoveError;
        Removed.Add(id);
        Services.RemoveAll(s => string.Equals(s.ServiceID, id, StringComparison.OrdinalIgnoreCase));
    }
}
