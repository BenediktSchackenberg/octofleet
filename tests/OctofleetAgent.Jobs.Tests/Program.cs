using OctofleetAgent.Service;

// The answer to POST /jobs/instances/{id}/start (JobPoller): a run cancelled after the agent fetched it is
// skipped - the server answers {"status": "cancelled"}. Anything else, including older servers that always
// answer "running" and answers that cannot be read, runs the job as before.

var failures = 0;
void Check(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

Check(JobStartAnswer.IsCancelled("{\"status\": \"cancelled\", \"instanceId\": \"i-1\"}"), "cancelled: skipped");
Check(JobStartAnswer.IsCancelled("{\"instanceId\":\"i-1\",\"status\":\"cancelled\"}"), "cancelled, other field order: skipped");

foreach (var (body, why) in new (string?, string)[]
{
    ("{\"status\": \"running\", \"instanceId\": \"i-1\"}", "running (every server before the cancel fix)"),
    ("{\"status\": \"failed\"}", "another stored state"),
    ("{\"status\": \"success\"}", "a run that already has a result"),
    ("{\"status\": \"Cancelled\"}", "another spelling"),
    ("{\"status\": [\"cancelled\"]}", "status that is not a string"),
    ("{\"detail\": \"Job instance not found\"}", "no status"),
    ("\"cancelled\"", "a JSON string, not an object"),
    ("[{\"status\": \"cancelled\"}]", "an array"),
    ("not json", "not JSON"),
    ("{\"status\": \"cancelled\"", "cut off"),
    ("", "empty"),
    ("   ", "blank"),
    (null, "no answer"),
})
{
    Check(!JobStartAnswer.IsCancelled(body), $"runs the job: {why}");
}

// Where a deployment's installer is kept (PackageDownload, DeploymentPoller): a download with a SHA-256 is checked
// and kept in the package cache under its hash; the file is closed before it is checked or moved (moving it while
// open failed on Windows with "being used by another process", so every deployment with a hash failed).
var root = Path.Combine(Path.GetTempPath(), "octofleet-package-test-" + Guid.NewGuid().ToString("N"));
var cacheDir = Path.Combine(root, "cache");
var tempDir = Path.Combine(root, "temp");
Directory.CreateDirectory(tempDir);
var content = System.Text.Encoding.UTF8.GetBytes("an installer's bytes");
var hash = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(content)).ToLowerInvariant();
bool TempEmpty() => Directory.GetFiles(tempDir).Length == 0;
async Task<Exception?> Fails(Func<Task> action)
{
    try { await action(); return null; } catch (Exception ex) { return ex; }
}
try
{
    var saved = await PackageDownload.SaveAsync(new MemoryStream(content), "setup.msi", hash.ToUpperInvariant(),
        cacheDir, tempDir, CancellationToken.None);
    Check(saved == Path.Combine(cacheDir, hash, "setup.msi"), "with a hash: kept in the cache under the hash (lower case)");
    Check(File.ReadAllBytes(saved).SequenceEqual(content), "with a hash: the content is the download");
    Check(TempEmpty(), "with a hash: no temporary file left");
    using (var exclusive = new FileStream(saved, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
        Check(exclusive.Length == content.Length, "with a hash: the saved file is closed (opens exclusively)");

    var again = await PackageDownload.SaveAsync(new MemoryStream(content), "setup.msi", hash, cacheDir, tempDir,
        CancellationToken.None);
    Check(again == saved && File.ReadAllBytes(again).SequenceEqual(content), "the same version again: replaces the cached file");

    Check(await PackageDownload.CachedAsync(cacheDir, hash, "setup.msi", CancellationToken.None) == saved,
        "cached: the file with the hash is used");
    Check(await PackageDownload.CachedAsync(cacheDir, hash, "other.msi", CancellationToken.None) == null,
        "cached: another file name is not");

    var wrong = new string('0', 64);
    var mismatch = await Fails(() => PackageDownload.SaveAsync(new MemoryStream(content), "bad.msi", wrong,
        cacheDir, tempDir, CancellationToken.None));
    Check(mismatch is InvalidDataException && mismatch.Message.Contains(wrong) && mismatch.Message.Contains(hash),
        "a hash mismatch: fails and names both hashes");
    Check(!Directory.Exists(Path.Combine(cacheDir, wrong)) && TempEmpty(), "a hash mismatch: nothing kept");

    var plain = await PackageDownload.SaveAsync(new MemoryStream(content), "tool.exe", null, cacheDir, tempDir,
        CancellationToken.None);
    Check(Path.GetDirectoryName(plain) == tempDir && plain.EndsWith("_tool.exe") && File.ReadAllBytes(plain).SequenceEqual(content),
        "without a hash: a temporary file with the download");
    File.Delete(plain);

    File.WriteAllText(saved, "changed on disk");
    Check(await PackageDownload.CachedAsync(cacheDir, hash, "setup.msi", CancellationToken.None) == null && !File.Exists(saved),
        "cached: a file that no longer has the hash is deleted, not used");

    foreach (var (bad, why) in new[] { ("../../evil", "a path"), (hash[..63], "63 characters"), (hash[..63] + "g", "not hexadecimal"), ("z", "one character") })
    {
        var refused = await Fails(() => PackageDownload.SaveAsync(new MemoryStream(content), "x.msi", bad,
            cacheDir, tempDir, CancellationToken.None));
        Check(refused is InvalidDataException && TempEmpty(), $"a hash that is {why}: refused before anything is written");
    }

    Check(PackageDownload.FileName("https://example.org/dl/putty-64bit-0.85-installer.msi?x=1") == "putty-64bit-0.85-installer.msi",
        "file name: from the URL's path, without the query");
    Check(PackageDownload.FileName("https://example.org/") == "package.exe", "file name: package.exe when the URL has none");
}
finally
{
    Directory.Delete(root, recursive: true);
}

Console.WriteLine();
if (failures > 0)
{
    Console.WriteLine($"{failures} job start or package download test(s) failed");
    return 1;
}
Console.WriteLine("All job start and package download tests passed");
return 0;
