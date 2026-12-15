<#
.SYNOPSIS
    Installs or updates the Octofleet Windows Agent.

.DESCRIPTION
    Downloads the latest release from GitHub and installs the Octofleet Windows Agent
    as a Windows Service. Supports enrollment tokens for automatic registration.

.PARAMETER GatewayUrl
    WebSocket URL to the Octofleet Gateway (e.g., ws://192.168.0.5:18789)

.PARAMETER GatewayToken
    Authentication token for the Gateway connection.

.PARAMETER EnrollToken
    Enrollment token for automatic registration with the inventory backend.

.PARAMETER ServerUrl
    HTTP(S) URL of the Octofleet backend, required for enrollment.

.PARAMETER InstallPath
    Installation directory. Default: C:\Program Files\Octofleet

.PARAMETER NoScreenHelper
    Leave out the Screen Helper (no remote screen view on this computer). By default it is installed;
    the agent starts it in the user's session for each screen session, and it ends with the session.

.PARAMETER Force
    Force reinstallation even if already installed.

.EXAMPLE
    # Interactive install
    .\Install-OctofleetAgent.ps1

.EXAMPLE
    # Silent install with parameters
    .\Install-OctofleetAgent.ps1 -GatewayUrl "ws://192.168.0.5:18789" -GatewayToken "mytoken"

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
    [switch]$NoScreenHelper,
    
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
$ServiceName = "Octofleet Agent"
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
    if (-not (Test-Path $currentConfig) -and -not $ServerUrl) {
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
    
    # Verify hash if available
    $hashAsset = $release.assets | Where-Object { $_.name -like "*.sha256" } | Select-Object -First 1
    if ($hashAsset) {
        Write-Status "Verifying checksum..."
        $expectedHash = (Invoke-RestMethod -Uri $hashAsset.browser_download_url).Split(" ")[0]
        $actualHash = (Get-FileHash -Path $tempZip -Algorithm SHA256).Hash
        if ($expectedHash -ne $actualHash) {
            Remove-Item $tempZip -Force
            throw "Checksum verification failed!"
        }
        Write-Status "Checksum verified" "Success"
    }
    
    # Stop existing service
    $service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($service) {
        Write-Status "Stopping existing service..."
        Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    }
    # a running screen helper (user session) locks its file
    Get-Process -Name "OctofleetScreenHelper" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    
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
    if (-not (Test-Path $configPath) -or $GatewayUrl -or $GatewayToken -or $ServerUrl -or $EnrollToken) {
        Write-Status "Creating configuration at $configPath..."
        $config = @{}
        if (Test-Path $configPath) {
            $existing = Get-Content -Raw -Path $configPath | ConvertFrom-Json
            foreach ($property in $existing.PSObject.Properties) { $config[$property.Name] = $property.Value }
        }
        if (-not $config.ContainsKey('DisplayName')) { $config.DisplayName = $env:COMPUTERNAME }
        if ($GatewayUrl) { $config.GatewayUrl = $GatewayUrl }
        if ($GatewayToken) { $config.GatewayToken = $GatewayToken }
        if ($ServerUrl) { $config.DiscoveryUrl = $ServerUrl.TrimEnd('/') }
        if ($EnrollToken) {
            $config.EnrollmentToken = $EnrollToken
            $config.Remove('EnrollmentTokenProtected')
            $config.Remove('InventoryApiKey')
            $config.Remove('InventoryApiKeyProtected')
            $config.Remove('InventoryApiUrl')
        }
        [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json -Depth 20), (New-Object System.Text.UTF8Encoding($false)))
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
    
    # Install service
    $exePath = Join-Path $InstallPath $ServiceExe
    if (-not $service) {
        Write-Status "Installing Windows Service..."
        & $exePath install
    }
    
    # Start service
    Write-Status "Starting service..."
    & $exePath start
    Start-Sleep -Seconds 2
    
    # Screen Helper: the agent starts it in the user's session for each screen session, and it ends with
    # the session - no auto-start at logon (older versions put it in HKLM Run, where it stayed running)
    $screenHelperExe = Join-Path $InstallPath "OctofleetScreenHelper.exe"
    Remove-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" -Name "OctofleetScreenHelper" -ErrorAction SilentlyContinue
    if ($NoScreenHelper -and (Test-Path $screenHelperExe)) {
        Remove-Item -Path $screenHelperExe -Force -ErrorAction SilentlyContinue
        Write-Status "Screen Helper left out (-NoScreenHelper)"
    }
    elseif (-not (Test-Path $screenHelperExe)) {
        Write-Status "Screen Helper not found in release - no remote screen view" "Warning"
    }
    
    # Verify
    $service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($service -and $service.Status -eq "Running") {
        Write-Status "Octofleet Agent v$versionClean installed successfully!" "Success"
        Write-Host ""
        Write-Host "Service Status: Running"
        Write-Host "Install Path:   $InstallPath"
        Write-Host "Config File:    $configPath"
        if (Test-Path $screenHelperExe) {
            Write-Host "Screen Helper:  installed (started for each screen session)"
        }
        Write-Host ""
        if (-not $EnrollToken) {
            Write-Host "NEXT STEP: Approve this node in the Octofleet Web UI." -ForegroundColor Yellow
        }
    }
    else {
        Write-Status "Service may not have started correctly. Check logs at: $InstallPath\logs\" "Warning"
    }
}

# Run installer
Install-OctofleetAgent
