using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service.Cluster.Logs;

/// <summary>The job's payload (cluster_run_logs.py): the run, the node it was at (affected), the core group's owner, the
/// nodes whose cluster log is wanted, when the step and the run began, the time limit and the size cap</summary>
public sealed record ClusterLogRequest(string RunId, string? ClusterId, string? Affected, string? CoreOwner, IReadOnlyList<string> Nodes,
    DateTimeOffset? StepStartedAt, DateTimeOffset? RunStartedAt, int TimeLimitSeconds, long MaxZipBytes)
{
    public const int MaxTimeLimitSeconds = 1800;
    public const long MaxZipCap = 20L * 1024 * 1024;

    public static ClusterLogRequest? Parse(string payload, out string? error)
    {
        error = null;
        try
        {
            using var doc = JsonDocument.Parse(payload);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                error = "the payload is no JSON object";
                return null;
            }
            string? Text(string name) => root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
            DateTimeOffset? Time(string name) => DateTimeOffset.TryParse(Text(name), CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal, out var t) ? t : null;
            var runId = Text("runId");
            if (string.IsNullOrWhiteSpace(runId))
            {
                error = "the payload has no runId";
                return null;
            }
            var nodes = root.TryGetProperty("nodes", out var n) && n.ValueKind == JsonValueKind.Array
                ? n.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()!).ToList()
                : new List<string>();
            var limit = root.TryGetProperty("timeLimitSeconds", out var l) && l.TryGetInt32(out var li) ? li : 600;
            var cap = root.TryGetProperty("maxZipBytes", out var c) && c.TryGetInt64(out var ci) ? ci : MaxZipCap;
            // the agent's own bounds: whatever the server sends, never longer or larger than these
            return new ClusterLogRequest(runId, Text("clusterId"), Text("affected"), Text("coreOwner"), nodes, Time("stepStartedAt"),
                Time("runStartedAt"), Math.Clamp(limit, 30, MaxTimeLimitSeconds), Math.Clamp(cap, 64 * 1024, MaxZipCap));
        }
        catch (JsonException ex)
        {
            error = $"the payload is not readable: {ex.Message}";
            return null;
        }
    }
}

/// <summary>One part of the bundle: its file in the zip and the read-only PowerShell command that makes it. WritesItself:
/// Get-ClusterLog writes its file into the folder; else the command's output is the file.</summary>
public sealed record LogPart(string Name, string File, string Command, bool WritesItself, TimeSpan Limit);

/// <summary>
/// The commands of a collection - only reads: Get-* cmdlets, formatting (Select-Object, ConvertTo-Json, ForEach-Object)
/// and Out-Null; Get-ClusterLog writes into this collection's own folder only. Every name is checked (a cluster node
/// name: letters, digits, dot, hyphen) and quoted; the server sends names, never a command. The same commands collect by
/// hand (docs/cluster-runs/when-a-run-stops.md, "Cluster logs").
/// </summary>
public static class ClusterLogCommands
{
    public static readonly string[] EventLogs =
    {
        "Microsoft-Windows-FailoverClustering/Operational",
        "Microsoft-Windows-Health/Operational",
        "Microsoft-Windows-StorageSpaces-Driver/Operational",
        "Microsoft-Windows-Hyper-V-VMMS-Admin",
        "Microsoft-Windows-Hyper-V-High-Availability-Admin",
        "Microsoft-Windows-Hyper-V-Worker-Admin",
    };
    public const int MaxEvents = 20000;
    public const int MinutesAfter = 5;
    public const int MaxClusterLogMinutes = 24 * 60;
    public static readonly TimeSpan ClusterLogLimit = TimeSpan.FromMinutes(5);
    public static readonly TimeSpan ReadLimit = TimeSpan.FromMinutes(2);
    private static readonly Regex NodeName = new("^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$", RegexOptions.CultureInvariant);

    public static bool SafeName(string? name) => name != null && NodeName.IsMatch(name);

    public static string Quote(string value) => "'" + value.Replace("'", "''") + "'";

    /// <summary>Get-ClusterLog -TimeSpan: the minutes since the step began + 5 (the run's start without the step's; 60
    /// without both), at most a day</summary>
    public static int ClusterLogMinutes(DateTimeOffset? stepStartedAt, DateTimeOffset? runStartedAt, DateTimeOffset now)
    {
        var since = stepStartedAt ?? runStartedAt;
        if (since == null)
            return 60;
        var minutes = (int)Math.Ceiling(Math.Max(0, (now - since.Value).TotalMinutes)) + MinutesAfter;
        return Math.Clamp(minutes, MinutesAfter, MaxClusterLogMinutes);
    }

    /// <summary>The events since the run started (5 minutes before it), else the step's start, else the last hour</summary>
    public static DateTimeOffset EventsSince(ClusterLogRequest r, DateTimeOffset now) =>
        (r.RunStartedAt ?? r.StepStartedAt ?? now.AddMinutes(-60)).AddMinutes(-MinutesAfter);

    public static IReadOnlyList<LogPart> Plan(ClusterLogRequest r, string folder, string localNode, DateTimeOffset now)
    {
        var parts = new List<LogPart>();
        var minutes = ClusterLogMinutes(r.StepStartedAt, r.RunStartedAt, now);
        foreach (var node in r.Nodes.Where(SafeName).Distinct(StringComparer.OrdinalIgnoreCase))
            parts.Add(new LogPart($"cluster_log:{node}", $"{node}_cluster.log",
                $"Get-ClusterLog -Node {Quote(node)} -Destination {Quote(folder)} -TimeSpan {minutes} -UseLocalTime | Out-Null",
                true, ClusterLogLimit));
        var since = EventsSince(r, now).UtcDateTime.ToString("o", CultureInfo.InvariantCulture);
        // the events of this node and - read from here - of the affected node
        var hosts = new List<string?> { null };
        if (SafeName(r.Affected) && !Short(r.Affected!).Equals(Short(localNode), StringComparison.OrdinalIgnoreCase))
            hosts.Add(r.Affected);
        foreach (var host in hosts)
            foreach (var log in EventLogs)
            {
                var key = log.Split('/')[0].Replace("Microsoft-Windows-", "", StringComparison.Ordinal);
                var who = host ?? Short(localNode);
                parts.Add(new LogPart($"events:{key}:{who}", $"events_{key}_{who}.json", Events(log, since, host), false, ReadLimit));
            }
        // a lost quorum (1177), a node that dropped out (1135): only in the System log, not in the cluster's own
        parts.Add(new LogPart($"events:System:{Short(localNode)}", $"events_System_{Short(localNode)}.json",
            Events("System", since, null, "Microsoft-Windows-FailoverClustering"), false, ReadLimit));
        parts.Add(new LogPart("storage_jobs", "storage_jobs.json",
            "ConvertTo-Json -Depth 3 -InputObject @(Get-StorageJob | Select-Object Name, @{n='JobState';e={\"$($_.JobState)\"}}, " +
            "PercentComplete, BytesProcessed, BytesTotal, @{n='ElapsedTime';e={\"$($_.ElapsedTime)\"}}, IsBackgroundTask)", false, ReadLimit));
        parts.Add(new LogPart("virtual_disks", "virtual_disks.json",
            "ConvertTo-Json -Depth 3 -InputObject @(Get-VirtualDisk | Select-Object FriendlyName, @{n='HealthStatus';e={\"$($_.HealthStatus)\"}}, " +
            "@{n='OperationalStatus';e={@($_.OperationalStatus) -join ', '}}, ResiliencySettingName, NumberOfDataCopies, Size, FootprintOnPool)",
            false, ReadLimit));
        parts.Add(new LogPart("physical_disks", "physical_disks.json",
            "ConvertTo-Json -Depth 3 -InputObject @(Get-StorageNode | ForEach-Object { $node = $_.Name; " +
            "Get-PhysicalDisk -StorageNode $_ -PhysicallyConnected | Select-Object @{n='Node';e={$node}}, FriendlyName, SerialNumber, DeviceId, " +
            "@{n='HealthStatus';e={\"$($_.HealthStatus)\"}}, @{n='OperationalStatus';e={@($_.OperationalStatus) -join ', '}}, " +
            "@{n='Usage';e={\"$($_.Usage)\"}}, Size })", false, ReadLimit));
        parts.Add(new LogPart("storage_scale_units", "storage_scale_units.json",
            "ConvertTo-Json -Depth 3 -InputObject @(Get-StorageFaultDomain -Type StorageScaleUnit | Select-Object FriendlyName, " +
            "@{n='HealthStatus';e={\"$($_.HealthStatus)\"}}, @{n='OperationalStatus';e={@($_.OperationalStatus) -join ', '}})", false, ReadLimit));
        parts.Add(new LogPart("cluster_state", "cluster_state.json",
            "ConvertTo-Json -Depth 4 -InputObject ([ordered]@{ " +
            "Nodes = @(Get-ClusterNode | Select-Object Name, @{n='State';e={\"$($_.State)\"}}, @{n='StatusInformation';e={\"$($_.StatusInformation)\"}}, " +
            "@{n='DrainStatus';e={\"$($_.DrainStatus)\"}}, NodeWeight, DynamicWeight); " +
            "Groups = @(Get-ClusterGroup | Select-Object Name, @{n='OwnerNode';e={\"$($_.OwnerNode)\"}}, @{n='State';e={\"$($_.State)\"}}, " +
            "@{n='GroupType';e={\"$($_.GroupType)\"}}); " +
            "Resources = @(Get-ClusterResource | Select-Object Name, @{n='OwnerGroup';e={\"$($_.OwnerGroup)\"}}, @{n='OwnerNode';e={\"$($_.OwnerNode)\"}}, " +
            "@{n='State';e={\"$($_.State)\"}}, @{n='ResourceType';e={\"$($_.ResourceType)\"}}) })", false, ReadLimit));
        return parts;
    }

    /// <summary>The events of one log since `since` (UTC, round trip), of this node or of `host`; none found: []</summary>
    public static string Events(string log, string since, string? host, string? provider = null) =>
        "try { ConvertTo-Json -Depth 2 -InputObject @(Get-WinEvent -FilterHashtable @{ LogName = " + Quote(log) +
        (provider == null ? "" : "; ProviderName = " + Quote(provider)) +
        "; StartTime = [datetime]::Parse(" + Quote(since) + ", [cultureinfo]::InvariantCulture, 'RoundtripKind') }" +
        (host == null ? "" : " -ComputerName " + Quote(host)) +
        $" -MaxEvents {MaxEvents} -ErrorAction Stop | Select-Object @{{n='TimeCreated';e={{$_.TimeCreated.ToUniversalTime().ToString('o')}}}}, " +
        "Id, LevelDisplayName, ProviderName, MachineName, Message) } " +
        "catch { if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*' -or $_.FullyQualifiedErrorId -like 'NoMatchingLogsFound*') { '[]' } else { throw } }";

    public static string Short(string name) => name.Split('.')[0];
}

/// <summary>Runs one read-only command of a collection; its output goes to `outputFile` (null: discarded - the command
/// writes its own file), at most `maxBytes` (then cut, the rest read and dropped)</summary>
public interface ILogCommandRunner
{
    LogCommandResult Run(string command, string? outputFile, long maxBytes, TimeSpan timeout, CancellationToken ct);
}

/// <param name="Cut">the output was longer than maxBytes: the file has its first maxBytes</param>
public sealed record LogCommandResult(int ExitCode, long Bytes, bool Cut, string? Error, bool TimedOut = false);

/// <summary>Windows PowerShell with the step runner's arguments (no profile, no prompts, every error terminating, the
/// language-mode guard: exit 97 when not FullLanguage) and UTF-8 output</summary>
public sealed class PowerShellLogRunner : ILogCommandRunner
{
    public const string Utf8Output = "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); ";
    private const int MaxError = 2000;

    public LogCommandResult Run(string command, string? outputFile, long maxBytes, TimeSpan timeout, CancellationToken ct)
    {
        var psi = new ProcessStartInfo
        {
            FileName = "powershell.exe",
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        foreach (var arg in Steps.ClusterActions.Arguments(Utf8Output + command))
            psi.ArgumentList.Add(arg);
        using var process = Process.Start(psi);
        if (process == null)
            return new LogCommandResult(-1, 0, false, "PowerShell did not start");
        var stderr = new StringBuilder();
        process.ErrorDataReceived += (_, e) => { lock (stderr) { if (e.Data != null && stderr.Length < MaxError) stderr.AppendLine(e.Data); } };
        process.BeginErrorReadLine();
        long written = 0;
        var cut = false;
        var copy = Task.Run(() =>
        {
            using var target = outputFile == null ? Stream.Null : new FileStream(outputFile, FileMode.Create, FileAccess.Write);
            var buffer = new byte[81920];
            int read;
            while ((read = process.StandardOutput.BaseStream.Read(buffer, 0, buffer.Length)) > 0)
            {
                var keep = (int)Math.Min(read, Math.Max(0, maxBytes - written));
                if (keep > 0)
                    target.Write(buffer, 0, keep);
                written += keep;
                if (keep < read)
                    cut = true;   // the rest is read and dropped: the process never blocks on a full pipe
            }
        });
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(ct);
        limit.CancelAfter(timeout);
        try
        {
            process.WaitForExitAsync(limit.Token).GetAwaiter().GetResult();
            copy.Wait(TimeSpan.FromSeconds(30));
        }
        catch (OperationCanceledException)
        {
            try { process.Kill(entireProcessTree: true); } catch (InvalidOperationException) { }
            copy.Wait(TimeSpan.FromSeconds(30));
            ct.ThrowIfCancellationRequested();
            return new LogCommandResult(-1, written, cut, Error(stderr), TimedOut: true);
        }
        return new LogCommandResult(process.ExitCode, written, cut, Error(stderr));
    }

    private static string? Error(StringBuilder stderr)
    {
        string text;
        lock (stderr)
            text = stderr.ToString().Trim();
        return text.Length == 0 ? null : text;
    }
}

public sealed class ManifestPart
{
    public string Name { get; set; } = "";
    public string File { get; set; } = "";
    public string Command { get; set; } = "";
    public int? ExitCode { get; set; }
    public long DurationMs { get; set; }
    /// <summary>Bytes of the file in the zip</summary>
    public long Bytes { get; set; }
    /// <summary>Bytes before it was cut for the size cap (null: not cut)</summary>
    public long? OriginalBytes { get; set; }
    /// <summary>Cut or left out for the zip's size cap (cut: its first bytes dropped - the file keeps its end, the newest lines)</summary>
    public bool Truncated { get; set; }
    /// <summary>The command's output was longer than the part's own cap (the file has its beginning)</summary>
    public bool OutputCut { get; set; }
    public bool TimedOut { get; set; }
    /// <summary>Why it was not run (the collection's time limit reached, a name not accepted)</summary>
    public string? Skipped { get; set; }
    public string? Error { get; set; }
}

public sealed class ClusterLogManifest
{
    public string Kind { get; set; } = "cluster_logs_manifest";
    public int Version { get; set; } = ClusterLogProtocol.Version;
    public string RunId { get; set; } = "";
    public string? Affected { get; set; }
    public string? CoreOwner { get; set; }
    public string Collector { get; set; } = "";
    public string? AgentVersion { get; set; }
    public DateTimeOffset StartedAt { get; set; }
    public DateTimeOffset FinishedAt { get; set; }
    public int TimeLimitSeconds { get; set; }
    public long MaxZipBytes { get; set; }
    public int ClusterLogMinutes { get; set; }
    public DateTimeOffset EventsSince { get; set; }
    /// <summary>A part was cut or left out for the size cap, or not run for the time limit</summary>
    public bool Truncated { get; set; }
    /// <summary>What was cut or left out, and why (English)</summary>
    public string? Note { get; set; }
    /// <summary>Nothing could be collected (the payload, the folder): the reason</summary>
    public string? Error { get; set; }
    public List<ManifestPart> Parts { get; set; } = new();
}

/// <param name="Zip">the zip (at most the request's size cap), null when nothing could be collected</param>
public sealed record ClusterLogResult(ClusterLogManifest Manifest, byte[]? Zip);

/// <summary>
/// C8-18: collects the cluster logs after a confirmed run failed or stopped (docs/cluster-runs/when-a-run-stops.md, "Cluster logs"): the
/// parts of ClusterLogCommands one after the other within the collection's time limit (a part not started in time is
/// left out and says so), then one zip with manifest.json - at most the size cap: while it is larger, the biggest part
/// is cut (keeping its end, the newest lines); as the last resort every part is left out and only the manifest stays.
/// Runs in the background (ClusterLogJobs); changes nothing on the node or the cluster.
/// </summary>
public sealed class ClusterLogCollector
{
    public const string CommandType = "cluster_logs";
    /// <summary>A part's output is cut at this before the zip (an event log with 20,000 long messages)</summary>
    public const long PartMaxBytes = 200L * 1024 * 1024;
    public const int MaxCutRounds = 16;
    /// <summary>Of the time limit, kept for the zip</summary>
    public static readonly TimeSpan ZipReserve = TimeSpan.FromSeconds(30);
    public static readonly TimeSpan MinPart = TimeSpan.FromSeconds(5);
    public static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    private readonly ILogCommandRunner _runner;
    private readonly Func<DateTimeOffset> _now;
    private readonly Action<string, string> _log;

    public ClusterLogCollector(ILogCommandRunner runner, Func<DateTimeOffset> now, Action<string, string> log)
    {
        _runner = runner;
        _now = now;
        _log = log;
    }

    /// <param name="folder">this collection's own folder (created here; its content zipped)</param>
    public ClusterLogResult Collect(string payload, string folder, string localNode, string? agentVersion, CancellationToken ct)
    {
        var started = _now();
        var manifest = new ClusterLogManifest { Collector = localNode, AgentVersion = agentVersion, StartedAt = started };
        var request = ClusterLogRequest.Parse(payload, out var error);
        if (request == null)
        {
            manifest.Error = error;
            manifest.FinishedAt = _now();
            return new ClusterLogResult(manifest, null);
        }
        manifest.RunId = request.RunId;
        manifest.Affected = request.Affected;
        manifest.CoreOwner = request.CoreOwner;
        manifest.TimeLimitSeconds = request.TimeLimitSeconds;
        manifest.MaxZipBytes = request.MaxZipBytes;
        manifest.ClusterLogMinutes = ClusterLogCommands.ClusterLogMinutes(request.StepStartedAt, request.RunStartedAt, started);
        manifest.EventsSince = ClusterLogCommands.EventsSince(request, started);
        try
        {
            Directory.CreateDirectory(folder);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            manifest.Error = $"the folder {folder} was not created: {ex.Message}";
            manifest.FinishedAt = _now();
            return new ClusterLogResult(manifest, null);
        }
        var deadline = started + TimeSpan.FromSeconds(request.TimeLimitSeconds);
        var notes = new List<string>();
        foreach (var rejected in request.Nodes.Where(n => !ClusterLogCommands.SafeName(n)))
            manifest.Parts.Add(new ManifestPart { Name = "cluster_log", Skipped = "not a cluster node name: not used in a command" });
        var late = new List<string>();
        foreach (var part in ClusterLogCommands.Plan(request, folder, localNode, started))
        {
            var entry = new ManifestPart { Name = part.Name, File = part.File, Command = part.Command };
            manifest.Parts.Add(entry);
            var left = deadline - _now() - ZipReserve;
            if (left < MinPart)
            {
                entry.Skipped = $"the collection's time limit ({request.TimeLimitSeconds} s) was reached";
                entry.File = "";
                late.Add(part.Name);
                continue;
            }
            var limit = part.Limit < left ? part.Limit : left;
            var path = Path.Combine(folder, part.File);
            var at = _now();
            LogCommandResult result;
            try
            {
                result = _runner.Run(part.Command, part.WritesItself ? null : path, PartMaxBytes, limit, ct);
            }
            catch (Exception ex) when (!ct.IsCancellationRequested)  // a part that fails or times out by itself is that part's error
            {
                result = new LogCommandResult(-1, 0, false, $"{ex.GetType().Name}: {ex.Message}");
            }
            entry.DurationMs = (long)(_now() - at).TotalMilliseconds;
            entry.ExitCode = result.ExitCode;
            entry.TimedOut = result.TimedOut;
            entry.OutputCut = result.Cut;
            entry.Error = result.ExitCode == Steps.ClusterActions.LanguageModeExit
                ? "PowerShell is not in FullLanguage mode on this node (Constrained Language Mode): not run"
                : result.TimedOut ? $"did not finish within {limit.TotalSeconds.ToString("0", CultureInfo.InvariantCulture)} s" + (result.Error == null ? "" : ": " + result.Error)
                : result.ExitCode != 0 ? result.Error ?? $"exit code {result.ExitCode}" : null;
            if (File.Exists(path))
                entry.Bytes = new FileInfo(path).Length;
            else
                entry.File = "";
            if (result.Cut)
                notes.Add($"{part.Name}: the output was cut at {Mb(PartMaxBytes)}");
            _log(entry.Error == null ? "info" : "warn",
                $"Cluster logs {request.RunId}: {part.Name} - {entry.Error ?? "ok"}, {entry.Bytes} bytes, {entry.DurationMs} ms");
        }
        if (late.Count > 0)
        {
            manifest.Truncated = true;
            notes.Add($"the time limit ({request.TimeLimitSeconds} s) was reached: {string.Join(", ", late)} not collected");
        }
        var zip = Zip(folder, manifest, request.MaxZipBytes, notes);
        _log("info", $"Cluster logs {request.RunId}: zip {zip.Length} bytes" + (manifest.Note == null ? "" : $" ({manifest.Note})"));
        return new ClusterLogResult(manifest, zip);
    }

    /// <summary>The zip of the parts' files and manifest.json, at most maxBytes: the biggest part is cut (its first bytes
    /// dropped) while it is larger; after MaxCutRounds every part is left out</summary>
    public byte[] Zip(string folder, ClusterLogManifest manifest, long maxBytes, List<string> notes)
    {
        for (var round = 0; ; round++)
        {
            manifest.Note = notes.Count == 0 ? null : string.Join("; ", notes);
            manifest.FinishedAt = _now();
            var zip = Build(folder, manifest);
            if (zip.Length <= maxBytes)
                return zip;
            var files = manifest.Parts.Where(p => p.File.Length > 0 && p.Bytes > 0).OrderByDescending(p => p.Bytes).ToList();
            manifest.Truncated = true;
            if (round >= MaxCutRounds || files.Count == 0)
            {
                foreach (var p in manifest.Parts.Where(p => p.File.Length > 0))
                {
                    p.OriginalBytes ??= p.Bytes;
                    p.Truncated = true;
                    File.Delete(Path.Combine(folder, p.File));
                    p.Bytes = 0;
                    p.File = "";
                }
                notes.Add($"still larger than {Mb(maxBytes)} after cutting: every part left out, only this manifest");
                manifest.Note = string.Join("; ", notes);
                return Build(folder, manifest);
            }
            var biggest = files[0];
            // keep the share that would fit, at most half: the end of the file (the newest lines)
            var keep = (long)Math.Min(biggest.Bytes / 2.0, biggest.Bytes * (maxBytes * 0.9 / zip.Length));
            KeepEnd(Path.Combine(folder, biggest.File), keep);
            biggest.OriginalBytes ??= biggest.Bytes;
            biggest.Bytes = keep;
            biggest.Truncated = true;
            notes.RemoveAll(n => n.StartsWith(biggest.Name + ": cut for", StringComparison.Ordinal));
            notes.Add($"{biggest.Name}: cut for the {Mb(maxBytes)} cap, kept its last {Mb(keep)} of {Mb(biggest.OriginalBytes.Value)}");
        }
    }

    private static byte[] Build(string folder, ClusterLogManifest manifest)
    {
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
        {
            foreach (var part in manifest.Parts.Where(p => p.File.Length > 0))
                archive.CreateEntryFromFile(Path.Combine(folder, part.File), part.File, CompressionLevel.Optimal);
            var entry = archive.CreateEntry("manifest.json", CompressionLevel.Optimal);
            using var stream = entry.Open();
            JsonSerializer.Serialize(stream, manifest, new JsonSerializerOptions(Json) { WriteIndented = true });
        }
        return buffer.ToArray();
    }

    /// <summary>The file keeps its last `keep` bytes</summary>
    public static void KeepEnd(string path, long keep)
    {
        var temp = path + ".cut";
        using (var source = new FileStream(path, FileMode.Open, FileAccess.Read))
        using (var target = new FileStream(temp, FileMode.Create, FileAccess.Write))
        {
            source.Seek(Math.Max(0, source.Length - keep), SeekOrigin.Begin);
            source.CopyTo(target);
        }
        File.Move(temp, path, overwrite: true);
    }

    public static string Mb(long bytes) => (bytes / (1024.0 * 1024.0)).ToString("0.0", CultureInfo.InvariantCulture) + " MB";
}

/// <summary>One collection at a time, in the background: the job poller starts it and goes on at once (a collection
/// never holds the poller or any other job); a second one while one runs is refused (the server sends one per run)</summary>
public sealed class ClusterLogJobs
{
    private readonly object _gate = new();
    private Task _current = Task.CompletedTask;
    private string? _busy;

    public string? Busy
    {
        get
        {
            lock (_gate)
                return _current.IsCompleted ? null : _busy;
        }
    }

    public Task Current
    {
        get
        {
            lock (_gate)
                return _current;
        }
    }

    public bool TryStart(string what, Func<Task> work, out string? busy)
    {
        lock (_gate)
        {
            if (!_current.IsCompleted)
            {
                busy = _busy;
                return false;
            }
            _busy = what;
            _current = Task.Run(work);
        }
        busy = null;
        return true;
    }
}

/// <summary>The zip as it goes with the job's result (`bundle`): the server checks the checksum and the size</summary>
public sealed record ClusterLogBundle(string Name, string Base64, string Sha256)
{
    public static ClusterLogBundle Of(byte[] zip) =>
        new("cluster-logs.zip", Convert.ToBase64String(zip), Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(zip)).ToLowerInvariant());
}
