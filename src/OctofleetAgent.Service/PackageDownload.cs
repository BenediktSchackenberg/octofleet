using System.Security.Cryptography;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>
/// Where a deployment's installer is kept (DeploymentPoller). With a SHA-256 the file is checked first and kept in
/// the package cache under its hash (PackageCache\&lt;hash&gt;\&lt;file&gt;), so the next deployment of the same
/// version does not download it again; without one it stays a temporary file. The download is written and closed
/// before it is checked or moved: moving it while still open failed on Windows ("being used by another process"),
/// so every deployment with a hash failed.
/// </summary>
public static class PackageDownload
{
    private static readonly Regex Sha256Pattern = new("^[0-9a-fA-F]{64}$", RegexOptions.Compiled);

    /// <summary>The hash as a folder name: 64 hex characters, lower case. Anything else is refused, as it names a
    /// folder under the cache.</summary>
    public static string CacheKey(string expectedHash)
    {
        if (!Sha256Pattern.IsMatch(expectedHash))
            throw new InvalidDataException("The package's SHA-256 is not 64 hexadecimal characters");
        return expectedHash.ToLowerInvariant();
    }

    /// <summary>The installer's file name from its URL ("package.exe" when the URL has none).</summary>
    public static string FileName(string url)
    {
        var name = Path.GetFileName(new Uri(url).LocalPath);
        return string.IsNullOrEmpty(name) ? "package.exe" : name;
    }

    /// <summary>A cached installer whose content still has the hash; a cached file that no longer matches is
    /// deleted (it would fail every retry) and null is returned.</summary>
    public static async Task<string?> CachedAsync(string cacheDir, string expectedHash, string fileName,
        CancellationToken ct)
    {
        var path = Path.Combine(cacheDir, CacheKey(expectedHash), fileName);
        if (!File.Exists(path)) return null;
        if (await Sha256Async(path, ct) == CacheKey(expectedHash)) return path;
        File.Delete(path);
        return null;
    }

    /// <summary>Writes the download to a temporary file and closes it. With a hash: checks it (mismatch: the file
    /// is deleted and an InvalidDataException says both hashes) and moves it into the cache. Returns the path to
    /// install from. On any error the temporary file is removed.</summary>
    public static async Task<string> SaveAsync(Stream content, string fileName, string? expectedHash,
        string cacheDir, string tempDir, CancellationToken ct)
    {
        var key = string.IsNullOrEmpty(expectedHash) ? null : CacheKey(expectedHash);
        var tempPath = Path.Combine(tempDir, $"octofleet_{Guid.NewGuid()}_{fileName}");
        try
        {
            await using (var file = File.Create(tempPath))
            {
                await content.CopyToAsync(file, ct);
            }

            if (key == null) return tempPath;

            var actual = await Sha256Async(tempPath, ct);
            if (actual != key)
                throw new InvalidDataException($"Hash mismatch: expected {key}, got {actual}");

            var cacheSubDir = Path.Combine(cacheDir, key);
            Directory.CreateDirectory(cacheSubDir);
            var finalPath = Path.Combine(cacheSubDir, fileName);
            File.Move(tempPath, finalPath, overwrite: true);
            return finalPath;
        }
        catch
        {
            try { File.Delete(tempPath); } catch (IOException) { } catch (UnauthorizedAccessException) { }
            throw;
        }
    }

    /// <summary>SHA-256 of a file, lower-case hex.</summary>
    public static async Task<string> Sha256Async(string path, CancellationToken ct)
    {
        await using var stream = File.OpenRead(path);
        var hash = await SHA256.HashDataAsync(stream, ct);
        return Convert.ToHexString(hash).ToLowerInvariant();
    }
}
