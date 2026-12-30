using System.Globalization;
using System.Text.Json;
using OctofleetAgent.Service;
using OctofleetAgent.Service.Inventory;

// Patch installation results: the Windows Update history overrides a reported success
var start = new DateTime(2026, 11, 15, 14, 42, 0, DateTimeKind.Utc);

PatchInstallResult Installed(params string[] kbs)
{
    var r = new PatchInstallResult { RebootRequired = true, Success = true };
    foreach (var kb in kbs) { r.InstalledKBs.Add(kb); r.Details[kb] = new PatchDetail(2, 0, "installer"); }
    return r;
}

// A cumulative update reported as installed, failed in the history with 0x800F0823 (servicing stack first)
var r1 = Installed("KB5136489", "KB890830");
PatchInstallCheck.ApplyHistory(r1, new[]
{
    new PatchHistoryEntry("KB5136489", start.AddMinutes(2), 1, 4, unchecked((int)0x800F0823)),
    new PatchHistoryEntry("KB890830", start.AddMinutes(1), 1, 2, 0),
}, start);
Assert(!r1.Success, "a KB the history marks as failed fails the installation");
Assert(r1.InstalledKBs.SequenceEqual(new[] { "KB890830" }) && r1.FailedKBs.SequenceEqual(new[] { "KB5136489" }), "only that KB moves to the failed ones");
Assert(r1.Details["KB5136489"] == new PatchDetail(4, unchecked((int)0x800F0823), "history"), "the history's HRESULT is kept");
Assert(r1.ErrorMessage?.Contains("0x800F0823") == true && r1.ErrorMessage.Contains("install this update again"), "the error names the code and what to do");
Assert(r1.RebootRequired, "the restart is still required");
var json = JsonDocument.Parse(r1.ToJson()).RootElement;
Assert(json.GetProperty("details").GetProperty("KB5136489").GetProperty("hresult").GetString() == "0x800F0823", "the JSON has the HRESULT");
Assert(json.GetProperty("details").GetProperty("KB5136489").GetProperty("hint").GetString() != null, "the JSON has the hint");
Assert(json.GetProperty("details").GetProperty("KB890830").GetProperty("hint").ValueKind == JsonValueKind.Null, "no hint for a success");

// Older history entries and other operations do not count; the newest entry of a KB wins
var r2 = Installed("KB5136489");
PatchInstallCheck.ApplyHistory(r2, new[]
{
    new PatchHistoryEntry("KB5136489", start.AddDays(-30), 1, 4, unchecked((int)0x80070005)),
    new PatchHistoryEntry("KB5136489", start.AddMinutes(1), 2, 4, unchecked((int)0x80070005)), // uninstallation
}, start);
Assert(r2.Success && r2.FailedKBs.Count == 0 && r2.ErrorMessage == null, "entries before the installation or of another operation are ignored");
var r3 = Installed("KB5136489");
PatchInstallCheck.ApplyHistory(r3, new[]
{
    new PatchHistoryEntry("KB5136489", start.AddMinutes(1), 1, 4, unchecked((int)0x800F0823)),
    new PatchHistoryEntry("KB5136489", start.AddMinutes(5), 1, 2, 0),
}, start);
Assert(r3.Success, "the newest entry of a KB decides");

// An unreadable history (no entries) keeps the installer's result
var r4 = Installed("KB5136489");
PatchInstallCheck.ApplyHistory(r4, Array.Empty<PatchHistoryEntry>(), start);
Assert(r4.Success && r4.InstalledKBs.Count == 1, "without history the installer's result stays");

// --- Reading updates of a search result (WindowsUpdateItems) ---
// The old expression, for the record: on a dynamic value the range indexer is bound at run time and fails
dynamic oldStyle = new FakeUpdate { Title = "Intel - Display - 31.0.101.5186", Identity = new FakeIdentity { UpdateID = "6f1c2e4a-1111-4222-8333-944455556666" } };
var oldFailed = false;
try { string _ = $"UPDATE-{oldStyle.Identity.UpdateID?.ToString()?[..8]}"; } catch (Microsoft.CSharp.RuntimeBinder.RuntimeBinderException) { oldFailed = true; }
Assert(oldFailed, "the old KB-less key expression throws RuntimeBinderException (reproduces the bug)");

var driver = WindowsUpdateItems.ReadPending(new FakeUpdate
{
    Title = "Intel - Display - 31.0.101.5186",
    Identity = new FakeIdentity { UpdateID = "6f1c2e4a-1111-4222-8333-944455556666" },
    Categories = new object[] { new FakeCategory { Name = "Drivers" } },
    MaxDownloadSize = 123456789m,
    InstallationBehavior = new FakeBehavior { RebootBehavior = 2 },
});
Assert(driver != null && driver.KbId == "UPDATE-6f1c2e4a", "an update without a KB is listed as UPDATE-<first 8 of its UpdateID>");
Assert(driver!.Category == "driver" && driver.DownloadSizeBytes == 123456789 && driver.RebootBehavior == "can", "its other properties are read (DECIMAL size, category, reboot)");
Assert(driver.UpdateId == "6f1c2e4a-1111-4222-8333-944455556666", "the UpdateID is kept");

var store = WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "9NBLGGH4R32N-Microsoft.WindowsAppRuntime.2", Identity = new FakeIdentity { UpdateID = "abc" } });
Assert(store?.KbId == "UPDATE-abc", "a short UpdateID is used as it is");

var cu = WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "2026-11 Cumulative Update for Windows 11 Version 25H2 for x64-based Systems (KB5132061)", MsrcSeverity = "Critical", IsMandatory = true });
Assert(cu?.KbId == "KB5132061" && cu.Severity == "critical" && cu.IsMandatory && cu.UpdateId == null, "a KB update without Identity: KB from the title, the rest read");

var throwing = WindowsUpdateItems.ReadPending(new ThrowingUpdate());
Assert(throwing?.KbId == "UPDATE-0a1b2c3d" && throwing.Title == "Defender platform" && throwing.Description == null && throwing.DownloadSizeBytes == 0 && throwing.RebootBehavior == "unknown",
    "properties that throw (COM errors) cost only themselves");
Assert(WindowsUpdateItems.ReadPending(new FakeUpdate { Title = null, Identity = null }) == null, "nothing to list it by: left out");
Assert(WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "  ", Identity = new FakeIdentity { UpdateID = "0123456789" } })?.Title == "Unknown Update", "an empty title");
Assert(WindowsUpdateItems.SupersededIds(new FakeUpdate { SupersededUpdateIDs = new[] { "id-1", "id-2" } }).SequenceEqual(new[] { "id-1", "id-2" }), "superseded IDs read");
Assert(WindowsUpdateItems.SupersededIds(new ThrowingUpdate()).Count == 0, "superseded IDs unreadable: none");

// --- The KB from KBArticleIDs when the title has none (feature updates like "Windows 11, version 26H2") ---
var feature = WindowsUpdateItems.ReadPending(new FakeUpdate
{
    Title = "Windows 11, version 26H2",
    Identity = new FakeIdentity { UpdateID = "aa272a56-7db0-4222-8333-944455556666" },
    KBArticleIDs = new[] { "5132061" },
});
Assert(feature?.KbId == "KB5132061", "no KB in the title: the KB Windows Update gives (KBArticleIDs) is the key");
Assert(WindowsUpdateItems.UpdateKey("Windows 11, version 26H2", "aa272a56-7db0-4222-8333-944455556666") == "UPDATE-aa272a56",
    "the older key (title and UpdateID only) stays available, so the installer finds jobs queued with it");
var both = WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "Update (KB5000001)", KBArticleIDs = new[] { "5999999" } });
Assert(both?.KbId == "KB5000001", "the KB in the title wins: keys of KB updates do not change");
Assert(WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "X", Identity = new FakeIdentity { UpdateID = "1234567890" }, KBArticleIDs = new[] { "KB5132061" } })?.KbId == "KB5132061",
    "a KBArticleIDs value with the KB prefix is read too");
foreach (var junk in new[] { new string[0], new[] { "" }, new[] { "  " }, new[] { "abc" }, new[] { "KB" }, new[] { "12345678901" } })
    Assert(WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "Intel - Display", Identity = new FakeIdentity { UpdateID = "6f1c2e4a-1111" }, KBArticleIDs = junk })?.KbId == "UPDATE-6f1c2e4a",
        $"no usable KB in KBArticleIDs ({string.Join("|", junk)}): UPDATE- key");
Assert(WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "X", Identity = new FakeIdentity { UpdateID = "1234567890" }, KBArticleIDs = new[] { "", "5132061", "5000001" } })?.KbId == "KB5132061",
    "the first usable KB of several");
Assert(WindowsUpdateItems.KbArticle(new ThrowingUpdate()) == null, "KBArticleIDs unreadable: none (the update keeps its UPDATE- key, see above)");

// --- Classification by Microsoft's fixed IDs, not by the localised name (German Windows: "Treiber") ---
foreach (var culture in new[] { "de-DE", "en-US", "tr-TR" })
{
    CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo(culture);
    var germanDriver = WindowsUpdateItems.ReadPending(new FakeUpdate
    {
        Title = "Lenovo System Driver Update (26.10.0.6)",
        Identity = new FakeIdentity { UpdateID = "350e29f8-1111-4222-8333-944455556666" },
        Categories = new object[]
        {
            new FakeCategory { Name = "Lenovo", Type = "Company", CategoryID = "aaaaaaaa-0000-0000-0000-000000000001" },
            new FakeCategory { Name = "Treiber", Type = "UpdateClassification", CategoryID = "EBFC1FC5-71A4-4F7B-9ACA-3B9A503104A0" },
        },
    });
    Assert(germanDriver?.Category == "driver", $"[{culture}] a German category name (Treiber) gives driver via the classification ID");
    Assert(germanDriver!.Severity == null, $"[{culture}] a driver without MSRC severity has none (no made-up moderate)");
}
CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
Assert(UpdateClassifications.Category(new[] { new UpdateCategory("{ebfc1fc5-71a4-4f7b-9aca-3b9a503104a0}", "UpdateClassification", null) }) == "driver", "ID in braces, no name");
Assert(UpdateClassifications.Category(new[] { new UpdateCategory(UpdateClassifications.Upgrades, "UpdateClassification", "Upgrades") }) == "feature", "Upgrades: feature");
Assert(UpdateClassifications.Category(new[] { new UpdateCategory(UpdateClassifications.FeaturePacks, "UpdateClassification", "Funktionspakete") }) == "feature", "Feature Packs (German name): feature");
Assert(UpdateClassifications.Category(new[] { new UpdateCategory(UpdateClassifications.SecurityUpdates, "UpdateClassification", "Sicherheitsupdates") }) == "security", "Security Updates (German name): security");
// negatives: a product or company named like a driver does not make a non-driver update a driver
Assert(UpdateClassifications.Category(new[]
{
    new UpdateCategory("bbbbbbbb-0000-0000-0000-000000000002", "Product", "Windows Driver Kit"),
    new UpdateCategory(UpdateClassifications.Updates, "UpdateClassification", "Updates"),
}) == "security", "the classification ID wins over a product name with 'driver' (Updates stays as before)");
Assert(UpdateClassifications.Category(new[] { new UpdateCategory(UpdateClassifications.SecurityUpdates, null, "Driver security") }) == "security", "a known ID decides even when the name says driver");
// fallback: no known ID - the English name, as before
Assert(UpdateClassifications.Category(new[] { new UpdateCategory(null, null, "Drivers") }) == "driver", "no ID: English name fallback");
Assert(UpdateClassifications.Category(new[] { new UpdateCategory("not-a-guid", null, "Treiber") }) == "security", "no known ID and a non-English name: the old default, never guessed");
Assert(UpdateClassifications.Category(Array.Empty<UpdateCategory>()) == "security", "no categories: the old default");
var idThrows = WindowsUpdateItems.ReadPending(new FakeUpdate
{
    Title = "Intel - Net - 1.0",
    Identity = new FakeIdentity { UpdateID = "12345678-aaaa" },
    Categories = new object[] { new ThrowingCategory() },
});
Assert(idThrows?.Category == "driver", "an unreadable CategoryID costs only that property: the name is still the fallback");
// severity: only Microsoft's four values, never a default
Assert(WindowsUpdateItems.Severity("Moderate") == "moderate" && WindowsUpdateItems.Severity(" Important ") == "important", "MSRC severities read");
Assert(WindowsUpdateItems.Severity(null) == null && WindowsUpdateItems.Severity("") == null && WindowsUpdateItems.Severity("Hoch") == null, "no or unknown severity: none");
Assert(throwing!.Severity == null, "an unreadable severity: none");
var titled = new PatchInstallResult();
titled.AddTitle("UPDATE-350e29f8", "Lenovo System Driver Update (26.10.0.6)");
titled.AddTitle("KB5132061", "2026-11 Cumulative Update");
titled.AddTitle("UPDATE-00000000", "   ");
titled.AddTitle("UPDATE-11111111", new string('x', 300));
var titledJson = System.Text.Json.JsonDocument.Parse(titled.ToJson()).RootElement.GetProperty("titles");
Assert(titledJson.GetProperty("UPDATE-350e29f8").GetString() == "Lenovo System Driver Update (26.10.0.6)", "the result names a KB-less update by its title");
Assert(!titledJson.TryGetProperty("KB5132061", out _) && !titledJson.TryGetProperty("UPDATE-00000000", out _), "KB updates and empty titles are not added");
Assert(titledJson.GetProperty("UPDATE-11111111").GetString()!.Length == 200, "titles are clipped to 200 characters");

// --- Requested updates that the fresh search no longer offers ---
var ids = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) { ["KB5130001"] = "old-cu-id", ["KB5130002"] = "old-net-id" };
var installedNow = new[]
{
    new KnownUpdate("KB5132061", "new-cu-id", new[] { "old-cu-id", "older-cu-id" }),   // the newer CU, installed by Windows
    new KnownUpdate("KB890830", "msrt-id", Array.Empty<string>()),
};
var offeredNow = new[] { new KnownUpdate("KB5132999", "new-net-id", new[] { "old-net-id" }) };
var hist = new[]
{
    new PatchHistoryEntry("KB2267602", start.AddHours(-2), 1, 2, 0),
    new PatchHistoryEntry("KB5130003", start.AddDays(-1), 1, 4, unchecked((int)0x80070005)),   // failed - not "installed"
};
var outcomes = PatchInstallCheck.ClassifyMissing(new[] { "KB5130001", "KB890830", "KB2267602", "KB5130002", "KB5130003", "UPDATE-6f1c2e4a" }, ids,
    installedNow.Append(new KnownUpdate("UPDATE-6f1c2e4a", "6f1c2e4a-1111-4222-8333-944455556666", Array.Empty<string>())), offeredNow, hist);
Assert(outcomes["KB5130001"] == new PatchOutcome("replaced", "KB5132061"), "replaced by the installed newer update (by UpdateID)");
Assert(outcomes["KB890830"].Outcome == "already_installed", "installed (search IsInstalled=1) -> already installed");
Assert(outcomes["KB2267602"] == new PatchOutcome("already_installed", null, start.AddHours(-2)), "successful history entry -> already installed with its date");
Assert(outcomes["KB5130002"] == new PatchOutcome("replaced", "KB5132999"), "replaced by an offered newer update");
Assert(outcomes["KB5130003"].Outcome == "not_offered", "a failed history entry is not an installation; nothing else known -> not offered");
Assert(outcomes["UPDATE-6f1c2e4a"].Outcome == "already_installed", "KB-less key matched by its UpdateID prefix");
var noIds = PatchInstallCheck.ClassifyMissing(new[] { "KB5130001" }, new Dictionary<string, string>(), installedNow, offeredNow, hist);
Assert(noIds["KB5130001"].Outcome == "not_offered", "without the UpdateID a supersedence cannot be told: not offered (no guess)");
var note = PatchInstallCheck.Describe(outcomes);
Assert(note == "KB2267602 already installed (" + start.AddHours(-2).ToString("yyyy-MM-dd") + "); KB5130001 replaced by KB5132061; KB5130002 replaced by KB5132999; KB5130003 no longer offered by Windows Update; KB890830 already installed; UPDATE-6f1c2e4a already installed",
    $"the note lists every outcome ({note})");

// The job succeeds when nothing failed; the JSON says which KB had which outcome
var r5 = new PatchInstallResult();
foreach (var (k, o) in outcomes) r5.Outcomes[k] = o;
r5.Note = note;
r5.InstalledKBs.Add("KB5132999");
PatchInstallCheck.FillOutcomes(r5);
Assert(r5.Success, "already installed / replaced / not offered do not fail the job");
var j5 = JsonDocument.Parse(r5.ToJson()).RootElement;
Assert(j5.GetProperty("outcomes").GetProperty("KB5130001").GetProperty("outcome").GetString() == "replaced"
    && j5.GetProperty("outcomes").GetProperty("KB5130001").GetProperty("replaced_by").GetString() == "KB5132061", "JSON: replaced, by which KB");
Assert(j5.GetProperty("outcomes").GetProperty("KB2267602").GetProperty("date").GetString() == start.AddHours(-2).ToString("yyyy-MM-ddTHH:mm:ssZ"), "JSON: the date of the earlier installation");
Assert(j5.GetProperty("outcomes").GetProperty("KB5132999").GetProperty("outcome").GetString() == "installed", "JSON: installed ones too");
Assert(j5.GetProperty("note").GetString() == note && j5.GetProperty("installed")[0].GetString() == "KB5132999", "JSON: note, and installed/failed as before");
var r6 = new PatchInstallResult();
r6.FailedKBs.Add("KB5132061");
r6.Outcomes["KB1"] = new PatchOutcome("already_installed");
PatchInstallCheck.FillOutcomes(r6);
Assert(!r6.Success && r6.Outcomes["KB5132061"].Outcome == "failed", "a real installation error still fails the job");

// --- Installed dates of hotfixes (Win32_QuickFixEngineering.InstalledOn is always M/d/yyyy) ---
foreach (var culture in new[] { "de-DE", "en-US", "" })
{
    CultureInfo.CurrentCulture = new CultureInfo(culture);
    var name = culture == "" ? "invariant" : culture;
    if (culture == "de-DE")
        Assert(DateTime.TryParse("11/12/2026", out var machine) && machine.Month == 12,
            "de-DE: the machine culture reads 11/12/2026 as 11 December (the old parsing, reproduces the bug)");
    Assert(HotfixDates.Parse("11/12/2026") == "2026-11-12", $"{name}: 11/12/2026 is 12 November, not 11 December");
    Assert(HotfixDates.Parse("1/5/2026") == "2026-01-05", $"{name}: 1/5/2026 is 5 January");
    Assert(HotfixDates.Parse("10/14/2026") == "2026-10-14", $"{name}: day above 12");
    Assert(HotfixDates.Parse("03/09/2025") == "2025-03-09", $"{name}: MM/dd/yyyy");
    Assert(HotfixDates.Parse("13/10/2026") == null, $"{name}: day.month order (13/10/2026) is not accepted");
    Assert(HotfixDates.Parse("12.11.2026") == null, $"{name}: a German date string is not guessed");
    Assert(HotfixDates.Parse("2026-11-12") == null, $"{name}: no other format");
    Assert(HotfixDates.Parse("01dd52b0a2c4e000") == DateTime.FromFileTimeUtc(0x01dd52b0a2c4e000).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture), $"{name}: FILETIME in hex");
    Assert(HotfixDates.Parse("garbage") == null && HotfixDates.Parse("") == null && HotfixDates.Parse(null) == null && HotfixDates.Parse("0") == null, $"{name}: anything else is null");
}
CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;

// Names of installed KBs from Component Based Servicing (manifests as on a German Windows 11 26H2, 2026-12-02)
const string NS = "urn:schemas-microsoft-com:asm.v3";
string Mum(string identity, string? displayName, string kb, string releaseType) =>
    $"<?xml version=\"1.0\" encoding=\"utf-8\"?><assembly xmlns=\"{NS}\" manifestVersion=\"1.0\" description=\"Fix for {kb}\"" +
    (displayName == null ? "" : $" displayName=\"{displayName}\"") + " company=\"Microsoft Corporation\" copyright=\"Microsoft Corporation\">" +
    $"<assemblyIdentity name=\"{identity}\" version=\"10.0.26100.1\" processorArchitecture=\"amd64\" language=\"neutral\" publicKeyToken=\"31bf3856ad364e35\"/>" +
    $"<package identifier=\"{kb}\" releaseType=\"{releaseType}\" restart=\"possible\"><update name=\"x\"/></package></assembly>";
var ssuKey = "Package_for_ServicingStack_9971~31bf3856ad364e35~amd64~~26100.9971.1.11";
var ekbKey = "Package_for_KB5054156~31bf3856ad364e35~amd64~~26100.6717.1.4";
var ekb2Key = "Package_for_KB5121794~31bf3856ad364e35~amd64~~26100.9544.1.2";
var netKey = "Package_for_DotNetRollup_481~31bf3856ad364e35~amd64~~10.0.10008.1";
var lcuOld = "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.9711.1.30";
Assert(CbsPackages.IsCandidate(ssuKey) && CbsPackages.IsCandidate(ekbKey) && CbsPackages.IsCandidate(netKey) && CbsPackages.IsCandidate(lcuOld), "KB-level packages are candidates");
Assert(!CbsPackages.IsCandidate("Package_10_for_KB5127694~31bf3856ad364e35~amd64~~10.0.10008.1"), "parts of a KB package are not");
Assert(!CbsPackages.IsCandidate("Package_for_KB5054156~31bf3856ad364e35~amd64~de-DE~26100.6717.1.4"), "language variants are not");
Assert(!CbsPackages.IsCandidate("DesktopEditions-Layer-Data-VersionInfo-Dynamic-26141-EKB-Wrapper-Package~31bf3856ad364e35~amd64~~10.0.26100.9711"), "enablement wrappers without a KB are not");
var manifests = new Dictionary<string, string?>
{
    [ssuKey + ".mum"] = Mum("Package_for_ServicingStack_9971", "Servicing Stack 10.0.26100.9971", "KB5132688", "Security Update"),
    [ekbKey + ".mum"] = Mum("Package_for_KB5054156", "Feature Update for Windows 11 25H2 via Enablement Package (KB5054156)", "KB5054156", "Update"),
    [ekb2Key + ".mum"] = Mum("Package_for_KB5121794", "Feature Enablement for Windows (Ge) 26H2 - KB5121794", "KB5121794", "Update"),
    [netKey + ".mum"] = Mum("Package_for_DotNetRollup_481", "default", "KB5127694", "Update"),
    [lcuOld + ".mum"] = Mum("Package_for_RollupFix", "default", "KB5127648", "Security Update"),
};
var cbs = CbsPackages.Resolve(new (string, int?, string?)[]
{
    (ssuKey, 112, ssuKey + ".mum"), (ekbKey, 112, ekbKey + ".mum"), (ekb2Key, 112, ekb2Key + ".mum"), (netKey, 112, netKey + ".mum"),
    (lcuOld, 80, lcuOld + ".mum"),                                   // superseded: not installed
    ("Package_for_KB5000001~31bf3856ad364e35~amd64~~1.0", 112, null), // no InstallName
    ("Package_for_KB5000002~31bf3856ad364e35~amd64~~1.0", 112, @"..\..\Windows\win.ini"), // never a path
    ("Package_for_KB5000003~31bf3856ad364e35~amd64~~1.0", 112, "missing.mum"),
}, name => manifests.TryGetValue(name, out var x) ? x : throw new FileNotFoundException(name));
Assert(cbs["KB5132688"] == new CbsPackageInfo("KB5132688", "Servicing Stack 10.0.26100.9971", "servicingStack", "Security Update"), "the servicing stack update by its package identifier");
Assert(cbs["KB5054156"].Title == "Feature Update for Windows 11 25H2 via Enablement Package (KB5054156)" && cbs["KB5054156"].Kind == "enablement", "an enablement package with its name");
Assert(cbs["kb5121794"].Kind == "enablement", "the 26H2 enablement package; lookup ignores case");
Assert(cbs["KB5127694"].Title == null && cbs["KB5127694"].Kind == "dotnet", "\"default\" is no title; the .NET rollup by its key");
Assert(!cbs.ContainsKey("KB5127648"), "a superseded package is not installed");
Assert(cbs.Count == 5 && cbs["KB5000003"] == new CbsPackageInfo("KB5000003", null, null, null),
    "no entries for packages without InstallName or with a path; a missing manifest gives the KB of the key name, without a title");
// a cumulative update's manifest is ~1.7 MB: only its start is read, and the package element is in it
var lcuKey = "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.34034.1.1";
var bigLcu = Mum("Package_for_RollupFix", "default", "KB5143580", "Security Update").Replace("<update name=\"x\"/>", string.Concat(Enumerable.Repeat("<update name=\"component-with-a-long-name\"/>", 40000)));
Assert(bigLcu.Length > 1024 * 1024, "the test manifest is larger than 1 MB");
var lcuStart = CbsPackages.ReadStart(new StringReader(bigLcu));
Assert(lcuStart.Length == CbsPackages.ManifestStartChars, "only the start of a large manifest is read");
var lcuInfo = CbsPackages.FromManifest(lcuKey, lcuStart);
Assert(lcuInfo != null && lcuInfo.Kb == "KB5143580" && lcuInfo.Kind == "cumulative" && lcuInfo.ReleaseType == "Security Update", "a cumulative update larger than 1 MB is found by its package identifier");
var lateMum = "<?xml version=\"1.0\"?><assembly xmlns=\"" + NS + "\" displayName=\"default\">" + new string(' ', CbsPackages.ManifestStartChars) + "<package identifier=\"KB5000009\" releaseType=\"Update\"/></assembly>";
Assert(CbsPackages.FromManifest(lcuKey, CbsPackages.ReadStart(new StringReader(lateMum))) == null, "a package element beyond the start gives nothing, without an error");
Assert(CbsPackages.ReadStart(new StringReader("<a/>")) == "<a/>", "a small manifest is read whole");
var cbsLcu = CbsPackages.Resolve(new (string, int?, string?)[] { (lcuKey, 112, lcuKey + ".mum") }, _ => CbsPackages.ReadStart(new StringReader(bigLcu)));
Assert(cbsLcu.TryGetValue("KB5143580", out var lcuPkg) && lcuPkg.State == "installed", "the cumulative update gets its servicing state");
Assert(CbsPackages.FromManifest(ssuKey, "<!DOCTYPE x [<!ENTITY e SYSTEM \"file:///c:/windows/win.ini\">]><assembly>&e;</assembly>") == null, "a manifest with a DTD is refused");
Assert(CbsPackages.FromManifest(ssuKey, "not xml") == null && CbsPackages.FromManifest(ssuKey, null) == null, "broken or missing manifests give nothing");
Assert(CbsPackages.FromManifest(ssuKey, Mum("x", "Servicing Stack", "ServicingStack 10.0", "Update")) == null, "an identifier that is not a KB gives nothing");
var many = Enumerable.Range(0, 200).Select(i => ($"Package_for_KB{5100000 + i}~31bf3856ad364e35~amd64~~1.0", (int?)112, (string?)$"m{i}.mum"));
int reads = 0;
CbsPackages.Resolve(many, n => { reads++; return Mum("p", "t", "KB5100000", "Update"); });
Assert(reads == CbsPackages.MaxPackages, "at most MaxPackages manifests are read");

// The servicing state per KB, as DISM shows it (seen 2026-12-11: a cumulative update installed and running, but the
// Windows Update history's newest entry was a failed attempt of Windows' own client - the list said "Failed")
Assert(cbs.Values.All(p => p.State == "installed"), "installed packages say so");
Assert(CbsPackages.StateName(0x60) == "installPending" && CbsPackages.StateName(0x05) == "uninstallPending"
    && CbsPackages.StateName(0x65) == "partiallyInstalled" && CbsPackages.StateName(0x80) == "permanent", "DISM's names");
Assert(CbsPackages.StateName(0x50) == null && CbsPackages.StateName(0x40) == null && CbsPackages.StateName(0) == null
    && CbsPackages.StateName(null) == null, "superseded, staged and absent packages are not installed");
var lcuNew = "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.34034.1.8";
var pendingMums = new Dictionary<string, string?>
{
    [lcuNew + ".mum"] = Mum("Package_for_RollupFix", "default", "KB5143580", "Security Update"),
    ["kb.mum"] = Mum("Package_for_KB5143580", "2026-12 Cumulative Update (KB5143580)", "KB5143580", "Security Update"),
    [lcuOld + ".mum"] = Mum("Package_for_RollupFix", "default", "KB5127648", "Security Update"),
    [ssuKey + ".mum"] = Mum("Package_for_ServicingStack_9971", "Servicing Stack 10.0.26100.9971", "KB5132688", "Security Update"),
};
var states = CbsPackages.Resolve(new (string, int?, string?)[]
{
    ("Package_for_KB5143580~31bf3856ad364e35~amd64~~26100.34034.1.8", 112, "kb.mum"),
    (lcuNew, 0x60, lcuNew + ".mum"),       // waits for the restart
    (lcuOld, 0x05, lcuOld + ".mum"),       // the replaced one is removed with the restart
    (ssuKey, 0x40, ssuKey + ".mum"),       // staged: not installed
}, name => pendingMums.TryGetValue(name, out var x) ? x : null);
Assert(states["KB5143580"].State == "installPending" && states["KB5143580"].Title == "2026-12 Cumulative Update (KB5143580)",
    "a pending package wins over an installed one of the same KB, keeping the title");
Assert(states["KB5127648"].State == "uninstallPending", "a package Windows removes with the restart");
Assert(!states.ContainsKey("KB5132688"), "a staged package is not reported");

// A cumulative update installed through Windows 11's unified update platform has no manifest in the servicing folder
// (seen 2026-12-15: KB5143899, build 26100.10253, InstallClient "UpdateAgent"): the KB is in InstallLocation
var uupKey = "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.10253.1.1";
var uupLocation = @"\\?\C:\W10UIuup\7EE09DBD-CFA6-40C1-9918-E3D645E4B41C\metadata\Windows11.0-KB5143899-x64\";
var uup = CbsPackages.Resolve(new (string, int?, string?, string?)[]
{
    (uupKey, 112, uupKey + ".mum", uupLocation),
    ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.1742.1.10", 64, "staged.mum", @"C:\x\Windows11.0-KB5000010-x64\"), // staged: not installed
    ("Package_for_KB5000011~31bf3856ad364e35~amd64~~26100.1.1.1", 112, "kb11.mum", null),          // the KB from the key name
    (ssuKey, 112, ssuKey + ".mum", @"C:\Windows\SoftwareDistribution\Download\a1b2c3\"),         // no KB anywhere
    ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.1.1.1", 112, "kb12.mum", @"C:\KB5000012-folder\sub\"), // only the last folder counts
}, name => name == "kb11.mum" ? "not xml" : throw new FileNotFoundException(name));
Assert(uup.TryGetValue("KB5143899", out var uupPkg) && uupPkg.Kind == "cumulative" && uupPkg.State == "installed"
    && uupPkg.Title == "Cumulative Update (OS Build 26100.10253)" && uupPkg.ReleaseType == null,
    "a cumulative update without a manifest is found by its InstallLocation and named by its OS build");
Assert(!uup.ContainsKey("KB5000010"), "a staged package stays out without a manifest too");
Assert(uup.TryGetValue("KB5000011", out var keyPkg) && keyPkg.Title == null && keyPkg.Kind == null, "a broken manifest: the KB from the key name, no title");
Assert(uup.Count == 2, "no KB from a folder that names none, or from a folder above the last");
Assert(CbsPackages.FromLocation(uupKey, null) == null && CbsPackages.FromLocation(uupKey, "") == null, "no location, no KB");
Assert(CbsPackages.FromLocation(uupKey, @"C:\x\Windows11.0-KB514389901-x64") == null, "nine digits are no KB");
var withManifest = CbsPackages.Resolve(new (string, int?, string?, string?)[] { (lcuKey, 112, lcuKey + ".mum", @"C:\x\Windows11.0-KB5999999-x64\") },
    _ => CbsPackages.ReadStart(new StringReader(bigLcu)));
Assert(withManifest.ContainsKey("KB5143580") && withManifest.Count == 1, "the manifest wins over InstallLocation");
Assert(uupPkg is { TitleFromBuild: true } && !cbs["KB5132688"].TitleFromBuild && keyPkg is { TitleFromBuild: false }, "only a title made from the OS build is marked so");
var history = new (string?, string?)[] { (null, "Security Intelligence Update"), ("KB5143899", " "), ("kb5143899", "2026-12 Cumulative Update for Windows 11 (KB5143899)"), ("KB5143899", "older entry") };
Assert(CbsPackages.HistoryTitle("KB5143899", history) == "2026-12 Cumulative Update for Windows 11 (KB5143899)", "the newest history entry with a title, ignoring case");
Assert(CbsPackages.HistoryTitle("KB5000000", history) == null, "no history entry, no title");


// --- Drivers: device facts and superseded IDs are reported (the server keeps the newest per device) ---
var driverCat = new object[] { new FakeCategory { CategoryID = UpdateClassifications.Drivers, Type = "UpdateClassification", Name = "Drivers" } };
var drv = WindowsUpdateItems.ReadPending(new FakeDriverUpdate
{
    Title = "Intel Corporation - Extension - 32.0.101.7092", Identity = new FakeIdentity { UpdateID = "aa000001-1111-4222-8333-944455556666" },
    Categories = driverCat, DriverHardwareID = " PCI\\VEN_8086&DEV_A7A0 ", DriverModel = "Intel(R) Iris(R) Xe Graphics", DriverClass = "Extension",
    DriverProvider = "Intel Corporation", DriverVerDate = new DateTime(2026, 10, 2), SupersededUpdateIDs = new[] { "aa000000-1111-4222-8333-944455556666" },
})!;
Assert(drv.Category == "driver" && drv.Driver != null, "a driver carries its device facts");
Assert(drv.Driver!.HardwareId == "PCI\\VEN_8086&DEV_A7A0" && drv.Driver.Class == "Extension" && drv.Driver.Provider == "Intel Corporation", "hardware ID (trimmed), class and provider");
Assert(drv.Driver.VerDate == "2026-10-02" && drv.Driver.Model == "Intel(R) Iris(R) Xe Graphics", "driver date as yyyy-MM-dd and model");
Assert(drv.SupersededIds.SequenceEqual(new[] { "aa000000-1111-4222-8333-944455556666" }), "the IDs it replaces");
var cuSuperseding = WindowsUpdateItems.ReadPending(new FakeUpdate { Title = "2026-12 Cumulative Update (KB5990001)", SupersededUpdateIDs = new[] { "bb" } })!;
Assert(cuSuperseding.Driver == null && cuSuperseding.SupersededIds.SequenceEqual(new[] { "bb" }), "a software update: superseded IDs, no driver facts");
var odd = WindowsUpdateItems.ReadPending(new ThrowingDriver())!;
Assert(odd.Category == "driver" && odd.Driver is { HardwareId: null, VerDate: null, Model: "Firmware" }, "unreadable driver properties cost only themselves");

// "Install from Microsoft Update": the result says the source; a picked update Microsoft Update no longer
// offers fails with that reason (the result's hint), not as "not found"
var fromMu = new PatchInstallResult { Source = "microsoft_update" };
fromMu.InstalledKBs.Add("KB5133455");
fromMu.FailBeforeInstall("KB5134635", "no longer offered by Microsoft Update");
PatchInstallCheck.FillOutcomes(fromMu);
var muJson = fromMu.ToJson();
Assert(muJson.Contains("\"source\":\"microsoft_update\""), "the result names the source");
Assert(!fromMu.Success && fromMu.Outcomes["KB5134635"].Outcome == "failed" && fromMu.Outcomes["KB5133455"].Outcome == "installed", "a picked update that is gone fails; the other one is installed");
Assert(muJson.Contains("\"hint\":\"no longer offered by Microsoft Update\""), "the failure's hint says Microsoft Update no longer offers it");
fromMu.FailBeforeInstall("KB5134635", "no longer offered by Microsoft Update");
Assert(fromMu.FailedKBs.Count(kb => kb == "KB5134635") == 1, "failing twice lists the update once");
Assert(new PatchInstallResult().ToJson().Contains("\"source\":null"), "a result without a source says none (older behaviour)");
// a failover cluster node: the updates installed, the restart they need was not done - the result says why
var clusterResult = new PatchInstallResult { RebootRequired = true, RestartNote = "restart needed - not done: cluster node" };
var clusterJson = JsonDocument.Parse(clusterResult.ToJson()).RootElement;
Assert(clusterJson.GetProperty("reboot_required").GetBoolean()
       && clusterJson.GetProperty("restart_note").GetString() == "restart needed - not done: cluster node",
    "cluster node: reboot_required with restart_note");
Assert(new PatchInstallResult().ToJson().Contains("\"restart_note\":null"), "no note when the restart was not refused");

// --- One installation for updates ticked in both lists (CombinedPatchInstall) ---
var bothLists = JsonDocument.Parse("""
    {"kb_ids":["KB5100001"],"update_ids":{"KB5100001":"11111111-1111-4111-8111-111111111111"},"reboot_policy":"force",
     "microsoft_update":{"kb_ids":["KB5200002","KB5200002","UPDATE-6f1c2e4a"],"update_ids":{"KB5200002":"22222222-2222-4222-8222-222222222222",
       "UPDATE-6f1c2e4a":"6f1c2e4a-1111-4222-8333-944455556666"},"include_drivers":true,"ignore_access_policy":true}}
    """).RootElement;
var muPart = CombinedPatchInstall.MicrosoftUpdatePart(bothLists);
Assert(muPart != null && muPart.Source == "microsoft_update" && muPart.KbIds.SequenceEqual(new[] { "KB5200002", "UPDATE-6f1c2e4a" }),
    "the payload with both parts: the Microsoft Update part is read, each update once");
Assert(muPart!.UpdateIds["kb5200002"] == "22222222-2222-4222-8222-222222222222" && muPart.IncludeDrivers && muPart.IgnoreAccessPolicy,
    "the part's update IDs, driver flag and policy override are read");
Assert(CombinedPatchInstall.Keys(bothLists).SequenceEqual(new[] { "KB5100001" }), "the WSUS part stays the top-level kb_ids");
// Old payloads (one source per job) have no Microsoft Update part: installed exactly as before
foreach (var old in new[]
{
    """{"kb_ids":["KB5100001"],"reboot_policy":"no_reboot"}""",
    """{"source":"microsoft_update","kb_ids":["KB5200002"],"update_ids":{"KB5200002":"22222222-2222-4222-8222-222222222222"}}""",
    """{"kb_ids":["KB5100001"],"microsoft_update":{"kb_ids":[]}}""",
    """{"kb_ids":["KB5100001"],"microsoft_update":"KB5200002"}""",
})
    Assert(CombinedPatchInstall.MicrosoftUpdatePart(JsonDocument.Parse(old).RootElement) == null, $"no Microsoft Update part: {old}");

PatchInstallResult Pass(string source, bool reboot = false, bool beforeMore = false, string[]? ok = null, string[]? bad = null)
{
    var r = new PatchInstallResult { Source = source, RebootRequired = reboot, RebootRequiredBeforeMore = beforeMore };
    foreach (var kb in ok ?? Array.Empty<string>()) { r.InstalledKBs.Add(kb); r.Details[kb] = new PatchDetail(2, 0, "installer"); }
    foreach (var kb in bad ?? Array.Empty<string>()) { r.FailedKBs.Add(kb); r.Details[kb] = new PatchDetail(4, unchecked((int)0x80240022), "installer"); }
    if (bad?.Length > 0) r.ErrorMessage = "Install failed";
    PatchInstallCheck.FillOutcomes(r);
    return r;
}
var wsusPass = new InstallPass(CombinedPatchInstall.Wsus, new() { "KB5100001" }, new(StringComparer.OrdinalIgnoreCase), false, false);
async Task<(PatchInstallResult Result, List<string> Order, List<bool> Reboots)> Combined(Func<InstallPass, PatchInstallResult> pass, InstallPass? first = null)
{
    var order = new List<string>();
    var reboots = new List<bool>();
    var result = await CombinedPatchInstall.RunAsync(first ?? wsusPass, muPart!, p => { order.Add(p.Source); return Task.FromResult(pass(p)); }, reboots.Add);
    return (result, order, reboots);
}

// Order of the passes: WSUS first, then Microsoft Update; both installed -> one result, each update with its source
var c1 = await Combined(p => p.Source == "wsus" ? Pass("wsus", ok: new[] { "KB5100001" }) : Pass("microsoft_update", ok: p.KbIds.ToArray()));
Assert(c1.Order.SequenceEqual(new[] { "wsus", "microsoft_update" }), "the WSUS pass runs first, then the Microsoft Update pass");
Assert(c1.Result.Success && c1.Result.InstalledKBs.SequenceEqual(new[] { "KB5100001", "KB5200002", "UPDATE-6f1c2e4a" }), "one result with the updates of both passes");
var c1Json = JsonDocument.Parse(c1.Result.ToJson()).RootElement.GetProperty("outcomes");
Assert(c1Json.GetProperty("KB5100001").GetProperty("source").GetString() == "wsus"
       && c1Json.GetProperty("KB5200002").GetProperty("source").GetString() == "microsoft_update"
       && c1Json.GetProperty("KB5200002").GetProperty("outcome").GetString() == "installed", "one outcome per update with its source");
Assert(c1.Reboots.SequenceEqual(new[] { false }), "no restart needed: one reboot decision, no restart");

// One reboot decision: a restart needed in pass 1 only, in pass 2 only, in both -> the policy once
var c2 = await Combined(p => Pass(p.Source, reboot: p.Source == "wsus", ok: p.KbIds.ToArray()));
Assert(c2.Reboots.SequenceEqual(new[] { true }) && c2.Result.RebootRequired, "restart needed by the WSUS pass only: one decision, restart");
var c3 = await Combined(p => Pass(p.Source, reboot: p.Source == "microsoft_update", ok: p.KbIds.ToArray()));
Assert(c3.Reboots.SequenceEqual(new[] { true }) && c3.Order.Count == 2, "restart needed by the Microsoft Update pass only: one decision, restart");
var c4 = await Combined(p => Pass(p.Source, reboot: true, ok: p.KbIds.ToArray()));
Assert(c4.Reboots.SequenceEqual(new[] { true }), "restart needed by both passes: still one decision");

// Pass 1 fails -> pass 2 still runs
var c5 = await Combined(p => p.Source == "wsus" ? Pass("wsus", bad: new[] { "KB5100001" }) : Pass("microsoft_update", ok: p.KbIds.ToArray()));
Assert(c5.Order.SequenceEqual(new[] { "wsus", "microsoft_update" }) && c5.Result.InstalledKBs.Contains("KB5200002"), "a failed WSUS pass does not skip the Microsoft Update pass");
Assert(!c5.Result.Success && c5.Result.FailedKBs.SequenceEqual(new[] { "KB5100001" }) && c5.Result.ErrorMessage == "WSUS: Install failed", "the failure is reported with its source");
var c6 = await Combined(p => p.Source == "wsus" ? throw new InvalidOperationException("COM error") : Pass("microsoft_update", ok: p.KbIds.ToArray()));
Assert(c6.Order.Count == 2 && c6.Result.Outcomes["KB5100001"].Outcome == "failed" && c6.Result.Outcomes["KB5200002"].Outcome == "installed"
       && c6.Reboots.Count == 1, "a WSUS pass that throws fails its updates; the Microsoft Update pass still runs");
var c7 = await Combined(p => p.Source == "wsus" ? Pass("wsus", ok: new[] { "KB5100001" }) : Pass("microsoft_update", bad: p.KbIds.ToArray()));
Assert(!c7.Result.Success && c7.Result.InstalledKBs.SequenceEqual(new[] { "KB5100001" }) && c7.Result.ErrorMessage == "Microsoft Update: Install failed",
    "a failed Microsoft Update pass keeps the WSUS result");

// Windows needs a restart before more can install -> the Microsoft Update pass is postponed, not started
var c8 = await Combined(p => Pass(p.Source, reboot: true, beforeMore: true, ok: p.KbIds.ToArray()));
Assert(c8.Order.SequenceEqual(new[] { "wsus" }), "restart required before more can install: the Microsoft Update pass is not started");
Assert(c8.Result.Outcomes["KB5200002"].Outcome == "postponed" && c8.Result.Outcomes["UPDATE-6f1c2e4a"].Outcome == "postponed"
       && c8.Result.InstalledKBs.SequenceEqual(new[] { "KB5100001" }), "its updates are reported postponed");
Assert(!c8.Result.Success && c8.Result.ErrorMessage!.Contains("postponed until after the restart") && c8.Reboots.SequenceEqual(new[] { true }),
    "the job says so and the reboot policy runs once");
var c8Json = JsonDocument.Parse(c8.Result.ToJson()).RootElement.GetProperty("outcomes").GetProperty("KB5200002");
Assert(c8Json.GetProperty("hint").GetString() == CombinedPatchInstall.Postponed && c8Json.GetProperty("source").GetString() == "microsoft_update",
    "the postponed outcome carries the reason and its source");
var c9 = await Combined(p => Pass(p.Source, beforeMore: p.Source == "microsoft_update", ok: p.KbIds.ToArray()));
Assert(c9.Result.Success && c9.Order.Count == 2, "a restart needed before more after the last pass postpones nothing");

// Nothing for WSUS (all left out by the server): only the Microsoft Update pass
var c10 = await Combined(p => Pass(p.Source, ok: p.KbIds.ToArray()), wsusPass with { KbIds = new() });
Assert(c10.Order.SequenceEqual(new[] { "microsoft_update" }) && c10.Result.Success && c10.Reboots.Count == 1, "without WSUS updates only the Microsoft Update pass runs");

// An old single-source result has no per-update source (unchanged JSON fields)
var single = JsonDocument.Parse(Pass("wsus", ok: new[] { "KB5100001" }).ToJson()).RootElement.GetProperty("outcomes").GetProperty("KB5100001");
Assert(single.GetProperty("source").ValueKind == JsonValueKind.Null && single.GetProperty("hint").ValueKind == JsonValueKind.Null, "a one-source result names no source per update");

// --- What the agent reports it can do (AgentCapabilities): the server gates both installs on these names ---
Assert(AgentCapabilities.All.Contains("mu_install"), "the agent reports mu_install (Install from Microsoft Update)");
Assert(AgentCapabilities.All.Contains("combined_install"), "the agent reports combined_install (both lists in one job)");
Assert(AgentCapabilities.All.All(c => System.Text.RegularExpressions.Regex.IsMatch(c, "^[a-z][a-z0-9_]{0,63}$")),
    "every name is one the server keeps (lower case, letters, digits, _)");
Assert(AgentCapabilities.All.Distinct().Count() == AgentCapabilities.All.Count, "each name once");
var reported = JsonDocument.Parse(JsonSerializer.Serialize(new { agentCapabilities = AgentCapabilities.All })).RootElement;
Assert(reported.GetProperty("agentCapabilities").GetArrayLength() == AgentCapabilities.All.Count, "serialized as a JSON list");

// --- C8-17: the job's cancel (InstallCancel) - stop before the next Windows Update step, never during one ---
Assert(AgentCapabilities.All.Contains("install_cancel"), "the agent reports install_cancel (it stops a cancelled installation)");
Assert(InstallCancel.ParseAnswer("""{"instanceId":"x","status":"running","cancelRequested":true}""") == true, "the server's answer: cancel requested");
Assert(InstallCancel.ParseAnswer("""{"status":"running","cancelRequested":false}""") == false, "the server's answer: go on");
foreach (var oddAnswer in new[] { null, "", "not json", "[]", """{"status":"running"}""", """{"cancelRequested":"yes"}""" })
    Assert(InstallCancel.ParseAnswer(oddAnswer) == null, $"no readable answer is no answer (the installation goes on): {oddAnswer ?? "null"}");

// Three installation calls; the cancel is requested while the first one runs: the first finishes, the others never start
var asked = new List<string>();
bool serverSays = false;
var cancel = new InstallCancel(() => serverSays, asked.Add);
var installedCalls = new List<string>();
var notRun = cancel.RunBatches(new List<IReadOnlyList<string>> { new[] { "KB5100001" }, new[] { "KB5100002", "KB5100003" }, new[] { "KB5100004" } },
    batch => { installedCalls.Add(string.Join(",", batch)); serverSays = true; }, batch => $"installing {string.Join(", ", batch)}");
Assert(installedCalls.SequenceEqual(new[] { "KB5100001" }), "the call that started finishes; no further call starts after the cancel");
Assert(notRun.SequenceEqual(new[] { "KB5100002", "KB5100003", "KB5100004" }), "the updates of the calls that did not start are returned");
Assert(cancel.Requested && asked.Any(a => a.Contains("installing KB5100002, KB5100003")), "the log says before which step it stopped");
Assert(cancel.StopBefore("the Microsoft Update pass"), "once seen, a cancel stays seen (no second question needed)");

// Cancelled before anything: nothing is installed
var early = new InstallCancel(() => true);
var earlyCalls = 0;
Assert(early.RunBatches(new List<IReadOnlyList<int>> { new[] { 0 }, new[] { 1 } }, _ => earlyCalls++, _ => "x").Count == 2 && earlyCalls == 0,
    "a cancel requested before the first call: no call starts");

// No answer (server away, an older server) or an exception: the installation goes on
var away = new InstallCancel(() => null);
var awayCalls = 0;
Assert(away.RunBatches(new List<IReadOnlyList<int>> { new[] { 0 }, new[] { 1 } }, _ => awayCalls++, _ => "x").Count == 0 && awayCalls == 2 && !away.Requested,
    "no answer: every call runs, as before");
var throwingAsk = new InstallCancel(() => throw new HttpRequestException("down"));
Assert(!throwingAsk.StopBefore("the download") && !throwingAsk.Requested, "a failing question goes on");
Assert(!InstallCancel.Never().StopBefore("the download"), "a job without a run ID is never cancelled");

// The result: installed what ran, the rest cancelled (not failed); the job is no success and says cancelled
var partial = new PatchInstallResult { RebootRequired = true };
partial.InstalledKBs.Add("KB5100001"); partial.Details["KB5100001"] = new PatchDetail(2, 0, "installer");
InstallCancel.MarkCancelled(partial, notRun);
PatchInstallCheck.FillOutcomes(partial);
Assert(partial.Cancelled && !partial.Success && partial.FailedKBs.Count == 0, "cancelled updates are no failure, the job is no success");
Assert(partial.Outcomes["KB5100001"].Outcome == "installed" && partial.Outcomes["KB5100004"].Outcome == "cancelled", "per update: installed / cancelled");
var partialJson = JsonDocument.Parse(partial.ToJson()).RootElement;
Assert(partialJson.GetProperty("cancelled").GetBoolean() && partialJson.GetProperty("installed").EnumerateArray().Single().GetString() == "KB5100001",
    "the JSON says cancelled and lists what was installed");
Assert(partialJson.GetProperty("outcomes").GetProperty("KB5100002").GetProperty("hint").GetString() == InstallCancel.Reason, "the cancelled outcome carries the reason");
Assert(!JsonDocument.Parse(Pass("wsus", ok: new[] { "KB5100001" }).ToJson()).RootElement.GetProperty("cancelled").GetBoolean(), "an uncancelled job says cancelled false");

// A job with both lists: the cancel seen in the WSUS pass -> the Microsoft Update pass does not start
var seen = new InstallCancel(() => true);
var cOrder = new List<string>();
var cReboots = new List<bool>();
var cc = await CombinedPatchInstall.RunAsync(wsusPass, muPart!, p =>
{
    cOrder.Add(p.Source);
    var r = Pass(p.Source, reboot: true, ok: p.KbIds.ToArray());
    seen.StopBefore("the next call");   // asked inside the pass: requested
    return Task.FromResult(r);
}, cReboots.Add, null, seen);
Assert(cOrder.SequenceEqual(new[] { "wsus" }), "cancel requested during the WSUS pass: the Microsoft Update pass does not start");
Assert(cc.Cancelled && !cc.Success && cc.Outcomes["KB5200002"].Outcome == "cancelled" && cc.InstalledKBs.SequenceEqual(new[] { "KB5100001" }),
    "the merged result: WSUS installed, the Microsoft Update updates cancelled");
Assert(cReboots.SequenceEqual(new[] { true }), "the reboot decision still gets whether a restart is needed (the job does not restart a cancelled job)");
var notAsked = new InstallCancel(() => false);
var cOk = await CombinedPatchInstall.RunAsync(wsusPass, muPart!, p => Task.FromResult(Pass(p.Source, ok: p.KbIds.ToArray())), _ => { }, null, notAsked);
Assert(!cOk.Cancelled && cOk.Success, "no cancel: both passes, success");

// --- Install order and a pending restart (seen 2026-12-11: SQL Server setup refused to run after the cumulative update
// in the same installation, Windows cancelled the rest, and the installation said "no restart") ---
var sqlTitle = "Security Update for SQL Server 2017 RTM CU (KB5136062)";
var titles = new string?[] { "2026-12 Cumulative Update for Microsoft server operating system version 24H2 (KB5143580)",
    sqlTitle, "2026-12 .NET 10.0.16 Security Update for x64 Server (KB5137383)", null, "Microsoft SQL Server 2022 CU22 (KB5099999)" };
Assert(InstallOrder.NeedsNoPendingRestart(sqlTitle) && InstallOrder.NeedsNoPendingRestart("Microsoft SQL Server 2022 CU22"), "SQL Server updates are recognized");
Assert(!InstallOrder.NeedsNoPendingRestart(titles[0]) && !InstallOrder.NeedsNoPendingRestart(null)
    && !InstallOrder.NeedsNoPendingRestart("MySQL Server 8.4"), "others (and MySQL) are not");
var plan = InstallOrder.Plan(titles, restartPending: false);
Assert(plan.First.SequenceEqual(new[] { 1, 4 }) && plan.Others.SequenceEqual(new[] { 0, 2, 3 }) && plan.Postponed.Count == 0,
    "no restart pending: SQL Server first and alone, then the rest in their order");
var waiting = InstallOrder.Plan(titles, restartPending: true);
Assert(waiting.First.Count == 0 && waiting.Others.SequenceEqual(new[] { 0, 2, 3 }) && waiting.Postponed.SequenceEqual(new[] { 1, 4 }),
    "a restart pending: SQL Server postponed, the others install");
var none = InstallOrder.Plan(new string?[] { titles[0] }, restartPending: true);
Assert(none.First.Count == 0 && none.Others.SequenceEqual(new[] { 0 }) && none.Postponed.Count == 0, "without SQL Server nothing changes");

// --- No cumulative update while Windows waits for a restart (PendingRestart), whatever the node's language ---
var clean = new PendingRestartRead(false, false, false, Array.Empty<string>());
var rollup = new[] { "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.34034.1.5" };
Assert(clean.Pending == false && PendingRestart.Hold(clean, clean) == null, "nothing pending: a cumulative update may go in");
foreach (var (what, state) in new (string, PendingRestartRead)[] {
    ("the Windows Update Agent", clean with { UpdateAgent = true }), ("the RebootRequired key", clean with { UpdateKey = true }),
    ("the servicing key", clean with { ServicingKey = true }), ("a pending RollupFix package", clean with { PendingPackages = rollup }) })
{
    Assert(state.Pending == true && PendingRestart.Hold(state, state) == PendingRestart.Postponed, $"pending by {what}: held");
}
foreach (var (what, state) in new (string, PendingRestartRead)[] {
    ("the Windows Update Agent", clean with { UpdateAgent = null }), ("the RebootRequired key", clean with { UpdateKey = null }),
    ("the servicing key", clean with { ServicingKey = null }), ("the packages", clean with { PendingPackages = null }) })
    Assert(state.Pending == null && PendingRestart.Hold(state, state) == PendingRestart.PostponedUnknown, $"{what} not readable: held, never taken for \"no\"");
Assert((clean with { UpdateAgent = null, ServicingKey = true }).Pending == true, "one part says pending: pending, though another was not read");
// the same job installed SQL Server first: Windows Update's flag is its own - servicing decides
Assert(PendingRestart.Hold(clean, clean with { UpdateAgent = true, UpdateKey = true }) == null, "a flag this job's SQL Server update set does not hold the cumulative update");
Assert(PendingRestart.Hold(clean, clean with { ServicingKey = true }) == PendingRestart.Postponed, "servicing pending since the job began: held");
Assert(PendingRestart.Hold(clean, clean with { PendingPackages = rollup }) == PendingRestart.Postponed, "a cumulative update that went in since the job began: held");
Assert(PendingRestart.Hold(clean, clean with { PendingPackages = null }) == PendingRestart.PostponedUnknown, "not readable right before the call: held");
Assert(PendingRestart.Hold(clean with { UpdateAgent = true }, clean) == PendingRestart.Postponed, "pending when the job began: held");

Assert(PendingRestart.PendingRollups(new (string, int?)[] {
    ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.1.1.1", 0x60), ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.2.1.1", 0x70),
    ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.3.1.1", 0x05), ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.4.1.1", 0x50),
    ("Package_for_KB5054156~31bf3856ad364e35~amd64~~26100.5.1.1", 0x60), ("Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.6.1.1", null) })
    .Select(n => n.Split("26100.")[1][0]).SequenceEqual("13"), "install pending and uninstall pending cumulative packages wait; installed, superseded and others do not");

string[] security = { "0fa1201d-4330-4fa8-8ae9-b877473b6441" }, definition = { "{E0789628-CE08-4437-BE74-2495B842F43B}" }, driverIds = { "ebfc1fc5-71a4-4f7b-9aca-3b9a503104a0" };
foreach (var t in new[] { "2026-12 Cumulative Update for Microsoft server operating system version 24H2 (KB5143580)",
    "2026-12 Kumulatives Update für Microsoft Server-Betriebssystem, Version 24H2 (KB5143580)",
    "Actualización acumulativa 2026-12 (KB5143580)", "2026-12 累積更新プログラム (KB5143580)", null })
    Assert(PendingRestart.MayBeCumulative("KB5143580", t, security), $"held in every language: {t ?? "no title"}");
Assert(PendingRestart.MayBeCumulative("KB5143580", "x", null), "categories not readable: held");
Assert(!PendingRestart.MayBeCumulative("KB2267602", "Security Intelligence-Update für Microsoft Defender Antivirus", definition), "a definition update is none (its classification ID)");
Assert(!PendingRestart.MayBeCumulative("UPDATE-12345678", "Intel - net - 1.2", driverIds), "a driver is none");
Assert(!PendingRestart.MayBeCumulative("KB890830", "Windows-Tool zum Entfernen bösartiger Software", security), "the removal tool is none");
Assert(!PendingRestart.MayBeCumulative("KB5137383", "2026-12 Kumulatives Update für .NET Framework 3.5 und 4.8.1", security), ".NET is none (the product name is not translated)");
Assert(PendingRestart.MayBeCumulative("KB1", "Contoso.NETwork 2026-12", security), "a word that only contains .net is not .NET");

var (goes, held) = InstallOrder.Split(new[] { 0, 2, 3 }, i => PendingRestart.MayBeCumulative($"KB{i}", titles[i], security), PendingRestart.Postponed);
Assert(goes.SequenceEqual(new[] { 2 }) && held.SequenceEqual(new[] { 0, 3 }), "a restart pending: only the .NET update goes, the cumulative one and the unknown one are held");
var (all, noneHeld) = InstallOrder.Split(new[] { 0, 2, 3 }, _ => true, null);
Assert(all.Count == 3 && noneHeld.Count == 0, "nothing pending: all go in one call, as before");
var heldResult = new PatchInstallResult();
heldResult.Outcomes["KB5143580"] = new PatchOutcome(CombinedPatchInstall.PostponedOutcome);
heldResult.Reasons["KB5143580"] = PendingRestart.Postponed;
heldResult.ErrorMessage = InstallOrder.PostponedMessage(heldResult, null);
PatchInstallCheck.FillOutcomes(heldResult);
Assert(!heldResult.Success && heldResult.FailedKBs.Count == 0 && heldResult.ErrorMessage == "KB5143580: " + PendingRestart.Postponed, "the job says which update waits and why");
Assert(InstallOrder.PostponedMessage(new PatchInstallResult(), null) == null && InstallOrder.PostponedMessage(new PatchInstallResult(), "x") == "x", "none postponed: the error stays as it was");

// the category IDs are read one by one: an entry that throws costs that entry only
Assert(WindowsUpdateItems.CategoryIds(new { Categories = new object[] { new { CategoryID = driverIds[0] }, new { Other = 1 } } }).SequenceEqual(new string?[] { driverIds[0], null }), "category IDs, unreadable ones null");
Assert(WindowsUpdateItems.CategoryIds(new { Title = "x" }).Count == 0, "no categories: none, no exception");

// Not started: the installer's result code 0 after an earlier update failed - its own outcome with the reason
var cancelled = new PatchInstallResult();
cancelled.InstalledKBs.Add("KB5143580"); cancelled.Details["KB5143580"] = new PatchDetail(2, 0, "installer");
cancelled.FailedKBs.Add("KB5136062"); cancelled.Details["KB5136062"] = new PatchDetail(5, PatchInstallCheck.CallCancelled, "installer");
cancelled.FailedKBs.Add("KB5137383"); cancelled.Details["KB5137383"] = new PatchDetail(0, 0, "installer");
cancelled.Reasons["KB5137383"] = PatchInstallCheck.NotStartedReason("KB5136062");
PatchInstallCheck.FillOutcomes(cancelled);
Assert(cancelled.Outcomes["KB5136062"].Outcome == "failed" && cancelled.Outcomes["KB5137383"].Outcome == PatchInstallCheck.NotStartedOutcome
    && cancelled.Outcomes["KB5143580"].Outcome == "installed" && !cancelled.Success, "failed, not started and installed are told apart");
var cj = JsonDocument.Parse(cancelled.ToJson()).RootElement;
Assert(cj.GetProperty("outcomes").GetProperty("KB5137383").GetProperty("outcome").GetString() == "not_started"
    && cj.GetProperty("outcomes").GetProperty("KB5137383").GetProperty("hint").GetString()!.Contains("stopped after KB5136062 failed"),
    "the JSON says not_started and why");
Assert(cj.GetProperty("details").GetProperty("KB5136062").GetProperty("hint").GetString()!.Contains("cancelled"),
    "0x8024000B is explained");
Assert(PatchInstallCheck.Hint(PatchInstallCheck.OperationCancelled)!.Contains("before it in the same installation failed"),
    "0x80242008 is explained");
Assert(PatchInstallCheck.NotStartedReason(null).Contains("stopped before it"), "a reason without the failed update");
// a history entry (source "history") with code 0 is not "not started"
var fromHistory = new PatchInstallResult();
fromHistory.FailedKBs.Add("KB1"); fromHistory.Details["KB1"] = new PatchDetail(0, 0, "history");
PatchInstallCheck.FillOutcomes(fromHistory);
Assert(fromHistory.Outcomes["KB1"].Outcome == "failed", "only the installer's code 0 means not started");

// Postponed SQL Server: kept as postponed (with the reason), the job is no success, the others count as usual
var later = new PatchInstallResult();
later.InstalledKBs.Add("KB5143580"); later.Details["KB5143580"] = new PatchDetail(2, 0, "installer");
later.Outcomes["KB5136062"] = new PatchOutcome(CombinedPatchInstall.PostponedOutcome);
later.Reasons["KB5136062"] = InstallOrder.WaitsForRestart;
PatchInstallCheck.FillOutcomes(later);
Assert(later.Outcomes["KB5136062"].Outcome == "postponed" && !later.Success && later.FailedKBs.Count == 0, "a postponed update stays postponed, not failed");
var lj = JsonDocument.Parse(later.ToJson()).RootElement;
Assert(lj.GetProperty("outcomes").GetProperty("KB5136062").GetProperty("hint").GetString()!.Contains("restart the node"), "the JSON says why it waits");

// The restart: an installed update or Windows itself says so even when the cancelled installation says no
Assert(PatchInstallCheck.RebootNeeded(false, new[] { false, true }, true, false), "an installed update that needs a restart counts");
Assert(PatchInstallCheck.RebootNeeded(false, new[] { false }, true, true), "Windows waiting for a restart after an installation counts");
Assert(!PatchInstallCheck.RebootNeeded(false, Array.Empty<bool>(), false, true), "nothing installed: a restart pending before is not this job's");
Assert(PatchInstallCheck.RebootNeeded(true, Array.Empty<bool>(), false, false), "the installation's own answer still counts");
Assert(!PatchInstallCheck.RebootNeeded(false, new[] { false }, true, false), "no restart when nobody needs one");

// Windows' own message for a code: one line, cut at 300 characters; nothing for 0 or off Windows
Assert(WindowsErrorText.Clean("Access is denied.\r\n") == "Access is denied.", "the message loses Windows' trailing line break");
Assert(WindowsErrorText.Clean("The update\r\nfailed.  ") == "The update failed.", "line breaks inside become spaces");
Assert(WindowsErrorText.Clean("  ") == null && WindowsErrorText.Clean(null) == null, "an empty message is none");
var longText = WindowsErrorText.Clean(new string('x', 400))!;
Assert(longText.Length == 300 && longText.EndsWith("..."), "a long message is cut at 300 characters");
Assert(WindowsErrorText.For(0) == null, "no message for code 0");
if (!OperatingSystem.IsWindows()) Assert(WindowsErrorText.For(unchecked((int)0x80070005)) == null, "no message off Windows");
var withText = JsonDocument.Parse(r1.ToJson()).RootElement.GetProperty("details").GetProperty("KB5136489");
Assert(withText.TryGetProperty("hresult_text", out var textProp) && (textProp.ValueKind == JsonValueKind.Null || OperatingSystem.IsWindows()), "the JSON has Windows' message (null off Windows)");
Assert(JsonDocument.Parse(r1.ToJson()).RootElement.GetProperty("details").GetProperty("KB890830").GetProperty("hresult_text").ValueKind == JsonValueKind.Null, "no message for a success");

// --- The Windows Update search's time limit (UpdateSearchWait): a stop is not a time-out ---
Assert(await UpdateSearchWait.WaitAsync(Task.CompletedTask, TimeSpan.FromMinutes(20), CancellationToken.None) == UpdateSearchWait.Ending.Finished,
    "a search that finished: finished");
var hanging = new TaskCompletionSource().Task;
Assert(await UpdateSearchWait.WaitAsync(hanging, TimeSpan.FromMilliseconds(50), CancellationToken.None) == UpdateSearchWait.Ending.TimedOut,
    "the time limit ran out: timed out");
Assert(UpdateSearchWait.TimedOutError(TimeSpan.FromMinutes(20)) == "Windows Update search did not finish within 20 min", "the time-out's error names the limit");
using (var stopping = new CancellationTokenSource(TimeSpan.FromMilliseconds(50)))
{
    var waited = System.Diagnostics.Stopwatch.StartNew();
    Assert(await UpdateSearchWait.WaitAsync(hanging, TimeSpan.FromMinutes(20), stopping.Token) == UpdateSearchWait.Ending.Stopping
           && waited.Elapsed < TimeSpan.FromSeconds(10), "the agent stops 5 s into the search: stopping, at once - not \"did not finish within 20 min\"");
}
Assert(UpdateSearchWait.StoppingMessage(5.123) == "Windows Update search cancelled after 5.1 s: the agent is stopping", "the stop's log line");

Console.WriteLine("Patch install result tests passed");

static void Assert(bool condition, string message)
{
    if (!condition) throw new Exception($"FAILED: {message}");
    Console.WriteLine($"ok - {message}");
}

public class FakeIdentity { public object? UpdateID { get; set; } }
public class FakeCategory { public object? Name { get; set; } public object? Type { get; set; } public object? CategoryID { get; set; } }
/// <summary>A category whose ID cannot be read (the name can)</summary>
public class ThrowingCategory
{
    public object CategoryID => throw new System.Runtime.InteropServices.COMException("id");
    public object Type => throw new System.Runtime.InteropServices.COMException("type");
    public string Name => "Drivers";
}
public class FakeBehavior { public object? RebootBehavior { get; set; } }
public class FakeUpdate
{
    public object? Title { get; set; }
    public object? Description { get; set; }
    public object? MsrcSeverity { get; set; }
    public FakeIdentity? Identity { get; set; }
    public object[] Categories { get; set; } = Array.Empty<object>();
    public object MaxDownloadSize { get; set; } = 0m;
    public object IsMandatory { get; set; } = false;
    public object AutoSelectOnWebSites { get; set; } = false;
    public FakeBehavior? InstallationBehavior { get; set; }
    public string[] SupersededUpdateIDs { get; set; } = Array.Empty<string>();
    public string[] KBArticleIDs { get; set; } = Array.Empty<string>();
}
/// <summary>A driver update (IWindowsDriverUpdate's properties on the same object)</summary>
public class FakeDriverUpdate : FakeUpdate
{
    public object? DriverHardwareID { get; set; }
    public object? DriverModel { get; set; }
    public object? DriverClass { get; set; }
    public object? DriverProvider { get; set; }
    public object? DriverVerDate { get; set; }
}
/// <summary>A COM object whose optional properties fail (as some do on real systems)</summary>
public class ThrowingUpdate
{
    public string Title => "Defender platform";
    public FakeIdentity Identity => new() { UpdateID = "0a1b2c3d4e5f" };
    public string Description => throw new System.Runtime.InteropServices.COMException("0x80240007");
    public string MsrcSeverity => throw new InvalidCastException();
    public object Categories => throw new System.Runtime.InteropServices.COMException("categories");
    public object MaxDownloadSize => throw new System.Runtime.InteropServices.COMException("size");
    public object IsMandatory => throw new NotSupportedException();
    public object AutoSelectOnWebSites => throw new NotSupportedException();
    public object InstallationBehavior => throw new System.Runtime.InteropServices.COMException("behavior");
    public object SupersededUpdateIDs => throw new System.Runtime.InteropServices.COMException("superseded");
    public object KBArticleIDs => throw new System.Runtime.InteropServices.COMException("kb");
}
/// <summary>A driver whose device properties fail</summary>
public class ThrowingDriver : FakeUpdate
{
    public ThrowingDriver()
    {
        Title = "Dell Inc. - Firmware - 0.1.31.0";
        Identity = new FakeIdentity { UpdateID = "cc000001-1111-4222-8333-944455556666" };
        Categories = new object[] { new FakeCategory { CategoryID = UpdateClassifications.Drivers } };
    }
    public object DriverHardwareID => throw new System.Runtime.InteropServices.COMException("hw");
    public object DriverModel => "Firmware";
    public object DriverClass => throw new System.Runtime.InteropServices.COMException("class");
    public object DriverProvider => throw new NotSupportedException();
    public object DriverVerDate => throw new System.Runtime.InteropServices.COMException("date");
}
