using System.Linq;
using System;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using OctofleetAgent.Installer.CustomActions;

// Regression runner for the MSI's service-config.json handling (installer/CustomActions/ConfigFile.cs).
internal static class Program
{
    private static int failures;

    private static void Assert(bool condition, string description)
    {
        Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
        if (!condition) failures++;
    }

    private static Dictionary<string, object> Read(string json) =>
        (Dictionary<string, object>)new JavaScriptSerializer().DeserializeObject(json);

    private static bool Throws(Action action)
    {
        try { action(); return false; }
        catch (ArgumentException) { return true; }
    }

    private static int Main()
    {
        bool replaced;

        // --- DeleteConfigFolderAt: deletes exactly <ProgramData>\Octofleet, nothing else ---
        var fakeProgramData = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "octo-ca-" + Guid.NewGuid().ToString("N"));
        var octoDir = System.IO.Path.Combine(fakeProgramData, "Octofleet");
        var otherDir = System.IO.Path.Combine(fakeProgramData, "Other");
        System.IO.Directory.CreateDirectory(System.IO.Path.Combine(octoDir, "extract", "OctofleetAgent.Service", "x1"));
        System.IO.Directory.CreateDirectory(otherDir);
        var readOnly = System.IO.Path.Combine(octoDir, "extract", "OctofleetAgent.Service", "x1", "a.dll");
        System.IO.File.WriteAllText(System.IO.Path.Combine(octoDir, "service-config.json"), "{}");
        System.IO.File.WriteAllText(readOnly, "x");
        System.IO.File.SetAttributes(readOnly, System.IO.FileAttributes.ReadOnly);
        Assert(CustomActions.DeleteConfigFolderAt("", fakeProgramData).Contains("nothing deleted") && System.IO.Directory.Exists(octoDir),
            "an empty CONFIGDIR deletes nothing");
        Assert(CustomActions.DeleteConfigFolderAt(fakeProgramData, fakeProgramData).Contains("nothing deleted") && System.IO.Directory.Exists(otherDir),
            "ProgramData itself is never deleted");
        Assert(CustomActions.DeleteConfigFolderAt(otherDir, fakeProgramData).Contains("nothing deleted") && System.IO.Directory.Exists(otherDir),
            "another folder is never deleted");
        Assert(CustomActions.DeleteConfigFolderAt(octoDir + "\\", fakeProgramData).StartsWith("deleted") && !System.IO.Directory.Exists(octoDir)
               && System.IO.Directory.Exists(otherDir),
            "<ProgramData>\\Octofleet is deleted with its subfolders and read-only files (trailing backslash ok)");
        Assert(CustomActions.DeleteConfigFolderAt(octoDir, fakeProgramData).Contains("does not exist"), "a missing folder is fine");
        System.IO.Directory.Delete(fakeProgramData, true);

        // --- SayGoodbye: the call service-config.json describes; nothing without a secret, URL or key ---
        string why;
        var call = CustomActions.GoodbyeCall.From(
            "{\"InventoryApiUrl\":\"https://octofleet.example.com/\",\"InventoryApiKeyProtected\":\"dpapi:AAAA\",\"GoodbyeSecretProtected\":\"dpapi:BBBB\"}",
            "SRV-01", out why);
        Assert(call != null && call.Url == "https://octofleet.example.com/api/v1/agent/removed/win-srv-01"
               && call.Key == "dpapi:AAAA" && call.SecretProtected == "dpapi:BBBB" && why == null,
            "the goodbye goes to win-<computer> with the stored key and secret");
        Assert(CustomActions.GoodbyeCall.From("{\"InventoryApiUrl\":\"https://octofleet.example.com\",\"InventoryApiKey\":\"k\"}", "SRV-01", out why) == null
               && why.Contains("no goodbye secret"), "an agent without a goodbye secret (older agent or server) sends nothing");
        Assert(CustomActions.GoodbyeCall.From("{\"GoodbyeSecretProtected\":\"dpapi:BBBB\",\"InventoryApiKey\":\"k\"}", "SRV-01", out why) == null
               && why.Contains("no server"), "no server configured: nothing sent");
        Assert(CustomActions.GoodbyeCall.From("not json", "SRV-01", out why) == null && why.Contains("not readable"),
            "an unreadable configuration sends nothing");
        Assert(CustomActions.Reveal("plain-key") == "plain-key" && CustomActions.Reveal("dpapi:not-base64") == null,
            "a plain key is used as it is; an undecryptable value is none");
        Assert(CustomActions.Goodbye("", TimeSpan.FromSeconds(1)).Contains("nothing sent"), "no configuration folder: nothing sent");

        // --- New install: only the passed values ---
        var created = Read(ConfigFile.Merge(null, "https://octofleet.example.com/", " key-123 ", "", "", out replaced));
        Assert(created.Count == 2 && (string)created["InventoryApiUrl"] == "https://octofleet.example.com"
               && (string)created["InventoryApiKey"] == "key-123" && !replaced,
            "new config: server URL (without trailing slash) and key, nothing else");

        var full = Read(ConfigFile.Merge("", "http://10.0.0.5:8080", "k", "Kiosk 1", "120", out replaced));
        Assert((string)full["DisplayName"] == "Kiosk 1" && (int)full["ScheduledPushIntervalMinutes"] == 120,
            "display name and push interval (minutes, as a number)");

        // --- Upgrade/repair with properties: the rest of the config stays ---
        const string existing = @"{
  ""InventoryApiUrl"": ""http://old:8080"",
  ""InventoryApiKey"": """",
  ""InventoryApiKeyProtected"": ""dpapi:AAAA"",
  ""DisplayName"": ""PC-1"",
  ""ScheduledPushIntervalMinutes"": 30,
  ""PendingId"": null,
  ""UpdateFallbackToGitHub"": false
}";
        var urlOnly = Read(ConfigFile.Merge(existing, "https://new.example.com", "", "", "", out replaced));
        Assert((string)urlOnly["InventoryApiUrl"] == "https://new.example.com", "SERVER_URL replaces the server URL");
        Assert((string)urlOnly["InventoryApiKeyProtected"] == "dpapi:AAAA" && (string)urlOnly["DisplayName"] == "PC-1"
               && (int)urlOnly["ScheduledPushIntervalMinutes"] == 30 && (bool)urlOnly["UpdateFallbackToGitHub"] == false
               && urlOnly.ContainsKey("PendingId"),
            "values that are not passed stay (encrypted key, name, interval, other settings)");

        var newKey = Read(ConfigFile.Merge(existing, "", "new-key", "", "", out replaced));
        Assert((string)newKey["InventoryApiKey"] == "new-key" && !newKey.ContainsKey("InventoryApiKeyProtected")
               && (string)newKey["InventoryApiUrl"] == "http://old:8080",
            "API_KEY replaces the encrypted key (the service encrypts the new one)");

        var enrolled = Read(ConfigFile.Merge(existing, "https://octofleet.example.com", "", "", "",
            "one-time-token", out replaced));
        Assert((string)enrolled["DiscoveryUrl"] == "https://octofleet.example.com"
               && (string)enrolled["EnrollmentToken"] == "one-time-token"
               && !enrolled.ContainsKey("InventoryApiKey")
               && !enrolled.ContainsKey("InventoryApiKeyProtected")
               && !enrolled.ContainsKey("InventoryApiUrl"),
            "ENROLL_TOKEN starts registration and clears an older fleet key");
        Assert(Throws(() => ConfigFile.Merge(null, "https://octofleet.example.com", "key", "", "",
            "token", out replaced)), "API_KEY and ENROLL_TOKEN together are rejected");
        Assert(Throws(() => ConfigFile.Merge(null, "", "", "", "",
            "token", out replaced)), "ENROLL_TOKEN requires SERVER_URL");

        // --- The agent reads keys case-insensitively: no second spelling may survive ---
        var mixedCase = Read(ConfigFile.Merge(@"{""inventoryApiUrl"":""http://old"",""displayname"":""x""}",
            "https://new", "", "Y", "", out replaced));
        Assert(mixedCase.Count == 2 && (string)mixedCase["InventoryApiUrl"] == "https://new" && (string)mixedCase["DisplayName"] == "Y",
            "other spellings of a key are replaced");

        // --- A broken file is replaced when values are passed ---
        foreach (var broken in new[] { "{ not json", "[1,2]", "\"text\"" })
        {
            var result = Read(ConfigFile.Merge(broken, "https://new", "k", "", "", out replaced));
            Assert(replaced && result.Count == 2, $"invalid config is replaced: {broken}");
        }

        // --- Invalid values fail the installation instead of writing a broken config ---
        Assert(Throws(() => ConfigFile.Merge(null, "octofleet.example.com", "k", "", "", out replaced)), "SERVER_URL without scheme is rejected");
        Assert(Throws(() => ConfigFile.Merge(null, "ftp://octofleet", "k", "", "", out replaced)), "SERVER_URL with another scheme is rejected");
        foreach (var interval in new[] { "0", "-5", "abc", "1.5", "99999999999" })
            Assert(Throws(() => ConfigFile.Merge(null, "", "", "", interval, out replaced)), $"PUSH_INTERVAL '{interval}' is rejected");

        // --- Characters that need escaping survive the round trip ---
        var escaped = Read(ConfigFile.Merge(null, "", "a\"b\\c", "Büro \"3\"", "", out replaced));
        Assert((string)escaped["InventoryApiKey"] == "a\"b\\c" && (string)escaped["DisplayName"] == "Büro \"3\"",
            "quotes, backslashes and umlauts are written as valid JSON");

        // The properties reach WriteConfigFile whole: ";" and "=" inside a value are escaped by CustomActionData
        // (the former SetProperty template cut DISPLAY_NAME="MSI test; room 2" to "MSI test" - seen on a VM)
        var props = new Dictionary<string, string> {
            ["SERVER_URL"] = "https://octofleet.example.com/a;b", ["API_KEY"] = "k=1;2", ["DISPLAY_NAME"] = "MSI test; room 2",
            ["PUSH_INTERVAL"] = "", ["ENROLL_TOKEN"] = "one;time=token", ["CONFIGDIR"] = @"C:\ProgramData\Octofleet\" };
        var passed = new WixToolset.Dtf.WindowsInstaller.CustomActionData(
            OctofleetAgent.Installer.CustomActions.CustomActions.BuildData(n => props.ContainsKey(n) ? props[n] : null).ToString());
        Assert(props.All(p => passed[p.Key] == p.Value), "every property reaches the deferred action unchanged, with ; and = in values");
        Assert(OctofleetAgent.Installer.CustomActions.CustomActions.BuildData(n => null)["DISPLAY_NAME"] == "",
            "an unset property is passed as empty, not missing");

        // The custom action must run on Windows without .NET 3.5 (Windows 11, Server 2025 as delivered): its
        // CustomAction.config names the 4.0 runtime and the project packs it (released MSIs up to 0.9.2 failed with
        // 1603, "Failed to get requested CLR info. Error code 0x80131700")
        var repo = new System.IO.DirectoryInfo(AppContext.BaseDirectory);
        while (repo != null && !System.IO.Directory.Exists(System.IO.Path.Combine(repo.FullName, "installer", "CustomActions"))) repo = repo.Parent;
        Assert(repo != null, "the repository's installer folder is found");
        if (repo != null)
        {
            var caDir = System.IO.Path.Combine(repo.FullName, "installer", "CustomActions");
            var configPath = System.IO.Path.Combine(caDir, "CustomAction.config");
            Assert(System.IO.File.Exists(configPath), "installer/CustomActions/CustomAction.config exists");
            if (System.IO.File.Exists(configPath))
            {
                var config = System.Xml.Linq.XDocument.Load(configPath);
                var runtimes = config.Descendants("supportedRuntime").Select(e => (string)e.Attribute("version")).ToList();
                Assert(runtimes.Count > 0 && runtimes[0] == "v4.0", "CustomAction.config asks for the .NET Framework 4 runtime first");
            }
            var csproj = System.Xml.Linq.XDocument.Load(System.IO.Path.Combine(caDir, "CustomActions.csproj"));
            Assert(csproj.Descendants().Any(e => e.Name.LocalName == "Content" && (string)e.Attribute("Include") == "CustomAction.config"),
                "the custom action project packs CustomAction.config (Content item)");

            // The setup dialog for a double-click (ServerDlg): only on a first install with full UI that did not
            // get both values; silent/basic installs (/qn, /qb) never run the UI sequence. API_KEY stays hidden.
            var installerDir = System.IO.Path.Combine(repo.FullName, "installer");
            var wxs = System.Xml.Linq.XDocument.Load(System.IO.Path.Combine(installerDir, "Package.wxs"));
            System.Xml.Linq.XElement Find(string local, string id) =>
                wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == local && (string)e.Attribute("Id") == id);
            Assert(wxs.Descendants().Any(e => e.Name.LocalName == "UIRef" && (string)e.Attribute("Id") == "OctofleetUI")
                && Find("UI", "OctofleetUI") != null, "the MSI uses its own UI set OctofleetUI");
            Assert(wxs.Descendants().Any(e => e.Name.LocalName == "UIRef" && (string)e.Attribute("Id") == "WixUI_ErrorProgressText"),
                "the progress page gets its texts (WixUI_ErrorProgressText), not the raw [1]/[9]/[6] template");
            var ask = wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "SetProperty" && (string)e.Attribute("Id") == "OCTO_ASK_SERVER");
            var condition = (string)ask?.Attribute("Condition") ?? "";
            Assert(ask != null && condition.Contains("NOT Installed") && condition.Contains("NOT WIX_UPGRADE_DETECTED")
                && condition.Contains("NOT AGENT_SERVICE") && condition.Contains("NOT OLDER_AGENT_SERVICE")
                && condition.Contains("NOT (SERVER_URL AND (API_KEY OR ENROLL_TOKEN))") && !condition.Contains("EXISTING_CONFIG"),
                "ServerDlg only on a first install without a key or enrollment token");
            // The setup pages run before the UAC prompt: C:\ProgramData\Octofleet is not readable there, the service key is
            Assert(new[] { "AGENT_SERVICE", "OLDER_AGENT_SERVICE" }.All(id => Find("Property", id)?.Elements()
                    .Any(e => e.Name.LocalName == "RegistrySearch" && ((string)e.Attribute("Key") ?? "").StartsWith(@"SYSTEM\CurrentControlSet\Services\")) == true),
                "a script install is found by its service key (readable without admin rights), not by the config file");

            // A real uninstall deletes the config folder; the old version's uninstall in an upgrade and KEEP_CONFIG=1 keep it
            var deleteStep = wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "Custom" && (string)e.Attribute("Action") == "DeleteConfigFolder");
            var deleteCondition = (string)deleteStep?.Attribute("Condition") ?? "";
            Assert(deleteStep != null && deleteCondition.Contains("REMOVE~=\"ALL\"") && deleteCondition.Contains("NOT UPGRADINGPRODUCTCODE")
                && deleteCondition.Contains("NOT KEEP_CONFIG") && (string)deleteStep.Attribute("Before") == "InstallFinalize",
                "DeleteConfigFolder runs on a real uninstall only (not in an upgrade, not with KEEP_CONFIG), at the end");
            var deleteAction = Find("CustomAction", "DeleteConfigFolder");
            Assert(deleteAction != null && (string)deleteAction.Attribute("Execute") == "deferred" && (string)deleteAction.Attribute("Impersonate") == "no"
                && (string)deleteAction.Attribute("Return") == "ignore",
                "DeleteConfigFolder runs as SYSTEM and never fails the uninstall");
            var deleteData = wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "SetProperty" && (string)e.Attribute("Id") == "DeleteConfigFolder");
            Assert(deleteData != null && (string)deleteData.Attribute("Value") == "[CONFIGDIR]" && (string)deleteData.Attribute("Condition") == deleteCondition,
                "DeleteConfigFolder gets CONFIGDIR under the same condition");
            Assert(Find("Property", "KEEP_CONFIG") != null && (string)Find("Property", "KEEP_CONFIG").Attribute("Secure") == "yes",
                "KEEP_CONFIG is a secure public property (kept in managed installs)");
            Assert(ask != null && (string)ask.Attribute("Sequence") == "ui",
                "OCTO_ASK_SERVER is set in the UI sequence only (no dialog for /qn or /qb installs)");
            System.Xml.Linq.XElement Pub(string dialog, string control, string value) =>
                wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "Publish" && (string)e.Attribute("Dialog") == dialog
                    && (string)e.Attribute("Control") == control && (string)e.Attribute("Value") == value);
            var toServer = Pub("LicenseAgreementDlg", "Next", "ServerDlg");
            Assert(toServer != null && ((string)toServer.Attribute("Condition") ?? "").Contains("LicenseAccepted")
                && ((string)toServer.Attribute("Condition") ?? "").Contains("OCTO_ASK_SERVER"),
                "the license page comes first and leads to ServerDlg once accepted");
            Assert(Pub("VerifyReadyDlg", "Back", "ServerDlg") != null, "Back on the ready page returns to ServerDlg");
            var serverBack = wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "Control" && (string)e.Attribute("Id") == "Back"
                && e.Parent != null && (string)e.Parent.Attribute("Id") == "ServerDlg");
            Assert(serverBack?.Elements().Any(e => (string)e.Attribute("Value") == "LicenseAgreementDlg") == true,
                "Back on ServerDlg returns to the license page (a typo can be fixed)");
            var keyEdit = wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "Control" && (string)e.Attribute("Property") == "API_KEY");
            Assert(keyEdit != null && (string)keyEdit.Attribute("Password") == "yes", "the agent key field shows no characters");
            var apiKey = Find("Property", "API_KEY");
            Assert(apiKey != null && (string)apiKey.Attribute("Hidden") == "yes" && (string)apiKey.Attribute("Secure") == "yes",
                "API_KEY stays hidden (not logged) and secure");
            var enrollToken = Find("Property", "ENROLL_TOKEN");
            Assert(enrollToken != null && (string)enrollToken.Attribute("Hidden") == "yes" && (string)enrollToken.Attribute("Secure") == "yes",
                "ENROLL_TOKEN stays hidden (not logged) and secure");
            foreach (var name in new[] { "SERVER_URL", "API_KEY" })
                Assert(wxs.Descendants().Any(e => e.Name.LocalName == "Control" && (string)e.Attribute("Property") == name), $"the dialog sets {name}");
            // DISPLAY_NAME does not change the name in the console (the server shows the computer name): not offered in the dialog
            Assert(!wxs.Descendants().Any(e => e.Name.LocalName == "Control" && (string)e.Attribute("Property") == "DISPLAY_NAME"),
                "the dialog has no display name field");
            var next = wxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "Control" && (string)e.Attribute("Id") == "Next"
                && e.Parent != null && (string)e.Parent.Attribute("Id") == "ServerDlg");
            var leave = next?.Elements().FirstOrDefault(e => (string)e.Attribute("Event") == "NewDialog" && (string)e.Attribute("Value") == "VerifyReadyDlg");
            Assert(leave != null && ((string)leave.Attribute("Condition") ?? "").Contains("~<< \"http://\""),
                "Next continues only with a server URL starting with http:// or https:// and a key");
            Assert(System.IO.File.Exists(System.IO.Path.Combine(installerDir, "License.rtf")), "the license page has installer/License.rtf");
            var wixproj = System.Xml.Linq.XDocument.Load(System.IO.Path.Combine(installerDir, "OctofleetAgent.Installer.wixproj"));
            var ui = wixproj.Descendants().FirstOrDefault(e => e.Name.LocalName == "PackageReference" && (string)e.Attribute("Include") == "WixToolset.UI.wixext");
            Assert(ui != null && ((string)ui.Attribute("Version") ?? "").StartsWith("5."), "WixToolset.UI.wixext stays on WiX v5 (#332)");
            // The service is started without waiting: a slow first start (Defender scanning the new exe) must not
            // roll back the install; stopping and removing still wait, so files are replaced only after it stopped.
            var startWxs = System.Xml.Linq.XDocument.Load(System.IO.Path.Combine(repo.FullName, "installer", "Package.wxs"));
            var controls = startWxs.Descendants().Where(e => e.Name.LocalName == "ServiceControl" && (string)e.Attribute("Name") == "OctofleetNodeAgent").ToList();
            Assert(controls.Any(e => (string)e.Attribute("Start") == "install" && (string)e.Attribute("Wait") == "no")
                && !controls.Any(e => e.Attribute("Start") != null && (string)e.Attribute("Wait") != "no"),
                "the service is started without waiting (a slow first start does not roll back the install)");
            Assert(controls.Any(e => (string)e.Attribute("Stop") == "both" && (string)e.Attribute("Remove") == "both" && (string)e.Attribute("Wait") == "yes"),
                "stop and remove still wait for the service (files are replaced only after it stopped)");
            // A failed upgrade restores the old version: its removal is in the same transaction as the install
            var majorUpgrade = startWxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "MajorUpgrade");
            Assert(majorUpgrade != null && (string)majorUpgrade.Attribute("Schedule") == "afterInstallInitialize",
                "MajorUpgrade removes the old version inside the install transaction (a failed upgrade rolls it back)");
            // A failure after the service start: the rollback stops the new agent first (StartServices has no rollback stop with Wait="no")
            var rollbackCa = startWxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "CustomAction" && (string)e.Attribute("Id") == "StopAgentOnRollback");
            Assert(rollbackCa != null && (string)rollbackCa.Attribute("Execute") == "rollback" && (string)rollbackCa.Attribute("Impersonate") == "no"
                && (string)rollbackCa.Attribute("Return") == "ignore" && (string)rollbackCa.Attribute("DllEntry") == "StopAgentOnRollback",
                "StopAgentOnRollback is a rollback action as SYSTEM that never fails the rollback");
            var rollbackStep = startWxs.Descendants().FirstOrDefault(e => e.Name.LocalName == "Custom" && (string)e.Attribute("Action") == "StopAgentOnRollback");
            Assert(rollbackStep != null && (string)rollbackStep.Attribute("After") == "StartServices"
                && ((string)rollbackStep.Attribute("Condition") ?? "").Contains("NOT REMOVE"),
                "StopAgentOnRollback is scheduled right after StartServices, on install and upgrade");
        }

        // --- StopAgentOnRollback: what it does with the agent service ---
        Assert(CustomActions.Plan(System.ServiceProcess.ServiceControllerStatus.Running, 4242, "OctofleetAgent.Service") == CustomActions.StopStep.Stop,
            "a running agent gets a stop control first");
        Assert(CustomActions.Plan(System.ServiceProcess.ServiceControllerStatus.Paused, 4242, "octofleetagent.service") == CustomActions.StopStep.Stop,
            "a paused agent gets a stop control (process name case ignored)");
        Assert(CustomActions.Plan(System.ServiceProcess.ServiceControllerStatus.StartPending, 4242, "OctofleetAgent.Service") == CustomActions.StopStep.Kill,
            "an agent still starting (cannot take a stop) is ended");
        Assert(CustomActions.Plan(System.ServiceProcess.ServiceControllerStatus.StopPending, 4242, "OctofleetAgent.Service") == CustomActions.StopStep.Kill,
            "an agent hanging in stop pending is ended");
        Assert(CustomActions.Plan(System.ServiceProcess.ServiceControllerStatus.Stopped, 0, null) == CustomActions.StopStep.Nothing,
            "a stopped agent is left alone");
        Assert(CustomActions.Plan(System.ServiceProcess.ServiceControllerStatus.Running, 4242, "svchost") == CustomActions.StopStep.Nothing,
            "a process that is not the agent's exe is never ended");
        Assert(CustomActions.Plan(null, 4242, "OctofleetAgent.Service") == CustomActions.StopStep.Nothing,
            "no service installed: nothing to do");

        Console.WriteLine(failures == 0 ? "All installer config tests passed" : $"{failures} installer config test(s) failed");
        return failures == 0 ? 0 : 1;
    }
}
