<#
.SYNOPSIS
    Installs or updates the Octofleet Windows Agent.

.DESCRIPTION
    Downloads the latest release from GitHub and installs the Octofleet Windows Agent
    as a Windows Service. Supports enrollment tokens for automatic registration.

.PARAMETER GatewayUrl
    WebSocket URL to the Octofleet Gateway (e.g., ws://your-server:18789)

.PARAMETER GatewayToken
    Authentication token for the Gateway connection.

.PARAMETER EnrollToken
    Enrollment token for automatic registration with the inventory backend.

.PARAMETER ServerUrl
    HTTP(S) URL of the Octofleet backend, required with EnrollToken.

.PARAMETER InstallPath
    Installation directory. Default: C:\Program Files\Octofleet

.PARAMETER Force
    Force reinstallation even if already installed.

.EXAMPLE
    # Interactive install
    .\Install-OctofleetAgent.ps1

.EXAMPLE
    # Silent install with parameters
    .\Install-OctofleetAgent.ps1 -GatewayUrl "ws://your-server:18789" -GatewayToken "mytoken"

.EXAMPLE
    # Install with enrollment token (auto-registers)
    $env:OCTOFLEET_ENROLL_TOKEN = "enrollment-token"
    irm https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/Install-OctofleetAgent.ps1 | iex
#>

[CmdletBinding()]
param(
    [Parameter()]
    [string]$GatewayUrl = $env:OCTOFLEET_GATEWAY_URL,
    
    [Parameter()]
    [string]$GatewayToken = $env:OCTOFLEET_GATEWAY_TOKEN,
    
    [Parameter()]
    [string]$EnrollToken = $env:OCTOFLEET_ENROLL_TOKEN,

    [Parameter()]
    [string]$ServerUrl = $env:OCTOFLEET_SERVER_URL,
    
    [Parameter()]
    [string]$InstallPath = "C:\Program Files\Octofleet",
    
    [Parameter()]
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Faster downloads

# Force TLS 1.2 for GitHub
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# Constants
$RepoOwner = "BenediktSchackenberg"
$RepoName = "octofleet"
$ServiceName = "OctofleetNodeAgent"   # display name: "Octofleet Agent"
$ServiceExe = "OctofleetAgent.Service.exe"

function Write-Status {
    param([string]$Message, [string]$Type = "Info")
    $color = switch ($Type) {
        "Success" { "Green" }
        "Warning" { "Yellow" }
        "Error"   { "Red" }
        default   { "Cyan" }
    }
    Write-Host "[$Type] $Message" -ForegroundColor $color
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]$identity
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-LatestRelease {
    # Prefer the release published on the Octofleet server (same format as GitHub's API)
    $releaseServer = if ($ServerUrl) { $ServerUrl } else { $env:OCTOFLEET_API_URL }
    if ($releaseServer) {
        $serverUrl = "$($releaseServer.TrimEnd('/'))/api/v1/agent/releases/latest"
        try {
            Write-Status "Checking Octofleet server for an agent release..."
            $release = Invoke-RestMethod -Uri $serverUrl -TimeoutSec 15 -Headers @{ "User-Agent" = "Octofleet-Installer" }
            if ($release.assets | Where-Object { $_.name -like "*.zip" }) {
                Write-Status "Found release $($release.tag_name) on Octofleet server"
                return $release
            }
        }
        catch {
            Write-Status "No agent release on Octofleet server, falling back to GitHub" "Warning"
        }
    }

    Write-Status "Fetching latest release from GitHub..."
    $apiUrl = "https://api.github.com/repos/$RepoOwner/$RepoName/releases"
    
    try {
        $releases = Invoke-RestMethod -Uri $apiUrl -Headers @{ "User-Agent" = "Octofleet-Installer" }
        
        # Find the first release that has a ZIP asset
        foreach ($release in $releases) {
            $zipAsset = $release.assets | Where-Object { $_.name -like "*.zip" }
            if ($zipAsset) {
                Write-Status "Found release $($release.tag_name) with ZIP asset"
                return $release
            }
        }
        
        throw "No release found with ZIP asset"
    }
    catch {
        throw "Failed to fetch release info: $_"
    }
}

function Get-AgentService {
    # The service that runs the agent executable, whatever its name: older installs
    # registered it as "Octofleet Agent", new installs use $ServiceName
    $exePath = Join-Path $InstallPath $ServiceExe
    foreach ($svc in Get-CimInstance Win32_Service -ErrorAction SilentlyContinue) {
        $path = "$($svc.PathName)".Trim()
        if ($path.StartsWith('"')) {
            $end = $path.IndexOf('"', 1)
            if ($end -gt 0) { $path = $path.Substring(1, $end - 1) }
        }
        if ($path -ieq $exePath) { return Get-Service -Name $svc.Name }
    }
    return Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
}

function Get-InstalledVersion {
    $exePath = Join-Path $InstallPath $ServiceExe
    if (Test-Path $exePath) {
        return (Get-Item $exePath).VersionInfo.ProductVersion
    }
    return $null
}

function Install-OctofleetAgent {
    # Check admin rights
    if (-not (Test-Administrator)) {
        throw "This script requires Administrator privileges. Please run as Administrator."
    }
    if ($EnrollToken -and (-not $ServerUrl -or $ServerUrl -notmatch '^https?://')) {
        throw "-ServerUrl with an http:// or https:// backend URL is required with -EnrollToken."
    }
    $currentConfig = Join-Path $env:ProgramData "Octofleet\service-config.json"
    if (-not (Test-Path $currentConfig) -and -not $ServerUrl -and -not $env:OCTOFLEET_API_URL) {
        throw "-ServerUrl is required for a new installation."
    }
    
    Write-Status "Octofleet Windows Agent Installer" "Info"
    Write-Host ""
    
    # Get release info
    $release = Get-LatestRelease
    $tagName = $release.tag_name
    $version = $tagName -replace '^v', ''
    # Clean version - remove git hash suffix (e.g., "0.4.29+abc123" -> "0.4.29")
    $versionClean = ($version -split '\+')[0]
    
    Write-Status "Latest version: $versionClean"
    
    # Check if already installed
    $installedVersion = Get-InstalledVersion
    # Clean installed version too
    $installedVersionClean = if ($installedVersion) { ($installedVersion -split '\+')[0] } else { $null }
    
    if ($installedVersionClean -and -not $Force -and -not $EnrollToken -and -not $ServerUrl) {
        if ([Version]$installedVersionClean -ge [Version]$versionClean) {
            Write-Status "Already up to date (v$installedVersionClean)" "Success"
            return
        }
        Write-Status "Upgrading from v$installedVersionClean to v$versionClean" "Info"
    }
    
    # Find ZIP asset
    $zipAsset = $release.assets | Where-Object { $_.name -like "*.zip" } | Select-Object -First 1
    if (-not $zipAsset) {
        throw "No ZIP asset found in release $tagName"
    }
    
    # Ensure temp directory exists
    $tempDir = $env:TEMP
    if (-not $tempDir) { $tempDir = "C:\Windows\Temp" }
    if (-not (Test-Path $tempDir)) {
        New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    }
    
    # Download
    $tempZip = Join-Path $tempDir "OctofleetAgent-$version.zip"
    Write-Status "Downloading $($zipAsset.name) ($([math]::Round($zipAsset.size / 1MB, 1)) MB)..."
    
    # Use WebClient for better large file handling
    $webClient = New-Object System.Net.WebClient
    $webClient.Headers.Add("User-Agent", "Octofleet-Installer")
    try {
        $webClient.DownloadFile($zipAsset.browser_download_url, $tempZip)
    }
    finally {
        $webClient.Dispose()
    }
    
    if (-not (Test-Path $tempZip)) {
        throw "Download failed - file not found at $tempZip"
    }
    Write-Status "Downloaded successfully" "Success"
    
    # Verify hash (required: a release without its .sha256 file is incomplete)
    $hashAsset = $release.assets | Where-Object { $_.name -like "*.sha256" } | Select-Object -First 1
    if (-not $hashAsset) {
        Remove-Item $tempZip -Force
        throw "Release $($release.tag_name) has no SHA256 checksum file - not installing an unverified package"
    }
    Write-Status "Verifying checksum..."
    $expectedHash = "$(Invoke-RestMethod -Uri $hashAsset.browser_download_url)".Trim().Split(" ")[0]
    $actualHash = (Get-FileHash -Path $tempZip -Algorithm SHA256).Hash
    if (-not $expectedHash -or $expectedHash -ne $actualHash) {
        Remove-Item $tempZip -Force
        throw "Checksum verification failed!"
    }
    Write-Status "Checksum verified" "Success"
    
    # Stop existing service
    $service = Get-AgentService
    if ($service) {
        Write-Status "Stopping existing service..."
        Stop-Service -Name $service.Name -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    }
    
    # Extract
    Write-Status "Extracting to $InstallPath..."
    if (-not (Test-Path $InstallPath)) {
        New-Item -ItemType Directory -Path $InstallPath -Force | Out-Null
    }
    Expand-Archive -Path $tempZip -DestinationPath $InstallPath -Force
    
    # Cleanup temp file
    Remove-Item $tempZip -Force
    
    # Create config in ProgramData (where the service reads from)
    $configDir = Join-Path $env:ProgramData "Octofleet"
    $configPath = Join-Path $configDir "service-config.json"
    
    if (-not (Test-Path $configDir)) {
        New-Item -ItemType Directory -Force -Path $configDir | Out-Null
    }
    
    # Only create minimal config - agent will auto-register and get full config
    if (-not (Test-Path $configPath) -or $GatewayUrl -or $GatewayToken -or $env:OCTOFLEET_API_URL -or $ServerUrl -or $EnrollToken) {
        Write-Status "Creating configuration at $configPath..."
        
        $config = @{}
        if (Test-Path $configPath) {
            $previous = Get-Content -Raw -Path $configPath | ConvertFrom-Json
            foreach ($property in $previous.PSObject.Properties) { $config[$property.Name] = $property.Value }
        }
        if (-not $config.ContainsKey('DisplayName')) { $config.DisplayName = $env:COMPUTERNAME }

        # An interval set in an existing config stays (older installers wrote 30 minutes); new
        # installs use the agent's default (60 minutes, spread over the interval).
        $keepInterval = $null
        if (Test-Path $configPath) {
            try {
                $previous = Get-Content $configPath -Raw | ConvertFrom-Json
                if ($previous.ScheduledPushIntervalMinutes) { $keepInterval = [int]$previous.ScheduledPushIntervalMinutes }
            } catch { }
        }
        
        # New: env-based config from onboarding endpoint
        if ($EnrollToken) {
            $config.DiscoveryUrl = $ServerUrl.TrimEnd('/')
            $config.EnrollmentToken = $EnrollToken
            $config.Remove('EnrollmentTokenProtected')
            $config.Remove('InventoryApiKey')
            $config.Remove('InventoryApiKeyProtected')
            $config.Remove('InventoryApiUrl')
        }
        elseif ($env:OCTOFLEET_API_URL) {
            $config.InventoryApiUrl = $env:OCTOFLEET_API_URL
            $config.InventoryApiKey = if ($env:OCTOFLEET_API_KEY) { $env:OCTOFLEET_API_KEY } else { "" }
            $config.AutoPushInventory = $true
            $config.ScheduledPushEnabled = $true
            if ($keepInterval) { $config.ScheduledPushIntervalMinutes = $keepInterval }
            $config.AutoStart = $true
        }
        elseif ($ServerUrl) {
            $config.DiscoveryUrl = $ServerUrl.TrimEnd('/')
        }
        
        # Gateway config (optional)
        if ($GatewayUrl) { $config.GatewayUrl = $GatewayUrl }
        if ($GatewayToken) { $config.GatewayToken = $GatewayToken }
        
        [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json -Depth 20), (New-Object System.Text.UTF8Encoding($false)))
    }

    # The config holds the agent key: only SYSTEM and Administrators may use the folder
    # (ProgramData lets every local user read it and create files in it). The logs are in
    # C:\Windows\Logs\Octofleet. The service applies the same rules at every start, checks them
    # hourly and encrypts the key in the config for SYSTEM.
    Write-Status "Restricting $configDir to SYSTEM and Administrators..."
    & icacls.exe $configDir /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" /C | Out-Null
    if (Get-ChildItem -LiteralPath $configDir -Force) {
        & icacls.exe (Join-Path $configDir "*") /reset /T /C | Out-Null
    }
    
    # Fix .NET single-file extraction issue (required for some systems without proper TEMP)
    $extractDir = Join-Path $env:ProgramData "Octofleet\extract"
    if (-not (Test-Path $extractDir)) {
        Write-Status "Creating .NET bundle extraction directory..."
        New-Item -ItemType Directory -Path $extractDir -Force | Out-Null
    }
    [Environment]::SetEnvironmentVariable("DOTNET_BUNDLE_EXTRACT_BASE_DIR", $extractDir, "Machine")
    $env:DOTNET_BUNDLE_EXTRACT_BASE_DIR = $extractDir
    Write-Status "Set DOTNET_BUNDLE_EXTRACT_BASE_DIR to $extractDir" "Success"
    
    # Install service (the agent exe has no "install"/"start" commands; register it like AutoUpdater.cs does)
    $exePath = Join-Path $InstallPath $ServiceExe
    if (-not $service) {
        Write-Status "Installing Windows Service..."
        New-Service -Name $ServiceName -BinaryPathName "`"$exePath`"" -DisplayName "Octofleet Agent" -Description "Octofleet endpoint management agent" -StartupType Automatic | Out-Null
        sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/10000/restart/30000 | Out-Null
        $service = Get-Service -Name $ServiceName
    }
    
    # Start service
    Write-Status "Starting service..."
    Start-Service -Name $service.Name
    Start-Sleep -Seconds 2
    
    # Verify
    $service = Get-Service -Name $service.Name -ErrorAction SilentlyContinue
    if ($service -and $service.Status -eq "Running") {
        Write-Status "Octofleet Agent v$versionClean installed successfully!" "Success"
        Write-Host ""
        Write-Host "Service Status: Running"
        Write-Host "Install Path:   $InstallPath"
        Write-Host "Config File:    $configPath"
        Write-Host ""
        if (-not $EnrollToken -and -not $env:OCTOFLEET_API_KEY) {
            Write-Host "NEXT STEP: Approve this node in the Octofleet Web UI." -ForegroundColor Yellow
        }
    }
    else {
        Write-Status "Service may not have started correctly. Check logs at: $InstallPath\logs\" "Warning"
    }
}

# Run installer
Install-OctofleetAgent

