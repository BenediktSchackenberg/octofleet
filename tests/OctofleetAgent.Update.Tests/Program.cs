using System.Net;
using System.Text;
using OctofleetAgent.Service;

// Self-contained regression runner for the update source lookup; all responses are synthetic.
const string ServerUrl = "http://octofleet.test:8080/api/v1/agent/releases/latest";
const string GitHubUrl = "https://api.github.test/releases/latest";

var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

static bool Throws(Func<bool> action)
{
    try { action(); return false; }
    catch (Exception ex) when (ex is FormatException or ArgumentException or OverflowException) { return true; }
}

string Release(string tag, bool zip = true, bool sha256 = true)
{
    var assets = new List<string>();
    if (zip) assets.Add($$"""{"name":"OctofleetAgent-{{tag}}.zip","browser_download_url":"https://download.test/{{tag}}.zip"}""");
    if (sha256) assets.Add($$"""{"name":"OctofleetAgent-{{tag}}.sha256","browser_download_url":"https://download.test/{{tag}}.sha256"}""");
    return $$"""{"tag_name":"{{tag}}","assets":[{{string.Join(",", assets)}}]}""";
}

const string Html = "<!doctype html><html><body>Please sign in</body></html>";

// --- Parse: complete and incomplete release descriptions ---
var valid = ReleaseFinder.Parse("test", Release("v0.7.8"), out var problem);
Assert(valid is { Version: "0.7.8", PackageUrl: "https://download.test/v0.7.8.zip", Sha256Url: "https://download.test/v0.7.8.sha256" } && problem == null,
    "complete release is accepted");

foreach (var (json, what) in new[]
{
    (Html, "HTML page"),
    ("", "empty body"),
    ("[]", "JSON array"),
    ("""{"assets":[]}""", "missing tag_name"),
    ("""{"tag_name":42,"assets":[]}""", "tag_name is not a string"),
    ("""{"tag_name":"latest","assets":[]}""", "tag_name is not a version"),
    ("""{"tag_name":"v0.7.8"}""", "missing assets"),
    ("""{"tag_name":"v0.7.8","assets":{}}""", "assets is not an array"),
    ("""{"tag_name":"v0.7.8","assets":[{"name":"a.zip"},{"name":"a.sha256"}]}""", "assets without download URLs"),
    (Release("v0.7.8", zip: false), "no ZIP asset"),
    (Release("v0.7.8", sha256: false), "no SHA256 file"),
})
{
    var result = ReleaseFinder.Parse("test", json, out problem);
    Assert(result == null && !string.IsNullOrEmpty(problem), $"rejected without exception: {what} ({problem})");
}

// --- Sources: order and fallback setting ---
var both = ReleaseFinder.Sources(true, "http://octofleet.test:8080/", true, GitHubUrl);
Assert(both.Count == 2 && both[0].Url == ServerUrl && both[1].Url == GitHubUrl, "server first, then GitHub");
var serverOnly = ReleaseFinder.Sources(true, "http://octofleet.test:8080", false, GitHubUrl);
Assert(serverOnly.Count == 1 && serverOnly[0].Url == ServerUrl, "fallback disabled: server only");
var noServer = ReleaseFinder.Sources(true, "", false, GitHubUrl);
Assert(noServer.Count == 1 && noServer[0].Url == GitHubUrl, "no server configured: GitHub");
var serverDisabled = ReleaseFinder.Sources(false, "http://octofleet.test:8080", false, GitHubUrl);
Assert(serverDisabled.Count == 1 && serverDisabled[0].Url == GitHubUrl, "server updates disabled: GitHub");

// --- FindAsync: a broken server answer must not stop the GitHub fallback ---
async Task<(AgentRelease? Release, FakeHandler Handler, List<string> Warnings)> Find(
    Func<HttpRequestMessage, HttpResponseMessage> server, bool fallback = true)
{
    var handler = new FakeHandler(request => request.RequestUri!.ToString() == ServerUrl
        ? server(request)
        : Respond(HttpStatusCode.OK, Release("v0.7.9")));
    using var http = new HttpClient(handler);
    var warnings = new List<string>();
    var sources = ReleaseFinder.Sources(true, "http://octofleet.test:8080", fallback, GitHubUrl);
    var release = await ReleaseFinder.FindAsync(http, sources, warnings.Add, CancellationToken.None);
    return (release, handler, warnings);
}

var (found, handler, warnings) = await Find(_ => Respond(HttpStatusCode.OK, Html, "text/html"));
Assert(found?.Source == "GitHub" && handler.Requests(ServerUrl) == 1 && handler.Requests(GitHubUrl) == 1 && warnings.Count == 1,
    "server answers 200 with an HTML page: GitHub is asked");

(found, handler, _) = await Find(_ => Respond(HttpStatusCode.OK, """{"tag_name":"v0.7.8"}"""));
Assert(found?.Source == "GitHub" && handler.Requests(GitHubUrl) == 1, "server release without assets: GitHub is asked");

(found, handler, _) = await Find(_ => Respond(HttpStatusCode.OK, Release("v0.7.8", sha256: false)));
Assert(found?.Source == "GitHub" && handler.Requests(GitHubUrl) == 1, "server release without SHA256 file: GitHub is asked");

(found, handler, _) = await Find(_ => RespondWith(HttpStatusCode.OK, ThrowingContent.Instance));
Assert(found?.Source == "GitHub" && handler.Requests(GitHubUrl) == 1, "reading the server response fails: GitHub is asked");

(found, handler, _) = await Find(_ => throw new HttpRequestException("connection refused"));
Assert(found?.Source == "GitHub" && handler.Requests(GitHubUrl) == 1, "server unreachable: GitHub is asked");

(found, handler, warnings) = await Find(_ => Respond(HttpStatusCode.InternalServerError, "error"));
Assert(found?.Source == "GitHub" && warnings.Count == 1, "server error status: warning, GitHub is asked");

(found, handler, warnings) = await Find(_ => Respond(HttpStatusCode.NotFound, "{}"));
Assert(found?.Source == "GitHub" && warnings.Count == 0, "server has no release (404): no warning, GitHub is asked");

(found, handler, _) = await Find(_ => Respond(HttpStatusCode.OK, Release("v0.7.8")));
Assert(found is { Source: "Octofleet server", Version: "0.7.8" } && handler.Requests(GitHubUrl) == 0,
    "server offers a complete release: GitHub is not asked");

(found, handler, _) = await Find(_ => Respond(HttpStatusCode.OK, Html, "text/html"), fallback: false);
Assert(found == null && handler.Requests(GitHubUrl) == 0, "fallback disabled, HTML from server: no release, no exception, GitHub not asked");

// MSI: agents the MSI installed ask the server for its newest MSI and pick the MSI assets
string MsiRelease(string tag, bool msi = true, bool sha = true)
{
    var assets = new List<string>
    {
        $$"""{"name":"OctofleetAgent-{{tag}}.zip","browser_download_url":"https://download.test/{{tag}}.zip"}""",
        $$"""{"name":"OctofleetAgent-{{tag}}.sha256","browser_download_url":"https://download.test/{{tag}}.sha256"}""",
    };
    if (msi) assets.Add($$"""{"name":"OctofleetAgent-{{tag}}.msi","browser_download_url":"https://download.test/{{tag}}.msi"}""");
    if (sha) assets.Add($$"""{"name":"OctofleetAgent-{{tag}}.msi.sha256.txt","browser_download_url":"https://download.test/{{tag}}.msi.sha256.txt"}""");
    return $$"""{"tag_name":"{{tag}}","assets":[{{string.Join(",", assets)}}]}""";
}
var msiRelease = ReleaseFinder.Parse("test", MsiRelease("v0.9.101"), true, out problem);
Assert(msiRelease is { Version: "0.9.101", PackageUrl: "https://download.test/v0.9.101.msi", Sha256Url: "https://download.test/v0.9.101.msi.sha256.txt" } && problem == null,
    "MSI: the MSI and its .msi.sha256.txt are picked, not the ZIP");
var zipOfSame = ReleaseFinder.Parse("test", MsiRelease("v0.9.101"), out problem);
Assert(zipOfSame is { PackageUrl: "https://download.test/v0.9.101.zip", Sha256Url: "https://download.test/v0.9.101.sha256" }, "MSI assets do not change the ZIP lookup");
Assert(ReleaseFinder.Parse("test", MsiRelease("v0.9.101", msi: false), true, out problem) == null && problem!.Contains("no MSI asset"), "MSI: a release without MSI is incomplete");
Assert(ReleaseFinder.Parse("test", MsiRelease("v0.9.101", sha: false), true, out problem) == null && problem!.Contains("no SHA256"), "MSI: an MSI without checksum is incomplete");
Assert(ReleaseFinder.Parse("test", Release("v0.9.101"), true, out problem) == null, "MSI: a ZIP-only release offers no MSI");
var msiSources = ReleaseFinder.Sources(true, "http://octofleet.test:8080/", true, GitHubUrl, msi: true);
Assert(msiSources.Count == 2 && msiSources[0].Url == ServerUrl + "?package=msi" && msiSources[1].Url == GitHubUrl, "MSI: the server is asked with ?package=msi, GitHub as before");

// The package signer must match the installed agent's trusted publisher.
Assert(MsiSignatureVerifier.SamePublisher("CN=Octofleet, O=Example", "cn=octofleet, o=example"),
    "MSI: the same publisher is accepted");
Assert(!MsiSignatureVerifier.SamePublisher("CN=Octofleet", "CN=Another Publisher"),
    "MSI: a different publisher is rejected");
Assert(!MsiSignatureVerifier.SamePublisher(null, "CN=Octofleet") &&
       !MsiSignatureVerifier.SamePublisher("CN=Octofleet", null),
    "MSI: a missing signer is rejected");
if (OperatingSystem.IsWindows())
{
    var unsigned = Path.GetTempFileName();
    try
    {
        Assert(!MsiSignatureVerifier.Verify(unsigned, unsigned, out _),
            "MSI: an unsigned file is rejected by Windows trust verification");
    }
    finally { File.Delete(unsigned); }
    // Optional real signed pair for the local release gate: installed agent exe, then candidate MSI.
    if (args.Length == 2)
    {
        var accepted = MsiSignatureVerifier.Verify(args[0], args[1], out var reason);
        Assert(accepted, $"MSI: signed agent and MSI share a trusted publisher ({reason})");
        var tampered = Path.Combine(Path.GetTempPath(), $"octofleet-tampered-{Guid.NewGuid():N}.msi");
        try
        {
            File.Copy(args[1], tampered);
            using (var file = File.Open(tampered, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                file.Position = 512; // inside the signed MSI data, before its certificate table
                var original = file.ReadByte();
                file.Position = 512;
                file.WriteByte((byte)(original ^ 1));
            }
            Assert(!MsiSignatureVerifier.Verify(args[0], tampered, out _),
                "MSI: a modified signed package is rejected");
        }
        finally { File.Delete(tampered); }
    }
}

// --- AgentVersion: a release is X.Y.Z, a local build X.Y.Z.N; all four parts count ---
// order: 0.9.76 < 0.10.0 < 0.10.0.1 < 0.10.0.4 < 0.10.0.12 < 0.10.1
string[] order = ["0.9.76", "0.10.0", "0.10.0.1", "0.10.0.4", "0.10.0.12", "0.10.1"];
for (var i = 0; i < order.Length; i++)
    for (var j = 0; j < order.Length; j++)
        Assert(AgentVersion.IsNewer(order[j], order[i]) == (j > i), $"version order: {order[j]} {(j > i ? "is" : "is not")} newer than {order[i]}");
Assert(!AgentVersion.IsNewer("0.10.0.0", "0.10.0") && !AgentVersion.IsNewer("0.10.0", "0.10.0.0"), "a release's assembly version X.Y.Z.0 equals X.Y.Z");
Assert(AgentVersion.Format(new Version(0, 10, 0, 0)) == "0.10.0", "a release reports X.Y.Z");
Assert(AgentVersion.Format(new Version(0, 10, 0, 4)) == "0.10.0.4", "a local build reports X.Y.Z.N, not X.Y.Z (else it would take its own build forever)");
Assert(AgentVersion.Format(null) == "0.0.0", "no assembly version: 0.0.0");
Assert(Throws(() => AgentVersion.IsNewer("0.10.0-beta", "0.10.0")) && Throws(() => AgentVersion.IsNewer("", "0.10.0")), "a non-version throws (the updater then logs and does not update)");

// the update script's Compare-Version, run by PowerShell: $installed is the EXE's FileVersion (four parts)
(string Installed, string New, int Expected)[] scriptCases =
[
    ("0.10.0.0", "0.10.0.4", 1),   // a v0.10.0 release takes the local build 0.10.0.4
    ("0.10.0.4", "0.10.0.4", 0),   // the same local build: no update (the loop that X.Y.Z alone would cause)
    ("0.10.0.4", "0.10.0.12", 1),
    ("0.10.0.12", "0.10.0.4", -1),
    ("0.10.0.12", "0.10.1", 1),    // the next release wins over every local build
    ("0.10.0.4", "0.10.0", -1),    // never back to the release the build is based on
    ("0.9.76.0", "0.10.0.4", 1),
    ("0.10.0.0", "not-a-version", 0),
];
var scriptText = AgentVersion.PowerShellCompare + "\n" + string.Join("\n",
    scriptCases.Select(c => $"Write-Output (Compare-Version -installed '{c.Installed}' -new '{c.New}')"));
var scriptFile = Path.Combine(Path.GetTempPath(), $"compare-version-{Guid.NewGuid():N}.ps1");
File.WriteAllText(scriptFile, scriptText);
try
{
    using var pwsh = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("pwsh", ["-NoProfile", "-NonInteractive", "-File", scriptFile])
        { RedirectStandardOutput = true, UseShellExecute = false })!;
    var lines = pwsh.StandardOutput.ReadToEnd().Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
    pwsh.WaitForExit();
    Assert(lines.Length == scriptCases.Length, $"Compare-Version: PowerShell answered every case ({lines.Length}/{scriptCases.Length})");
    for (var i = 0; i < Math.Min(lines.Length, scriptCases.Length); i++)
        Assert(lines[i] == scriptCases[i].Expected.ToString(), $"Compare-Version {scriptCases[i].Installed} -> {scriptCases[i].New}: {scriptCases[i].Expected} (got {lines[i]})");
}
catch (System.ComponentModel.Win32Exception ex)
{
    Assert(false, $"Compare-Version: pwsh must be installed to test the update script ({ex.Message})");
}
finally
{
    File.Delete(scriptFile);
}

Console.WriteLine(failures == 0 ? "All update tests passed." : $"{failures} test(s) failed.");
return failures == 0 ? 0 : 1;

static HttpResponseMessage Respond(HttpStatusCode status, string body, string mediaType = "application/json") =>
    new(status) { Content = new StringContent(body, Encoding.UTF8, mediaType) };

static HttpResponseMessage RespondWith(HttpStatusCode status, HttpContent content) => new(status) { Content = content };

sealed class FakeHandler(Func<HttpRequestMessage, HttpResponseMessage> respond) : HttpMessageHandler
{
    private readonly List<string> _requests = new();

    public int Requests(string url) => _requests.Count(r => r == url);

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        _requests.Add(request.RequestUri!.ToString());
        return Task.FromResult(respond(request));
    }
}

/// <summary>Content whose body cannot be read, like a connection that drops mid-response.</summary>
sealed class ThrowingContent : HttpContent
{
    public static ThrowingContent Instance => new();

    protected override Task SerializeToStreamAsync(Stream stream, TransportContext? context) =>
        throw new IOException("connection reset while reading the response");

    protected override bool TryComputeLength(out long length)
    {
        length = 0;
        return false;
    }
}
