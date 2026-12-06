using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service;

/// <summary>
/// Auto-update service: checks the Octofleet server (then GitHub, if allowed) for new
/// versions and self-updates.
/// </summary>
public class AutoUpdater : BackgroundService
{
    private readonly ILogger<AutoUpdater> _logger;
    private readonly HttpClient _httpClient;
    
    // GitHub repository for releases
    private const string GitHubRepo = "BenediktSchackenberg/octofleet";
    private const string GitHubApiUrl = $"https://api.github.com/repos/{GitHubRepo}/releases/latest";
    
    // Installation path (fixed location)
    private static readonly string InstallPath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
        "Octofleet"
    );
    
    // Check interval (default: 6 hours)
    private readonly TimeSpan _checkInterval = TimeSpan.FromHours(6);
    
    // How long the agent waits for the update script to stop the service before it gives up
    // waiting and keeps running the current version (the script stops it within seconds)
    private static readonly TimeSpan UpdateScriptTimeout = TimeSpan.FromMinutes(10);

    // Current version
    private readonly string _currentVersion;

    /// <summary>
    /// Where an MSI self-update keeps the downloaded MSI and its state: under the configuration
    /// folder, which only SYSTEM and administrators can write (ConfigProtection), so nobody can swap
    /// the MSI between its SHA256 check and msiexec.
    /// </summary>
    public static string MsiUpdateDir => Path.Combine(ServiceConfig.GetConfigDir(), "update");
    public static string MsiStatePath => Path.Combine(MsiUpdateDir, "last-update.json");

    /// <summary>This agent's version as x.y.z (the assembly version)</summary>
    public static string RunningVersion
    {
        get
        {
            var version = typeof(AutoUpdater).Assembly.GetName().Version;
            return version != null ? $"{version.Major}.{version.Minor}.{version.Build}" : "0.0.0";
        }
    }
    
    public AutoUpdater(ILogger<AutoUpdater> logger)
    {
        _logger = logger;
        _httpClient = AgentHttp.Create();
        // GitHub API requires User-Agent header
        _httpClient.DefaultRequestHeaders.Add("User-Agent", "OctofleetAgent");
        _httpClient.DefaultRequestHeaders.Add("Accept", "application/vnd.github+json");
        
        _currentVersion = RunningVersion;
    }
    
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        // Wait a bit before first check (let agent fully start)
        await Task.Delay(TimeSpan.FromMinutes(2), stoppingToken);

        // Installed by the MSI: Windows Installer owns the files. Replacing them here would leave
        // Programs and Features on the old version, and the next repair would restore it. A new
        // version comes as a new MSI: the agent installs it itself (MsiSelfUpdate), unless a
        // deployment (GPO, Intune) owns the version.
        var msiProductCode = MsiProductCode();
        if (msiProductCode != null)
        {
            _logger.LogInformation("AutoUpdater started. Current version: {Version}, installed by the MSI ({ProductCode}): " +
                "checking the Octofleet server/GitHub for a newer MSI every {Hours}h", _currentVersion, msiProductCode, _checkInterval.TotalHours);
            while (!stoppingToken.IsCancellationRequested)
            {
                try
                {
                    await CheckForMsiUpdate(stoppingToken);
                }
                catch (Exception ex) when (ex is not OperationCanceledException || !stoppingToken.IsCancellationRequested)
                {
                    _logger.LogWarning(ex, "MSI update check failed, will retry later");
                }
                await Task.Delay(_checkInterval, stoppingToken);
            }
            return;
        }

        _logger.LogInformation("AutoUpdater started. Current version: {Version}, checking Octofleet server/GitHub every {Hours}h",
            _currentVersion, _checkInterval.TotalHours);
        
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                await CheckForUpdate(stoppingToken);
            }
            catch (Exception ex)
            {
                _logger.LogWarning(ex, "Update check failed, will retry later");
            }
            
            await Task.Delay(_checkInterval, stoppingToken);
        }
    }
    
    /// <summary>
    /// The MSI's product code if the MSI installed the agent (registry key written by the MSI,
    /// removed when it is uninstalled), otherwise null.
    /// </summary>
    private static string? MsiProductCode()
    {
        try
        {
            using var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Octofleet\Agent");
            if (key?.GetValue("InstallSource") is string source && source.Equals("msi", StringComparison.OrdinalIgnoreCase))
                return key.GetValue("ProductCode") as string ?? "unknown product code";
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
        }
        return null;
    }

    private async Task CheckForUpdate(CancellationToken ct)
    {
        // Ask the Octofleet server first: if it offers a complete release, that release
        // is authoritative and GitHub is not consulted. Any other answer (unreachable,
        // error status, an HTML page, an incomplete release) moves on to GitHub when the
        // fallback is enabled.
        var config = ServiceConfig.Load();
        var sources = ReleaseFinder.Sources(config.UpdateFromServer, config.InventoryApiUrl,
            config.UpdateFallbackToGitHub, GitHubApiUrl);
        
        var release = await ReleaseFinder.FindAsync(_httpClient, sources,
            message => _logger.LogWarning("{Message}", message), ct);
        if (release == null)
        {
            _logger.LogDebug("No usable agent release found");
            return;
        }
        
        if (!IsNewerVersion(release.Version, _currentVersion))
        {
            _logger.LogDebug("Already on latest version {Version} ({Source})", _currentVersion, release.Source);
            return;
        }
        
        _logger.LogInformation("New version available from {Source}: {Latest} (current: {Current})",
            release.Source, release.Version, _currentVersion);
        
        ConsoleUI.Log("INF", $"🔄 Updating to v{release.Version}...");
        
        // The SHA256 is required: without it the update is not installed. The release is
        // chosen at this point, so failures postpone the update instead of trying GitHub.
        string sha256;
        try
        {
            sha256 = (await _httpClient.GetStringAsync(release.Sha256Url, ct)).Trim().Split(' ')[0];
        }
        catch (Exception ex) when (ex is HttpRequestException || (ex is TaskCanceledException && !ct.IsCancellationRequested))
        {
            _logger.LogError(ex, "Could not fetch SHA256 for {Tag} from {Source}; update postponed", release.Tag, release.Source);
            ConsoleUI.Log("ERR", "Update postponed: SHA256 not available");
            return;
        }
        
        if (string.IsNullOrEmpty(sha256))
        {
            _logger.LogError("Empty SHA256 for {Tag} from {Source}; update postponed", release.Tag, release.Source);
            ConsoleUI.Log("ERR", "Update postponed: SHA256 not available");
            return;
        }
        
        await DownloadAndInstall(release.Version, release.PackageUrl, sha256, ct);
    }
    
    /// <summary>
    /// One check of an agent the MSI installed: how the last upgrade ended, whether a deployment owns
    /// the version, then the newest MSI from the server (or GitHub), its SHA256, and a detached
    /// msiexec. Windows Installer's service runs the upgrade: it stops this service, replaces the
    /// files, keeps the configuration (major upgrade) and starts the new version; a failure rolls
    /// back to this one. The next start of either version records the result for the node page.
    /// </summary>
    private async Task CheckForMsiUpdate(CancellationToken ct)
    {
        var info = Inventory.AgentInstallation.Detect(new Inventory.WindowsAgentInstallSource());
        var state = MsiSelfUpdate.ReadState(MsiStatePath);
        var before = state?.Result;
        state = MsiSelfUpdate.Evaluate(state, _currentVersion, info.MsiVersion, DateTime.UtcNow, File.ReadAllText);
        if (state != null && before != state.Result)
        {
            MsiSelfUpdate.WriteState(MsiStatePath, state);
            if (state.Result == "succeeded")
            {
                _logger.LogInformation("MSI update to {Version} succeeded", state.Version);
                DeleteDownloadedMsis();
            }
            else
                _logger.LogWarning("MSI update to {Version} failed: {Reason}. Log: {Log}", state.Version, state.Message, state.LogPath);
        }

        var (allowed, reason) = MsiSelfUpdate.Decide(info);
        if (!allowed)
        {
            _logger.LogInformation("MSI self-update is off: {Reason}", reason);
            return;
        }

        var config = ServiceConfig.Load();
        var sources = ReleaseFinder.Sources(config.UpdateFromServer, config.InventoryApiUrl,
            config.UpdateFallbackToGitHub, GitHubApiUrl, msi: true);
        var release = await ReleaseFinder.FindAsync(_httpClient, sources,
            message => _logger.LogWarning("{Message}", message), ct, msi: true);
        if (release == null)
        {
            _logger.LogDebug("No usable agent MSI found");
            return;
        }
        if (!IsNewerVersion(release.Version, _currentVersion))
        {
            _logger.LogDebug("Already on latest version {Version} ({Source})", _currentVersion, release.Source);
            return;
        }
        if (!MsiSelfUpdate.MayTry(state, release.Version, DateTime.UtcNow))
        {
            _logger.LogDebug("MSI update to {Version} not tried again yet (last: {Result} {Message})", release.Version, state?.Result, state?.Message);
            return;
        }

        _logger.LogInformation("New MSI available from {Source}: {Latest} (current: {Current})", release.Source, release.Version, _currentVersion);
        string sha256;
        try
        {
            sha256 = (await _httpClient.GetStringAsync(release.Sha256Url, ct)).Trim().Split(' ', '\t', '\r', '\n')[0];
        }
        catch (Exception ex) when (ex is HttpRequestException || (ex is TaskCanceledException && !ct.IsCancellationRequested))
        {
            _logger.LogError(ex, "Could not fetch SHA256 for the MSI {Tag} from {Source}; update postponed", release.Tag, release.Source);
            return;
        }
        if (sha256.Length != 64)
        {
            _logger.LogError("No SHA256 in the checksum file of the MSI {Tag} from {Source}; update postponed", release.Tag, release.Source);
            return;
        }

        Directory.CreateDirectory(MsiUpdateDir);
        var msiPath = Path.Combine(MsiUpdateDir, $"OctofleetAgent-v{release.Version}.msi");
        using (var response = await _httpClient.GetAsync(release.PackageUrl, HttpCompletionOption.ResponseHeadersRead, ct))
        {
            response.EnsureSuccessStatusCode();
            await using var file = File.Create(msiPath);
            await response.Content.CopyToAsync(file, ct);
        }
        var actual = ComputeSha256(msiPath);
        if (!actual.Equals(sha256, StringComparison.OrdinalIgnoreCase))
        {
            _logger.LogError("SHA256 mismatch for the MSI {Tag}: expected {Expected}, got {Actual}; not installed", release.Tag, sha256, actual);
            File.Delete(msiPath);
            return;
        }

        // The checksum and MSI come from the same source. Authenticate the MSI itself before
        // handing it to Windows Installer, which runs the package with SYSTEM privileges.
        var runningAgentPath = Environment.ProcessPath;
        var signatureProblem = "running agent path is unavailable";
        if (string.IsNullOrEmpty(runningAgentPath) ||
            !MsiSignatureVerifier.Verify(runningAgentPath, msiPath, out signatureProblem))
        {
            _logger.LogError("MSI {Tag} rejected: {Reason}", release.Tag, signatureProblem);
            File.Delete(msiPath);
            return;
        }

        var logPath = Path.Combine(AgentLogs.Folder, $"msi-update-{release.Version}.log");
        MsiSelfUpdate.WriteState(MsiStatePath, new MsiUpdateState
        {
            Version = release.Version, StartedAt = DateTime.UtcNow, Result = "started", LogPath = logPath,
        });
        // Not waited for: msiexec stops this service during the upgrade.
        var msiexec = Process.Start(new ProcessStartInfo
        {
            FileName = Path.Combine(Environment.SystemDirectory, "msiexec.exe"),
            Arguments = $"/i \"{msiPath}\" /qn /norestart /l*v \"{logPath}\"",
            UseShellExecute = false,
            CreateNoWindow = true,
        }) ?? throw new InvalidOperationException("msiexec.exe did not start");
        msiexec.Dispose();
        _logger.LogInformation("Installing MSI {Version} with msiexec (log {Log}); the service restarts as the new version", release.Version, logPath);
        ConsoleUI.Log("INF", $"Updating to v{release.Version} with the MSI...");
    }

    /// <summary>MSIs downloaded for earlier updates (Windows Installer keeps its own copy of the installed one)</summary>
    private void DeleteDownloadedMsis()
    {
        try
        {
            foreach (var file in Directory.EnumerateFiles(MsiUpdateDir, "OctofleetAgent-v*.msi"))
                File.Delete(file);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            _logger.LogDebug("Downloaded MSIs not deleted: {Error}", ex.Message);
        }
    }

    private bool IsNewerVersion(string latest, string current)
    {
        try
        {
            var latestParts = latest.Split('.').Select(int.Parse).ToArray();
            var currentParts = current.Split('.').Select(int.Parse).ToArray();
            
            for (int i = 0; i < Math.Min(latestParts.Length, currentParts.Length); i++)
            {
                if (latestParts[i] > currentParts[i]) return true;
                if (latestParts[i] < currentParts[i]) return false;
            }
            
            return latestParts.Length > currentParts.Length;
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Version {Latest} or {Current} is not a version number, no update: {Error}", latest, current, ex.Message);
            return false;
        }
    }
    
    private async Task DownloadAndInstall(string version, string downloadUrl, string expectedSha256, CancellationToken ct)
    {
        var tempDir = Path.Combine(Path.GetTempPath(), "OctofleetUpdate");
        var zipPath = Path.Combine(tempDir, $"OctofleetAgent-v{version}.zip");
        var extractPath = Path.Combine(tempDir, "extract");
        Process? script;

        try
        {
            // Cleanup temp dir
            if (Directory.Exists(tempDir))
                Directory.Delete(tempDir, true);
            Directory.CreateDirectory(tempDir);
            
            // Download ZIP
            _logger.LogInformation("Downloading update from {Url}", downloadUrl);
            ConsoleUI.Log("INF", "Downloading update...");
            
            using (var downloadResponse = await _httpClient.GetAsync(downloadUrl, ct))
            {
                downloadResponse.EnsureSuccessStatusCode();
                await using var fs = File.Create(zipPath);
                await downloadResponse.Content.CopyToAsync(fs, ct);
            }
            
            _logger.LogInformation("Download complete: {Size} bytes", new FileInfo(zipPath).Length);
            
            // Verify SHA256
            var actualSha256 = ComputeSha256(zipPath);
            if (!actualSha256.Equals(expectedSha256, StringComparison.OrdinalIgnoreCase))
            {
                _logger.LogError("SHA256 mismatch! Expected: {Expected}, Got: {Actual}",
                    expectedSha256, actualSha256);
                ConsoleUI.Log("ERR", "Update failed: SHA256 mismatch");
                return;
            }
            _logger.LogInformation("SHA256 verified");
            
            // Extract ZIP
            _logger.LogInformation("Extracting update...");
            ZipFile.ExtractToDirectory(zipPath, extractPath, true);
            
            // Create update script
            var updateScript = CreateUpdateScript(extractPath, InstallPath, version);
            
            // Execute update script (this will stop the service, replace files, and restart)
            _logger.LogInformation("Launching update script...");
            ConsoleUI.Log("INF", "Installing update, service will restart...");
            
            var psi = new ProcessStartInfo
            {
                FileName = "powershell.exe",
                Arguments = $"-ExecutionPolicy Bypass -NoProfile -File \"{updateScript}\"",
                UseShellExecute = true,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };
            
            script = Process.Start(psi)
                ?? throw new InvalidOperationException("powershell.exe did not start");
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Update failed");
            ConsoleUI.Log("ERR", $"Update failed: {ex.Message}");

            // Cleanup on failure
            try { Directory.Delete(tempDir, true); }
            catch (Exception cleanupEx) { _logger.LogDebug("Update folder {Folder} not deleted: {Error}", tempDir, cleanupEx.Message); }
            return;
        }

        // The script stops this service with Stop-Service, so Windows records a normal stop, and it
        // starts the new version itself. The agent must not end its own process here: an exit
        // without a stop request makes the Service Control Manager log event 7031 ("terminated
        // unexpectedly"), count a failure and run its recovery restart, which races the script
        // copying the new files. Keep running until the stop request cancels the wait; the
        // update folder stays, the script reads its files from there.
        using (script)
        {
            try
            {
                await script.WaitForExitAsync(ct).WaitAsync(UpdateScriptTimeout, ct);
                _logger.LogWarning(
                    "The update script ended (exit code {Code}) without stopping the agent: version {Version} " +
                    "was not installed, the agent keeps running {Current}. Details in update.log; next check in {Hours} h",
                    script.ExitCode, version, _currentVersion, _checkInterval.TotalHours);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                // The script is stopping the service: the normal way to end an update.
            }
            catch (TimeoutException)
            {
                _logger.LogWarning(
                    "The update script has not stopped the agent after {Minutes} min; the agent keeps running {Current}. " +
                    "Details in update.log", UpdateScriptTimeout.TotalMinutes, _currentVersion);
            }
        }
    }
    
    private string ComputeSha256(string filePath)
    {
        using var sha256 = SHA256.Create();
        using var stream = File.OpenRead(filePath);
        var hash = sha256.ComputeHash(stream);
        return BitConverter.ToString(hash).Replace("-", "");
    }
    
    private string CreateUpdateScript(string sourcePath, string targetPath, string version)
    {
        var scriptPath = Path.Combine(Path.GetTempPath(), "OctofleetUpdate", "update.ps1");
        
        var script = $@"
# Octofleet Auto-Update Script
# Version: {version}

$ErrorActionPreference = 'Stop'
$serviceName = 'OctofleetNodeAgent'
$sourcePath = '{sourcePath.Replace("'", "''")}'
$targetPath = '{targetPath.Replace("'", "''")}'
$newVersion = '{version}'
$logFile = Join-Path $env:windir 'Logs\Octofleet\update.log'

# Ensure log directory exists
$logDir = Split-Path $logFile -Parent
if (-not (Test-Path $logDir)) {{ New-Item -ItemType Directory -Path $logDir -Force | Out-Null }}

# Log function
function Log {{ 
    param($msg) 
    $line = ""[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $msg""
    Write-Host $line
    Add-Content -Path $logFile -Value $line -ErrorAction SilentlyContinue
}}

# Version comparison function
function Compare-Version {{
    param($installed, $new)
    try {{
        $instParts = $installed.Split('.') | ForEach-Object {{ [int]$_ }}
        $newParts = $new.Split('.') | ForEach-Object {{ [int]$_ }}
        for ($i = 0; $i -lt [Math]::Max($instParts.Count, $newParts.Count); $i++) {{
            $inst = if ($i -lt $instParts.Count) {{ $instParts[$i] }} else {{ 0 }}
            $newV = if ($i -lt $newParts.Count) {{ $newParts[$i] }} else {{ 0 }}
            if ($newV -gt $inst) {{ return 1 }}   # new is higher
            if ($newV -lt $inst) {{ return -1 }}  # new is lower (downgrade!)
        }}
        return 0  # equal
    }} catch {{
        return 0
    }}
}}

Log ""========================================""
Log ""Octofleet Update Script starting""
Log ""Source: $sourcePath""
Log ""Target: $targetPath""
Log ""Version: $newVersion""
Log ""========================================""

Start-Sleep -Seconds 3

try {{
    # Check installed version first - prevent downgrades!
    $existingExe = Join-Path $targetPath 'OctofleetAgent.Service.exe'
    if (Test-Path $existingExe) {{
        $installedVersion = (Get-Item $existingExe).VersionInfo.FileVersion
        # Clean up version string (remove .0 suffix if present)
        $installedVersion = ($installedVersion -split '\.')[0..2] -join '.'
        Log ""Installed version: $installedVersion, New version: $newVersion""
        
        $cmp = Compare-Version -installed $installedVersion -new $newVersion
        if ($cmp -le 0) {{
            Log ""ABORT: New version ($newVersion) is not higher than installed ($installedVersion) - skipping update""
            exit 0
        }}
        Log ""Proceeding with update: $installedVersion -> $newVersion""
    }} else {{
        Log ""No existing installation found, proceeding with fresh install""
    }}

    # Use the service that runs the agent executable: older installs registered it as
    # 'Octofleet Agent', new installs as OctofleetNodeAgent
    $agentExe = Join-Path $targetPath 'OctofleetAgent.Service.exe'
    foreach ($s in Get-CimInstance Win32_Service -ErrorAction SilentlyContinue) {{
        $path = ""$($s.PathName)"".Trim()
        if ($path.StartsWith('""')) {{
            $end = $path.IndexOf('""', 1)
            if ($end -gt 0) {{ $path = $path.Substring(1, $end - 1) }}
        }}
        if ($path -ieq $agentExe) {{ $serviceName = $s.Name; break }}
    }}
    Log ""Service: $serviceName""

    # Stop service
    Log 'Stopping service...'
    $svc = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
    if ($svc) {{
        if ($svc.Status -eq 'Running') {{
            Stop-Service -Name $serviceName -Force -ErrorAction Stop
            Log ""Service stopped""
        }} else {{
            Log ""Service was not running (Status: $($svc.Status))""
        }}
    }} else {{
        Log ""Service not found - will register after install""
    }}
    Start-Sleep -Seconds 3
    
    # Kill any remaining processes (retry loop) - the screen helper too: it runs in a user's session,
    # outside the service, and a running helper locks its file (the update then stopped halfway)
    for ($i = 0; $i -lt 3; $i++) {{
        $procs = Get-Process -Name 'OctofleetAgent*', 'OctofleetScreenHelper' -ErrorAction SilentlyContinue
        if ($procs) {{
            Log ""Killing $($procs.Count) remaining process(es)...""
            $procs | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }} else {{
            break
        }}
    }}
    
    # Check if files are locked
    $testExe = Join-Path $targetPath 'OctofleetAgent.Service.exe'
    if (Test-Path $testExe) {{
        try {{
            [IO.File]::OpenWrite($testExe).Close()
        }} catch {{
            Log ""WARNING: Executable is locked, waiting...""
            Start-Sleep -Seconds 5
        }}
    }}
    
    # Ensure target directory exists
    if (-not (Test-Path $targetPath)) {{
        Log ""Creating target directory: $targetPath""
        New-Item -ItemType Directory -Path $targetPath -Force | Out-Null
    }}
    
    # Backup old version (keep last 2)
    $backupDir = Join-Path $targetPath 'backups'
    $backupPath = $null
    if (-not (Test-Path $backupDir)) {{ New-Item -ItemType Directory -Path $backupDir -Force | Out-Null }}
    
    if (Test-Path $testExe) {{
        $backupName = ""backup_$(Get-Date -Format 'yyyyMMdd_HHmmss')""
        $backupPath = Join-Path $backupDir $backupName
        Log ""Backing up to $backupPath""
        New-Item -ItemType Directory -Path $backupPath -Force | Out-Null
        Copy-Item -Path (Join-Path $targetPath '*.exe') -Destination $backupPath -ErrorAction SilentlyContinue
        Copy-Item -Path (Join-Path $targetPath '*.dll') -Destination $backupPath -ErrorAction SilentlyContinue
        
        # Keep only last 2 backups
        Get-ChildItem $backupDir -Directory | Sort-Object CreationTime -Descending | Select-Object -Skip 2 | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    }}
    
    # Preserve config
    $configPath = Join-Path $targetPath 'config.json'
    $configBackup = $null
    if (Test-Path $configPath) {{
        $configBackup = Get-Content $configPath -Raw
        Log ""Config backed up""
    }}
    
    # Copy new files
    Log 'Installing new version...'
    try {{
        Copy-Item -Path (Join-Path $sourcePath '*') -Destination $targetPath -Force -Recurse -ErrorAction Stop
    }} catch {{
        # never leave a mix of two versions: put the previous one back, then report the failure
        Log ""Copy failed: $_""
        if ($backupPath -and (Test-Path $backupPath)) {{
            Copy-Item -Path (Join-Path $backupPath '*') -Destination $targetPath -Force -ErrorAction SilentlyContinue
            Log 'Previous version restored from the backup'
        }}
        throw
    }}
    Log ""Files copied""

    # The agent starts the screen helper for each screen session, and the helper ends with it. Older
    # installers also started it at every logon (HKLM Run), where it stayed and locked its file.
    Remove-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'OctofleetScreenHelper' -ErrorAction SilentlyContinue
    
    # Restore config if it existed
    if ($configBackup) {{
        $configBackup | Set-Content -Path $configPath -Force
        Log 'Config restored'
    }}
    
    # Verify service registration and fix if needed
    $expectedBinPath = Join-Path $targetPath 'OctofleetAgent.Service.exe'
    $svc = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
    
    if (-not $svc) {{
        # Service doesn't exist - create it
        Log ""Registering service...""
        $result = sc.exe create $serviceName binPath=""$expectedBinPath"" start=auto DisplayName=""Octofleet Agent""
        if ($LASTEXITCODE -eq 0) {{
            Log ""Service registered successfully""
            sc.exe description $serviceName ""Octofleet endpoint management agent"" | Out-Null
            sc.exe failure $serviceName reset=86400 actions=restart/5000/restart/10000/restart/30000 | Out-Null
        }} else {{
            Log ""ERROR: Failed to register service: $result""
            throw ""Service registration failed""
        }}
    }} else {{
        # Service exists - check and fix binary path if needed
        $regPath = ""HKLM:\SYSTEM\CurrentControlSet\Services\$serviceName""
        $currentBinPath = (Get-ItemProperty -Path $regPath -Name ImagePath -ErrorAction SilentlyContinue).ImagePath
        
        # Normalize paths for comparison (remove quotes, trim)
        $currentBinPathClean = $currentBinPath -replace '""', '' -replace ""'"", '' 
        $currentBinPathClean = $currentBinPathClean.Trim()
        
        if ($currentBinPathClean -ne $expectedBinPath) {{
            Log ""Fixing service path: '$currentBinPathClean' -> '$expectedBinPath'""
            sc.exe config $serviceName binPath=""$expectedBinPath"" | Out-Null
            if ($LASTEXITCODE -ne 0) {{
                Log ""WARNING: Could not update service path via sc.exe, trying registry...""
                Set-ItemProperty -Path $regPath -Name ImagePath -Value $expectedBinPath -ErrorAction Stop
            }}
            Log ""Service path updated""
        }} else {{
            Log ""Service path is correct""
        }}
    }}
    
    # Set DOTNET_BUNDLE_EXTRACT_BASE_DIR for Windows Server compatibility
    # (LocalSystem account may not have a valid TEMP directory)
    $extractDir = Join-Path $env:ProgramData 'Octofleet\extract'
    if (-not (Test-Path $extractDir)) {{
        Log ""Creating .NET extraction directory: $extractDir""
        New-Item -ItemType Directory -Path $extractDir -Force | Out-Null
    }}
    $currentEnv = (Get-ItemProperty ""HKLM:\SYSTEM\CurrentControlSet\Services\$serviceName"" -Name Environment -EA SilentlyContinue).Environment
    if (-not $currentEnv -or $currentEnv -notlike ""*DOTNET_BUNDLE_EXTRACT*"") {{
        Log ""Setting DOTNET_BUNDLE_EXTRACT_BASE_DIR for service...""
        reg add ""HKLM\SYSTEM\CurrentControlSet\Services\$serviceName"" /v Environment /t REG_MULTI_SZ /d ""DOTNET_BUNDLE_EXTRACT_BASE_DIR=$extractDir"" /f | Out-Null
    }}
    
    # Start service with retry
    Log 'Starting service...'
    $maxRetries = 3
    $started = $false
    
    for ($retry = 1; $retry -le $maxRetries; $retry++) {{
        try {{
            Start-Service -Name $serviceName -ErrorAction Stop
            Start-Sleep -Seconds 3
            
            $svc = Get-Service -Name $serviceName
            if ($svc.Status -eq 'Running') {{
                $started = $true
                Log ""Service started successfully on attempt $retry""
                break
            }} else {{
                Log ""WARNING: Service status is $($svc.Status) on attempt $retry""
            }}
        }} catch {{
            Log ""ERROR on attempt $retry : $_""
            if ($retry -lt $maxRetries) {{
                Log ""Retrying in 5 seconds...""
                Start-Sleep -Seconds 5
            }}
        }}
    }}
    
    if (-not $started) {{
        # Last resort - try to get more info
        Log ""FAILED to start service after $maxRetries attempts""
        Log ""Checking Windows Event Log...""
        $events = Get-WinEvent -FilterHashtable @{{LogName='System'; ProviderName='Service Control Manager'; Level=2; StartTime=(Get-Date).AddMinutes(-5)}} -MaxEvents 5 -ErrorAction SilentlyContinue
        foreach ($evt in $events) {{
            Log ""  Event: $($evt.Message)""
        }}
        
        # Check if exe exists and is valid
        if (Test-Path $expectedBinPath) {{
            $fileInfo = Get-Item $expectedBinPath
            Log ""Executable exists: $($fileInfo.Length) bytes, Version: $($fileInfo.VersionInfo.FileVersion)""
        }} else {{
            Log ""ERROR: Executable not found at $expectedBinPath!""
        }}
    }}
    
    Log ""========================================""
    if ($started) {{
        Log ""Update to v{version} COMPLETE!""
    }} else {{
        Log ""Update to v{version} FAILED - service did not start""
    }}
    Log ""========================================""
    
}} catch {{
    Log ""========================================""
    Log ""CRITICAL ERROR: $_""
    Log ""$($_.ScriptStackTrace)""
    Log ""========================================""
    
    # Try to start service anyway
    try {{
        Start-Service -Name $serviceName -ErrorAction SilentlyContinue
    }} catch {{}}
}}

# Cleanup (delayed to allow log review): only this update's folder (script, ZIP, extracted files).
# Its parent is the system temp folder, which belongs to every other program on the machine.
Start-Sleep -Seconds 10
try {{
    Remove-Item -Path $PSScriptRoot -Recurse -Force -ErrorAction SilentlyContinue
}} catch {{}}
";
        
        File.WriteAllText(scriptPath, script);
        return scriptPath;
    }
}

