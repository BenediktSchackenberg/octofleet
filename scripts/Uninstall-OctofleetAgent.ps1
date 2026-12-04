<#
.SYNOPSIS
    Removes the Octofleet agent from this machine.

.DESCRIPTION
    Stops and deletes the agent service (found by its executable, whatever its name, so
    both "OctofleetNodeAgent" and older "Octofleet Agent" installs are covered), ends
    remaining agent processes, removes the screen helper task, the program and data
    folders and the DOTNET_BUNDLE_EXTRACT_BASE_DIR machine variable. An agent installed by the
    MSI (Windows Installer has a product of the agent's UpgradeCode) is uninstalled with msiexec
    first; when msiexec fails (another installation running for minutes, an error) nothing is
    removed by hand - the MSI would stay registered while its files are gone - and the server is
    told, so the node is kept. Success is reported only when Windows Installer, the service, the
    folders and the processes are all gone.

    The Octofleet console runs this script through the "uninstall-agent" job (Remove node).
    Run it by hand, as Administrator, on machines the console can no longer reach; then
    delete the node in the console.

.EXAMPLE
    .\Uninstall-OctofleetAgent.ps1
#>
[CmdletBinding()]
param(
    [string]$InstallPath = "C:\Program Files\Octofleet",
    [string]$DataPath = (Join-Path $env:ProgramData "Octofleet"),
    [string]$LogPath = (Join-Path $env:windir "Logs\Octofleet"),
    [int]$DelaySeconds = 0,
    [string]$LogFile
)

$ErrorActionPreference = "Continue"

function Write-Log([string]$Message) {
    $line = "[{0:yyyy-MM-dd HH:mm:ss}] {1}" -f (Get-Date), $Message
    Write-Host $line
    if ($LogFile) { Add-Content -Path $LogFile -Value $line -ErrorAction SilentlyContinue }
}

# The agent MSI's UpgradeCode (installer/Package.wxs) - the same for every version
$UpgradeCode = "{E8F9D4A2-7B3C-4E5F-9A1D-2C6B8F0E3D7A}"

# The product codes Windows Installer has for the agent MSI (empty for a script install)
function Get-AgentMsiProducts {
    try {
        $wi = New-Object -ComObject WindowsInstaller.Installer
        @($wi.GetType().InvokeMember("RelatedProducts", "GetProperty", $null, $wi, [object[]]@([string]$UpgradeCode)) |
            ForEach-Object { [string]$_ } | Where-Object { $_ })
    } catch {
        throw "Windows Installer could not be queried: $($_.Exception.Message)"
    }
}

# Tells the server how the removal ended (console Remove: the job passes the address and a one-time token)
function Send-Result([string]$Result, [string]$Method, [string]$Detail) {
    if (-not ($env:OCTOFLEET_REMOVAL_URL -and $env:OCTOFLEET_REMOVAL_TOKEN -and $env:OCTOFLEET_REMOVAL_API_KEY)) { return }
    try {
        $body = @{ confirmationToken = $env:OCTOFLEET_REMOVAL_TOKEN; result = $Result; method = $Method; detail = $Detail } | ConvertTo-Json -Compress
        Invoke-RestMethod -Method Post -Uri $env:OCTOFLEET_REMOVAL_URL `
            -Headers @{ "X-API-Key" = $env:OCTOFLEET_REMOVAL_API_KEY } `
            -ContentType "application/json" -Body $body -TimeoutSec 15 -ErrorAction Stop | Out-Null
        Write-Log "Reported the removal to the server: $Result ($Method)"
    } catch {
        Write-Log "WARNING: the server could not be told ($Result): $_"
    }
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "This script requires Administrator privileges."
}

if ($DelaySeconds -gt 0) {
    Write-Log "Uninstalling the Octofleet agent in $DelaySeconds seconds..."
    Start-Sleep -Seconds $DelaySeconds
}

# Installed by the MSI: uninstall the package first, so Programs and Features and the detection
# rules of GPO/Intune/ConfigMgr do not keep a stale entry. Windows Installer decides; the marker
# the MSI writes is the fallback (a package removed by hand: msiexec answers 1605). The steps
# below remove what the MSI leaves behind (config, logs) and what a script install left.
try { $products = @(Get-AgentMsiProducts) }
catch {
    Send-Result "failed" "unknown" "$($_.Exception.Message)"
    throw
}
$marker = Get-ItemProperty -Path "HKLM:\SOFTWARE\Octofleet\Agent" -ErrorAction SilentlyContinue
if ($products.Count -eq 0 -and $marker.InstallSource -eq "msi" -and $marker.ProductCode -match '^\{[0-9A-Fa-f-]{36}\}$') {
    $products = @([string]$marker.ProductCode)
}
$method = if ($products.Count -gt 0) { "msi" } else { "script" }
Write-Log "Installed by: $method$(if ($products.Count) { ' (' + ($products -join ', ') + ')' })"
foreach ($code in $products) {
    # next to this script's own log (SYSTEM's temp folder: C:\Windows\SystemTemp on Windows 11 24H2 and
    # Server 2025, where $env:TEMP still says C:\Windows\Temp)
    $logDir = if ($LogFile) { Split-Path -Parent $LogFile } else { $env:TEMP }
    $msiLog = Join-Path $logDir "octofleet-msi-uninstall.log"
    $exit = $null
    # 1618: another installation is running - wait for it (Windows Update, a deployment), at most 5 minutes
    for ($attempt = 1; $attempt -le 10; $attempt++) {
        $msiexec = Start-Process -FilePath "msiexec.exe" -ArgumentList "/x $code /qn /norestart /l*v `"$msiLog`"" -Wait -PassThru
        $exit = $msiexec.ExitCode
        Write-Log "msiexec /x $code finished with exit code $exit (attempt $attempt)"
        if ($exit -ne 1618) { break }
        Start-Sleep -Seconds 30
    }
    # 0 removed, 1605 not installed (any more), 1641/3010 removed, restart started/needed
    if ($exit -notin 0, 1605, 1641, 3010) {
        $detail = "msiexec /x $code ended with $exit; the agent stays installed (log: $msiLog)"
        Write-Log "ERROR: $detail"
        Send-Result "failed" $method $detail
        throw "Agent removal failed: $detail"
    }
}

# Services that run the agent executable
$exePath = Join-Path $InstallPath "OctofleetAgent.Service.exe"
foreach ($svc in Get-CimInstance Win32_Service -ErrorAction SilentlyContinue) {
    $path = "$($svc.PathName)".Trim()
    if ($path.StartsWith('"')) {
        $end = $path.IndexOf('"', 1)
        if ($end -gt 0) { $path = $path.Substring(1, $end - 1) }
    }
    if ($path -ieq $exePath) {
        Write-Log "Stopping and deleting service '$($svc.Name)'"
        Stop-Service -Name $svc.Name -Force -ErrorAction SilentlyContinue
        sc.exe delete "$($svc.Name)" | Out-Null
    }
}

Get-Process -Name "OctofleetAgent.Service", "OctofleetScreenHelper" -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Log "Ending process $($_.Name) ($($_.Id))"
    Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
}

if (Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" -Name "OctofleetScreenHelper" -ErrorAction SilentlyContinue) {
    Write-Log "Removing the Screen Helper logon entry (HKLM Run)"
    Remove-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" -Name "OctofleetScreenHelper" -ErrorAction SilentlyContinue
}

schtasks.exe /Query /TN "OctofleetScreenHelper" 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Log "Removing scheduled task 'OctofleetScreenHelper'"
    schtasks.exe /Delete /TN "OctofleetScreenHelper" /F | Out-Null
}

Start-Sleep -Seconds 2
$allRemoved = $true
foreach ($dir in @($InstallPath, $DataPath, $LogPath)) {
    for ($attempt = 1; $attempt -le 3 -and (Test-Path $dir); $attempt++) {
        Remove-Item -Path $dir -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path $dir) { Start-Sleep -Seconds 2 }
    }
    if (Test-Path $dir) {
        Write-Log "WARNING: could not remove $dir"
        $allRemoved = $false
    } else { Write-Log "Removed $dir" }
}

if ([Environment]::GetEnvironmentVariable("DOTNET_BUNDLE_EXTRACT_BASE_DIR", "Machine")) {
    [Environment]::SetEnvironmentVariable("DOTNET_BUNDLE_EXTRACT_BASE_DIR", $null, "Machine")
    Write-Log "Removed machine variable DOTNET_BUNDLE_EXTRACT_BASE_DIR"
}

if (Get-Process -Name "OctofleetAgent.Service" -ErrorAction SilentlyContinue) {
    Write-Log "WARNING: the agent process is still running"
    $allRemoved = $false
}

try { $leftover = @(Get-AgentMsiProducts) }
catch {
    Send-Result "failed" $method "$($_.Exception.Message)"
    throw
}
if ($leftover.Count -gt 0) {
    Write-Log "WARNING: Windows Installer still has the agent MSI $($leftover -join ', ')"
    $allRemoved = $false
}

if (-not $allRemoved) {
    Send-Result "failed" $method "Removal incomplete: see $LogFile on the machine"
    throw "Agent removal is incomplete; the server will not delete the node"
}

Write-Log "Octofleet agent removed"
Send-Result "removed" $method ""

# The agent copied this script to the temp folder to run it: remove the copy (the logs stay)
if ($PSCommandPath -and (Split-Path -Leaf $PSCommandPath) -like "octofleet-uninstall-*.ps1") {
    Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
}
