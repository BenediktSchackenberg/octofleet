using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>
/// One Microsoft Update search (or installation from Microsoft Update) at a time in this process.
/// A comparison that reaches its time limit is cancelled (ISearchJob.RequestAbort, <see cref="MicrosoftUpdateSearchJob"/>)
/// and removes a Microsoft Update service it registered once it has stopped
/// (<see cref="MicrosoftUpdateComparison.Unregister"/>); the guard is then free. Only a cancelled search that does
/// not stop within the grace period keeps running in the background and keeps the guard until it ends. Until
/// then no other comparison and no installation from Microsoft Update starts - otherwise the second one would
/// find the service registered, use it, and lose it when the first one's cleanup removes it (and two Microsoft
/// Update searches would run). The guard is released when the search returns, also when it throws. The normal
/// (WSUS) search does not take it: it never registers or removes a service.
/// </summary>
public static class MicrosoftUpdateGuard
{
    public const string Comparison = "comparison";
    public const string Install = "install";
    public const string Cleanup = "cleanup";

    public const string PreviousStillRunning = "The previous Microsoft Update search is still running in the background (it did not finish within its time limit); try again later";
    public const string AnotherSearchRunning = "Another Microsoft Update search is running on this node; try again later";
    public const string InstallRunning = "An installation from Microsoft Update is running on this node; try again later";

    private static readonly object Gate = new();
    private static string? _holder;
    private static bool _background;
    private static long _lease;

    /// <summary>Takes the guard for <paramref name="holder"/>; <paramref name="lease"/> releases it
    /// (<see cref="Exit"/>). When it is taken: false, and <paramref name="busy"/> is the failed outcome to report
    /// (previous_still_running, or install_running while an installation from Microsoft Update runs).</summary>
    public static bool TryEnter(string holder, out long lease, out ComparisonOutcome? busy)
    {
        lock (Gate)
        {
            if (_holder == null)
            {
                _holder = holder;
                _background = false;
                lease = ++_lease;
                busy = null;
                return true;
            }
            lease = 0;
            busy = _holder == Install
                ? ComparisonOutcome.Failed("install_running", InstallRunning)
                : ComparisonOutcome.Failed("previous_still_running", _background ? PreviousStillRunning : AnotherSearchRunning);
            return false;
        }
    }

    /// <summary>The search of <paramref name="lease"/> ran past its time limit and goes on in the background</summary>
    public static void MarkBackground(long lease)
    {
        lock (Gate) if (_holder != null && _lease == lease) _background = true;
    }

    /// <summary>Releases the guard taken with <paramref name="lease"/> (a stale lease changes nothing)</summary>
    public static void Exit(long lease)
    {
        lock (Gate)
        {
            if (_holder == null || _lease != lease) return;
            _holder = null;
            _background = false;
        }
    }

    /// <summary>Who holds the guard (comparison, install, cleanup), null when it is free</summary>
    public static string? Holder { get { lock (Gate) return _holder; } }

    /// <summary>A comparison past its time limit is still running in the background</summary>
    public static bool BackgroundSearchRunning { get { lock (Gate) return _holder != null && _background; } }
}

/// <summary>
/// The marker of a Microsoft Update service registration the agent made (update\mu-registered-by-octofleet.json
/// under the agent's config dir): written before AddService2, deleted when RemoveService succeeded. An agent
/// stopped in between (service stop, update, restart, crash) leaves it behind; at the next start and before
/// each search <see cref="MicrosoftUpdateComparison.CleanUpLeftover"/> removes the registration - only when it
/// is still there and not registered with Automatic Updates (an administrator's own opt-in is kept).
/// </summary>
public static class MicrosoftUpdateMarker
{
    public const string FileName = "mu-registered-by-octofleet.json";

    /// <summary>Where the marker is kept; set by the agent at start. Null: no marker (nothing written).</summary>
    public static string? FilePath { get; set; }

    /// <summary>The marker's place under the agent's config dir</summary>
    public static string PathIn(string configDir) => Path.Combine(configDir, "update", FileName);

    public static bool Exists => FilePath is { } path && File.Exists(path);

    /// <summary>Written before the service is registered: service ID, time (UTC), agent version</summary>
    public static void Write(Action<string>? log = null)
    {
        if (FilePath is not { } path) return;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, JsonSerializer.Serialize(new
            {
                service_id = MicrosoftUpdateComparison.MicrosoftUpdateServiceId,
                registered_at = DateTime.UtcNow.ToString("o"),
                agent_version = typeof(MicrosoftUpdateMarker).Assembly.GetName().Version?.ToString(),
            }));
        }
        catch (Exception ex) { log?.Invoke($"Marker of the Microsoft Update registration not written: {ex.Message}"); }
    }

    /// <summary>Deleted when the registration is gone (removed, kept for Automatic Updates, or never made)</summary>
    public static void Delete(Action<string>? log = null)
    {
        if (FilePath is not { } path) return;
        try { if (File.Exists(path)) File.Delete(path); }
        catch (Exception ex) { log?.Invoke($"Marker of the Microsoft Update registration not deleted: {ex.Message}"); }
    }
}
