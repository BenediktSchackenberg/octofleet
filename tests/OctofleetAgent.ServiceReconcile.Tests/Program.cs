using System.Text.Json;
using OctofleetAgent.Service;

// The service_reconcile job (JobPoller -> ServiceReconcilePlan): the Windows agent reads the job the server
// creates (POST /api/v1/services/{id}/reconcile, backend/routers/services_mgmt.py), fails a job without a
// service definition instead of reporting success with nothing done, refuses package names that are not
// plain package ids, and bounds the work by the job's time limit.

var failures = 0;
void Check(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

JsonElement Json(string text) => JsonDocument.Parse(text).RootElement;

// The job exactly as services_mgmt.py builds it (json.dumps of job_data; configTemplate is the text column).
string ServerJob(string requiredPackages = "[\"7zip\", \"Git.Git\"]", string configTemplate = "null",
                 string healthCheck = "{}", string configValues = "{}") => $$"""
{"type": "service_reconcile",
 "serviceDefinition": {"serviceId": "6f1c2a8e-0d43-4c55-9b8e-3d7a1f2b9c01", "serviceName": "web-01",
   "className": "iis-web", "serviceType": "single", "requiredPackages": {{requiredPackages}},
   "configTemplate": {{configTemplate}}, "configValues": {{configValues}}, "healthCheck": {{healthCheck}},
   "desiredStateVersion": 3},
 "role": "primary", "assignmentId": "0b5e9a7c-6a0e-4a9c-8d0e-2c1f3e4d5a6b"}
""";

// --- winget and Chocolatey for the SYSTEM account (not on its PATH) ---
{
    var pf = Path.Combine("pf");
    string App(string v, string arch) => Path.Combine(pf, "WindowsApps", $"Microsoft.DesktopAppInstaller_{v}_{arch}__8wekyb3d8bbwe");
    var dirs = new[] { App("1.9.25200.0", "x64"), App("1.29.380.0", "x64"), App("1.30.1.0", "arm64"),
                       Path.Combine(pf, "WindowsApps", "Microsoft.WindowsTerminal_1.21.0.0_x64__8wekyb3d8bbwe") };
    var exes = new HashSet<string>(dirs.Select(d => Path.Combine(d, "winget.exe")));
    Check(PackageManagerPaths.Winget(pf, "x64", _ => dirs, exes.Contains) == Path.Combine(App("1.29.380.0", "x64"), "winget.exe"),
          "winget: the newest App Installer for x64 by version number (1.29 over 1.9), not arm64 or another app");
    Check(PackageManagerPaths.Winget(pf, "arm64", _ => dirs, exes.Contains) == Path.Combine(App("1.30.1.0", "arm64"), "winget.exe"),
          "winget: arm64 machine takes the arm64 package");
    Check(PackageManagerPaths.Winget(pf, "x64", _ => dirs, p => p.Contains("1.9.25200.0")) == Path.Combine(App("1.9.25200.0", "x64"), "winget.exe"),
          "winget: a package folder without winget.exe is skipped");
    Check(PackageManagerPaths.Winget(pf, "x64", _ => Array.Empty<string>(), _ => false) == "winget.exe",
          "winget: none installed -> plain name (PATH), the job reports it as missing");
    Check(PackageManagerPaths.Winget(pf, "x64", _ => throw new UnauthorizedAccessException(), _ => true) == "winget.exe",
          "winget: WindowsApps not readable -> plain name, no exception");
    Check(PackageManagerPaths.Winget(pf, "x64", _ => new[] { Path.Combine(pf, "WindowsApps", "Microsoft.DesktopAppInstaller_x64__8wekyb3d8bbwe") }, _ => true) == "winget.exe",
          "winget: a folder name without a version is ignored");
    // winget from WindowsApps needs its folder and the VCLibs frameworks on PATH (else 0xC0000135)
    string Fw(string name, string v, string arch) => Path.Combine(pf, "WindowsApps", $"{name}_{v}_{arch}__8wekyb3d8bbwe");
    var fws = dirs.Concat(new[] { Fw("Microsoft.VCLibs.140.00.UWPDesktop", "14.0.33519.0", "x64"),
        Fw("Microsoft.VCLibs.140.00.UWPDesktop", "14.0.30704.0", "x64"), Fw("Microsoft.VCLibs.140.00.UWPDesktop", "14.0.33519.0", "x86"),
        Fw("Microsoft.VCLibs.140.00", "14.0.33519.0", "x64") }).ToArray();
    var winget = Path.Combine(App("1.29.380.0", "x64"), "winget.exe");
    Check(PackageManagerPaths.WingetSearchPath(winget, "x64", _ => fws).SequenceEqual(new[] { App("1.29.380.0", "x64"),
              Fw("Microsoft.VCLibs.140.00.UWPDesktop", "14.0.33519.0", "x64"), Fw("Microsoft.VCLibs.140.00", "14.0.33519.0", "x64") }),
          "winget PATH: own folder, newest UWPDesktop and VCLibs for x64 (not x86, not the older one)");
    Check(PackageManagerPaths.WingetSearchPath(winget, "x64", _ => throw new UnauthorizedAccessException()).SequenceEqual(new[] { App("1.29.380.0", "x64") }),
          "winget PATH: WindowsApps not readable -> own folder only, no exception");
    Check(PackageManagerPaths.WingetSearchPath("winget.exe", "x64", _ => fws).Count == 0, "winget PATH: plain name -> nothing changed");
    Check(PackageManagerPaths.WingetSearchPath(Path.Combine("c", "bin", "choco.exe"), "x64", _ => fws).Count == 0, "winget PATH: choco -> nothing changed");
    var psiW = new System.Diagnostics.ProcessStartInfo("powershell.exe");
    PackageManagerPaths.ApplyWingetSearchPath(psiW, winget, "x64", _ => fws);
    Check(psiW.WorkingDirectory == App("1.29.380.0", "x64")
          && psiW.Environment["PATH"]!.StartsWith(App("1.29.380.0", "x64") + Path.PathSeparator + Fw("Microsoft.VCLibs.140.00.UWPDesktop", "14.0.33519.0", "x64")),
          "remediation: the PowerShell that runs winget gets the winget and VCLibs folders first on PATH");
    var psiC = new System.Diagnostics.ProcessStartInfo("powershell.exe");
    var pathBefore = psiC.Environment["PATH"];
    PackageManagerPaths.ApplyWingetSearchPath(psiC, "winget.exe", "x64", _ => fws);
    Check(psiC.WorkingDirectory == "" && psiC.Environment["PATH"] == pathBefore, "remediation: no WindowsApps winget -> PATH unchanged");
    var pd = Path.Combine("pd");
    Check(PackageManagerPaths.Choco(null, pd, p => p == Path.Combine(pd, "chocolatey", "bin", "choco.exe")) == Path.Combine(pd, "chocolatey", "bin", "choco.exe"),
          "choco: %ProgramData%\\chocolatey\\bin");
    Check(PackageManagerPaths.Choco(Path.Combine("c"), pd, p => p == Path.Combine("c", "bin", "choco.exe")) == Path.Combine("c", "bin", "choco.exe"),
          "choco: %ChocolateyInstall% first");
    Check(PackageManagerPaths.Choco(null, pd, _ => false) == "choco.exe", "choco: not installed -> plain name");
}

// --- the server's job shape ---
var plan = ServiceReconcilePlan.Read(Json(ServerJob()), 300);
Check(plan.Error == null, "the server's job is read without error");
Check(plan.ServiceId == "6f1c2a8e-0d43-4c55-9b8e-3d7a1f2b9c01", "serviceId from serviceDefinition");
Check(plan.ServiceName == "web-01", "serviceName from serviceDefinition (not the top level)");
Check(plan.Role == "primary", "role from the top level");
Check(plan.Packages.SequenceEqual(new[] { "7zip", "Git.Git" }), "requiredPackages from serviceDefinition are installed");
Check(plan.DesiredStateVersion == 3, "desiredStateVersion is kept for the status report");
Check(plan.Files.Count == 0 && plan.Commands.Count == 0, "no configTemplate: no files, no commands");
Check(plan.Health == null, "empty healthCheck {}: no health check");

// The old Windows-only top-level shape is not read any more: nothing in the server creates it.
var old = ServiceReconcilePlan.Read(Json("""{"serviceName": "x", "role": "primary", "packages": ["7zip"]}"""), 300);
Check(old.Error != null && old.Packages.Count == 0, "the old top-level shape (packages, no serviceDefinition) fails");

// --- no serviceDefinition: fail, do not report success ---
foreach (var (payload, why) in new[]
{
    ("""{"type": "service_reconcile", "role": "primary"}""", "missing"),
    ("""{"type": "service_reconcile", "serviceDefinition": null}""", "null"),
    ("""{"type": "service_reconcile", "serviceDefinition": "web-01"}""", "a text"),
    ("""{"type": "service_reconcile", "serviceDefinition": ["web-01"]}""", "a list"),
    ("""{"type": "service_reconcile", "serviceDefinition": {"serviceName": "web-01"}}""", "without serviceId"),
    ("""["service_reconcile"]""", "payload is not an object"),
    ("""{}""", "empty payload"),
})
{
    var p = ServiceReconcilePlan.Read(Json(payload), 300);
    Check(p.Error != null && p.Packages.Count == 0 && p.Files.Count == 0, $"no service definition ({why}): the job fails, nothing runs");
}
Check(ServiceReconcilePlan.Read(Json("{}"), 300).Error!.Contains("serviceDefinition"), "the failure names serviceDefinition");

// --- requiredPackages: empty and missing are fine ---
Check(ServiceReconcilePlan.Read(Json(ServerJob("[]")), 300) is { Error: null, Packages.Count: 0 }, "requiredPackages []: fine, nothing to install");
Check(ServiceReconcilePlan.Read(Json(ServerJob("null")), 300) is { Error: null, Packages.Count: 0 }, "requiredPackages null: fine");
var noPackages = ServerJob().Replace("\"requiredPackages\": [\"7zip\", \"Git.Git\"],", "");
Check(!noPackages.Contains("requiredPackages") && ServiceReconcilePlan.Read(Json(noPackages), 300) is { Error: null, Packages.Count: 0 },
    "requiredPackages missing: fine");
Check(ServiceReconcilePlan.Read(Json(ServerJob("[\"7zip\", \"\", \"  \", \"7ZIP\"]")), 300).Packages.SequenceEqual(new[] { "7zip" }),
    "blank entries are dropped, duplicates installed once");
Check(ServiceReconcilePlan.Read(Json(ServerJob("\"7zip\"")), 300).Error != null, "requiredPackages that is not a list: fails");
Check(ServiceReconcilePlan.Read(Json(ServerJob("[7]")), 300).Error != null, "a package entry that is not a text: fails");

// --- package names: only plain package ids ---
foreach (var good in new[] { "7zip", "Git.Git", "notepadplusplus.install", "Microsoft.PowerShell", "dotnet-8.0-runtime", "Notepad++.Notepad++", "python3", "vcredist140" })
    Check(ServiceReconcilePlan.IsPlainPackageId(good) && ServiceReconcilePlan.Read(Json(ServerJob($"[\"{good}\"]")), 300).Error == null,
        $"plain package id accepted: {good}");
foreach (var bad in new[]
{
    "7zip -y --source=http://evil", "7zip & calc", "7zip; calc", "7zip | calc", "-source", "--override", "\\\"7zip\\\"", "'7zip'",
    "7zip`calc", "$(calc)", "%TEMP%", "7zip^&calc", "..\\\\x", "a/b", "C:\\\\x.msi", "7zip>out", "7zip\\n", " -y", "\\u00e9t\\u00e9",
    new string('a', 129),
})
{
    var p = ServiceReconcilePlan.Read(Json(ServerJob($"[\"7zip\", \"{bad}\"]")), 300);
    Check(p.Error != null && p.Error.Contains("Refused package name") && p.Packages.Count == 0,
        $"bad package name refused, nothing installed (not even the good one): {bad[..Math.Min(bad.Length, 30)]}");
}
Check(!ServiceReconcilePlan.IsPlainPackageId("7zip\n") && !ServiceReconcilePlan.IsPlainServiceName("W3SVC\n"), "a trailing line break is refused (no $ match before it)");
Check(!ServiceReconcilePlan.IsPlainPackageId(null) && !ServiceReconcilePlan.IsPlainPackageId(""), "null and empty are no package ids");
var threwChoco = false;
try { ServiceReconcilePlan.ChocoInstallArguments("7zip & calc"); } catch (ArgumentException) { threwChoco = true; }
var threwWinget = false;
try { ServiceReconcilePlan.WingetInstallArguments("-source"); } catch (ArgumentException) { threwWinget = true; }
Check(threwChoco && threwWinget, "the install argument lists refuse a bad id themselves");
Check(ServiceReconcilePlan.ChocoInstallArguments("7zip").SequenceEqual(new[] { "install", "7zip", "-y", "--no-progress" }),
    "choco: the id is one argument of its own");
Check(ServiceReconcilePlan.WingetInstallArguments("Git.Git").SequenceEqual(new[] { "install", "--id", "Git.Git", "--exact", "--silent",
    "--accept-package-agreements", "--accept-source-agreements" }), "winget: an exact id match, one argument of its own");
var many = "[" + string.Join(",", Enumerable.Range(1, ServiceReconcilePlan.MaxPackages + 1).Select(i => $"\"pkg{i}\"")) + "]";
Check(ServiceReconcilePlan.Read(Json(ServerJob(many)), 300).Error != null, $"more than {ServiceReconcilePlan.MaxPackages} packages: fails");

// --- the time limit is taken from the job ---
Check(ServiceReconcilePlan.Read(Json(ServerJob()), 900).TimeoutSeconds == 900, "time limit: the job's timeoutSeconds");
Check(ServiceReconcilePlan.Read(Json(ServerJob().Replace("\"role\":", "\"timeout\": 1200, \"role\":")), 900).TimeoutSeconds == 1200,
    "time limit: the payload's timeout wins over the job's");
Check(ServiceReconcilePlan.Read(Json(ServerJob().Replace("\"role\":", "\"timeoutSeconds\": 60, \"role\":")), 900).TimeoutSeconds == 60,
    "time limit: the payload's timeoutSeconds");
Check(ServiceReconcilePlan.Read(Json(ServerJob()), 0).TimeoutSeconds == ServiceReconcilePlan.DefaultTimeoutSeconds, "time limit: none given, the default");
Check(ServiceReconcilePlan.Read(Json(ServerJob()), -5).TimeoutSeconds == ServiceReconcilePlan.DefaultTimeoutSeconds, "time limit: negative, the default");
Check(ServiceReconcilePlan.Read(Json(ServerJob()), 999999).TimeoutSeconds == ServiceReconcilePlan.DefaultTimeoutSeconds, "time limit: over a day, the default");
Check(ServiceReconcilePlan.Read(Json(ServerJob().Replace("\"role\":", "\"timeout\": 0, \"role\":")), 900).TimeoutSeconds == 900,
    "time limit: payload timeout 0 is not used");
Check(ServiceReconcilePlan.Read(Json(ServerJob().Replace("\"role\":", "\"timeout\": \"999999\", \"role\":")), 900).TimeoutSeconds == 900,
    "time limit: a payload timeout that is a text is not used");

// --- configTemplate as the Linux agent reads it ---
var template = JsonSerializer.Serialize("""
{"files": [
   {"path": {"windows": "C:\\inetpub\\{{site|default:web}}\\app.conf", "linux": "/etc/app/app.conf"}, "content": "port={{port}}\nname={{ name }}\nmissing={{nope}}"},
   {"path": {"linux": "/etc/app/only-linux.conf"}, "content": "x"},
   {"path": "/etc/app/plain-linux.conf", "content": "x"},
   {"path": "D:\\data\\{{site}}.txt", "content": "{{port|default:80}}"}],
 "commands": {"linux": ["systemctl reload app"], "windows": ["Restart-Service W3SVC", "  "]}}
""");
var withConfig = ServiceReconcilePlan.Read(Json(ServerJob(configTemplate: template, configValues: """{"port": 8080, "name": "web", "site": "shop"}""")), 300);
Check(withConfig.Error == null, "configTemplate (JSON text, as stored) is read");
Check(withConfig.Files.Count == 2, "files with a Windows path are written");
Check(withConfig.Files[0].Path == "C:\\inetpub\\shop\\app.conf", "path.windows is used, {{key|default:..}} filled from configValues");
Check(withConfig.Files[0].Content == "port=8080\nname=web\nmissing={{nope}}", "content filled: numbers, {{ key }} with spaces; unknown keys stay");
Check(withConfig.Files[1].Content == "8080", "{{key|default:..}} takes the value when there is one");
Check(withConfig.SkippedFiles.SequenceEqual(new[] { "/etc/app/only-linux.conf", "/etc/app/plain-linux.conf" }), "Linux-only files are skipped and listed");
Check(withConfig.Commands.SequenceEqual(new[] { "Restart-Service W3SVC" }), "commands.windows are run (commands.linux are not)");
Check(ServiceReconcilePlan.Render("{{x|default:80}}", default) == "80", "no configValues: the default");
var asObject = ServiceReconcilePlan.Read(Json(ServerJob(configTemplate: """{"files": [{"path": "C:\\a.txt", "content": "a"}]}""")), 300);
Check(asObject.Error == null && asObject.Files.Count == 1, "configTemplate as an object is read too");
Check(ServiceReconcilePlan.Read(Json(ServerJob(configTemplate: "\"not json\"")), 300).Error != null, "configTemplate text that is not JSON: fails");
Check(ServiceReconcilePlan.Read(Json(ServerJob(configTemplate: "\"\"")), 300) is { Error: null, Files.Count: 0 }, "configTemplate empty text: nothing to apply");
foreach (var badPath in new[] { "app.conf", "inetpub\\\\app.conf", "C:\\\\a\\\\..\\\\..\\\\Windows\\\\x.dll", "C:\\\\a.txt:stream", "\\\\\\\\?\\\\C:\\\\x", "C:" })
    Check(ServiceReconcilePlan.Read(Json(ServerJob(configTemplate: JsonSerializer.Serialize($$"""{"files": [{"path": "{{badPath}}", "content": "a"}]}"""))), 300).Error != null,
        $"config file path refused: {badPath}");
Check(ServiceReconcilePlan.IsWindowsFullPath("\\\\fs01\\share\\app.conf"), "a UNC path is a full path");

// --- health check ---
var http = ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"type": "http", "port": "{{port}}", "path": "health", "expectedStatus": 204}""",
    configValues: """{"port": 8080}""")), 300).Health;
Check(http is { Type: "http", Port: 8080, Path: "/health", ExpectedStatus: 204 }, "http check: port from configValues, path, expected status");
Check(ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"type": "tcp", "port": 80}""")), 300).Health is { Type: "tcp", Port: 80 },
    "tcp check (the class default) is read");
Check(ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"port": 5432}""")), 300).Health is { Type: "tcp", Port: 5432 },
    "a check without type is tcp, as on Linux");
Check(ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"type": "service", "serviceName": "MSSQL$SQLEXPRESS"}""")), 300).Health is
    { Type: "service", ServiceName: "MSSQL$SQLEXPRESS" }, "service check: the Windows service name");
Check(ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"type": "service", "serviceName": "x'; Stop-Computer"}""")), 300).Error != null,
    "service check with a name that is not a service name: fails");
Check(ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"type": "tcp", "port": "http"}""")), 300).Error != null, "a port that is no number: fails");
Check(ServiceReconcilePlan.Read(Json(ServerJob(healthCheck: """{"type": "ping"}""")), 300).Error != null, "unknown check type: fails");

// --- what is reported to the server ---
Check(ServiceReconcilePlan.StatusReport(true, "healthy", 3) == ("active", "healthy", 3, "success"), "healthy: active, the desired version is reached");
Check(ServiceReconcilePlan.StatusReport(true, "unknown", 3) == ("active", "unknown", 3, "success"), "no health check: active, version reached (as on Linux)");
Check(ServiceReconcilePlan.StatusReport(true, "unhealthy", 3) == ("active", "unhealthy", null, "failed"), "unhealthy: no version, reconciled again, logged as failed (no 'warning')");
Check(ServiceReconcilePlan.StatusReport(false, "unknown", 3) == ("provisioning", "unhealthy", null, "failed"),
    "failed: provisioning (a status the server stores), never 'failed'");

// --- Auto-Fix: after "winget upgrade --id X --exact" had nothing to install, what winget's catalog offers ---
Check(PackageManagerPaths.WingetShowCommand("winget upgrade --id Google.Chrome --exact --silent --accept-source-agreements")
      == "winget show --id Google.Chrome --exact --accept-source-agreements", "winget show: the same id, exact");
Check(PackageManagerPaths.WingetShowCommand("winget upgrade --id WiresharkFoundation.Wireshark --exact --silent --architecture x64 --accept-source-agreements --accept-package-agreements")
      == "winget show --id WiresharkFoundation.Wireshark --exact --accept-source-agreements", "winget show: a package's own winget command");
Check(PackageManagerPaths.WingetShowCommand("winget upgrade --name 'Mozilla Firefox' --silent --accept-source-agreements") == null,
      "winget show: none for an upgrade by name (no exact catalog entry)");
Check(PackageManagerPaths.WingetShowCommand("choco upgrade firefox -y") == null, "winget show: none for Chocolatey");
Check(PackageManagerPaths.WingetShowCommand("winget upgrade --id Evil;Remove-Item --exact") == null,
      "winget show: none for an id with characters PowerShell would run");

Console.WriteLine();
if (failures > 0)
{
    Console.WriteLine($"{failures} service reconcile test(s) failed");
    return 1;
}
Console.WriteLine("All service reconcile tests passed");
return 0;
