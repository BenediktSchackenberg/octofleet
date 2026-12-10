# Offline regression tests. dotnet is mocked: no agent or installer is executed.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$testRoot = Join-Path $repoRoot ('tests/reports/package-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot -Force | Out-Null
$checks = 0
$failureState = @{ Project = '' }

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
    $script:checks++
    Write-Host "PASS: $Message"
}

function Assert-Throws([scriptblock]$Action, [string]$Message) {
    $threw = $false
    try { & $Action } catch { $threw = $true }
    Assert-True $threw $Message
}

function dotnet {
    $project = [string]$args[1]
    $destination = [string]$args[[Array]::IndexOf($args, '-o') + 1]
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    if ($project -like '*.wixproj') {
        # MSI build: record which files it was given, write a synthetic MSI
        $version = ([string]($args | Where-Object { "$_" -like '-p:Version=*' })).Substring(11)
        $failureState.MsiFiles = ([string]($args | Where-Object { "$_" -like '-p:AgentPublishDir=*' })).Substring(19)
        $global:LASTEXITCODE = 0
        Set-Content -LiteralPath (Join-Path $destination "OctofleetAgent-v$version.msi") -Value 'Synthetic MSI fixture; never run'
        return
    }
    $name = if ($project -like '*OctofleetScreenHelper*') { 'OctofleetScreenHelper' } else { 'OctofleetAgent.Service' }
    # a function gets -p:Name=value split into tokens: read the versions from the joined arguments
    $joined = $args -join ' '
    foreach ($property in @('FileVersion', 'AssemblyVersion')) {
        $failureState["$name.$property"] = if ($joined -match "$property=\s*(\S+)") { $Matches[1] } else { $null }
    }
    $global:LASTEXITCODE = 0
    if ($failureState.Project -eq $name) {
        $global:LASTEXITCODE = 1
        return
    }
    Set-Content -LiteralPath (Join-Path $destination "$name.exe") -Value 'Synthetic executable fixture; never run'
    Set-Content -LiteralPath (Join-Path $destination "$name.pdb") -Value 'Synthetic symbols'
}

try {
    # git archive runs with the machine's Git settings. Release shell scripts must
    # remain LF even when the archive is built on a Windows checkout.
    $shellArchive = Join-Path $testRoot 'shell-scripts.zip'
    & git -C $repoRoot archive --format=zip "--output=$shellArchive" HEAD -- setup.sh linux-agent/agent.sh
    if ($LASTEXITCODE -ne 0) { throw 'Could not archive release shell scripts' }
    $shellZip = [System.IO.Compression.ZipFile]::OpenRead($shellArchive)
    try {
        foreach ($name in @('setup.sh', 'linux-agent/agent.sh')) {
            $entry = $shellZip.GetEntry($name)
            if (-not $entry) { throw "Missing release shell script: $name" }
            $stream = $entry.Open()
            $buffer = [System.IO.MemoryStream]::new()
            try {
                $stream.CopyTo($buffer)
                Assert-True (-not ($buffer.ToArray() -contains 13)) "$name keeps LF line endings in a Windows source archive"
            } finally {
                $stream.Dispose()
                $buffer.Dispose()
            }
        }
    } finally { $shellZip.Dispose() }

    # Exercise the real builder in a small synthetic checkout.
    $fixtureRepo = Join-Path $testRoot 'repo'
    foreach ($directory in @('scripts', 'src/OctofleetAgent.Service', 'src/OctofleetScreenHelper', 'publish')) {
        New-Item -ItemType Directory -Path (Join-Path $fixtureRepo $directory) -Force | Out-Null
    }
    Copy-Item -LiteralPath (Join-Path $repoRoot 'scripts/Build-Release.ps1'), (Join-Path $repoRoot 'scripts/Test-AgentPackage.ps1') -Destination (Join-Path $fixtureRepo 'scripts')
    Set-Content -LiteralPath (Join-Path $fixtureRepo 'src/OctofleetAgent.Service/OctofleetAgent.Service.csproj') -Value '<Project />'
    Set-Content -LiteralPath (Join-Path $fixtureRepo 'src/OctofleetScreenHelper/OctofleetScreenHelper.csproj') -Value '<Project />'
    Set-Content -LiteralPath (Join-Path $fixtureRepo 'Install-OctofleetAgent.ps1') -Value '# Synthetic installer; never run'
    Set-Content -LiteralPath (Join-Path $fixtureRepo 'publish/OpenClawAgent.Service.exe') -Value 'Legacy tracked fixture'
    $output = Join-Path $testRoot 'output'
    New-Item -ItemType Directory -Path (Join-Path $output 'publish') -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $output 'publish/OpenClawAgent.Service.exe') -Value 'Stale build fixture'
    Set-Content -LiteralPath (Join-Path $output 'keep.txt') -Value 'Existing user file'
    $builder = Join-Path $fixtureRepo 'scripts/Build-Release.ps1'
    Assert-Throws { & $builder -Version '1.2.3' -CreateRelease -Msi -OutputPath $output } 'Public release rejects missing signing parameters'
    Assert-Throws { & $builder -Version '1.2.3' -SigningThumbprint 'abc' -SigningCertificateFile 'cert.cer' -SigningCsp 'provider' -SigningKeyContainer 'key' -OutputPath $output } 'Builder rejects ambiguous certificate selection'
    Assert-Throws { & $builder -Version '1.2.3' -SigningCertificateFile 'cert.cer' -OutputPath $output } 'Smartcard signing requires provider and key container'
    Assert-Throws { & $builder -Version '1.2.3' -SigningCsp 'provider' -SigningKeyContainer 'key' -OutputPath $output } 'Provider and key container require a certificate file'
    & $builder -Version '1.2.3' -OutputPath $output

    $zipPath = Join-Path $output 'OctofleetAgent-v1.2.3.zip'
    $archive = [System.IO.Compression.ZipFile]::OpenRead($zipPath)
    try {
        $names = @($archive.Entries.FullName)
        Assert-True ($names.Count -eq 5) 'ZIP contains only the fresh service, helper, symbols and installer'
        Assert-True ('OctofleetAgent.Service.exe' -in $names -and 'OctofleetScreenHelper.exe' -in $names -and 'Install-OctofleetAgent.ps1' -in $names) 'Required files are at archive root'
        Assert-True (@($names | Where-Object { $_ -like '*OpenClaw*' }).Count -eq 0) 'Stale OpenClaw binaries do not enter the ZIP'
    } finally { $archive.Dispose() }
    Assert-True (Test-Path -LiteralPath (Join-Path $output 'keep.txt')) 'Build preserves unrelated output files'
    $checksum = (Get-Content -LiteralPath (Join-Path $output 'OctofleetAgent-v1.2.3.sha256') -Raw).Trim()
    Assert-True ($checksum -eq (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash) 'Checksum matches the generated ZIP'
    Assert-True (([System.IO.File]::ReadAllBytes((Join-Path $output 'OctofleetAgent-v1.2.3.sha256'))).Length -eq 64) 'ZIP checksum is exactly 64 ASCII bytes'
    Assert-True ($failureState['OctofleetAgent.Service.AssemblyVersion'] -eq '1.2.3.0' -and $failureState['OctofleetAgent.Service.FileVersion'] -eq '1.2.3.0') 'A release X.Y.Z has the assembly and file version X.Y.Z.0'

    # A local build X.Y.Z.N (publish-local-agent-release.sh): all four parts in the EXE, the ZIP only
    $localOutput = Join-Path $testRoot 'local'
    & $builder -Version '1.2.3.4' -OutputPath $localOutput
    Assert-True (Test-Path -LiteralPath (Join-Path $localOutput 'OctofleetAgent-v1.2.3.4.zip')) 'A local build X.Y.Z.N is packaged as OctofleetAgent-vX.Y.Z.N.zip'
    Assert-True ($failureState['OctofleetAgent.Service.AssemblyVersion'] -eq '1.2.3.4' -and $failureState['OctofleetScreenHelper.FileVersion'] -eq '1.2.3.4') 'A local build has the assembly and file version X.Y.Z.N'
    $localMsiOutput = Join-Path $testRoot 'local-msi'
    Assert-Throws { & $builder -Version '1.2.3.4' -OutputPath $localMsiOutput -Msi } 'A local build X.Y.Z.N is refused as an MSI (Windows Installer ignores a fourth field)'
    Assert-True (-not (Test-Path -LiteralPath $localMsiOutput)) 'A refused MSI build creates nothing'
    foreach ($bad in @('1.2.3.0', '1.2', '1.2.3.4.5', 'v1.2.3', '1.2.3-local')) {
        Assert-Throws { & $builder -Version $bad -OutputPath (Join-Path $testRoot 'bad') } "Version '$bad' is refused"
    }

    # Reject contamination before an archive can be published.
    $staging = (Get-ChildItem -LiteralPath $output -Directory -Filter 'publish-*' | Select-Object -First 1).FullName
    $validator = Join-Path $fixtureRepo 'scripts/Test-AgentPackage.ps1'
    $legacy = Join-Path $staging 'OPENCLAWagent.Service.pdb'
    Set-Content -LiteralPath $legacy -Value 'Legacy symbols'
    Assert-Throws { & $validator -Path $staging -RequireScreenHelper } 'Validator rejects legacy artifacts case-insensitively'
    Remove-Item -LiteralPath $legacy
    $unexpected = Join-Path $staging 'Unexpected.exe'
    Set-Content -LiteralPath $unexpected -Value 'Unexpected fixture'
    Assert-Throws { & $validator -Path $staging -RequireScreenHelper } 'Validator rejects unexpected executables'
    Remove-Item -LiteralPath $unexpected
    $nestedDir = Join-Path $staging 'nested'
    New-Item -ItemType Directory -Path $nestedDir | Out-Null
    $nestedExe = Join-Path $nestedDir 'OctofleetAgent.Service.exe'
    Set-Content -LiteralPath $nestedExe -Value 'Misplaced executable'
    Assert-Throws { & $validator -Path $staging -RequireScreenHelper } 'Validator rejects nested executables'
    Remove-Item -LiteralPath $nestedExe
    Remove-Item -LiteralPath (Join-Path $staging 'OctofleetScreenHelper.exe')
    Assert-Throws { & $validator -Path $staging -RequireScreenHelper } 'Validator rejects missing required helper'

    # -Msi: the MSI is built from the validated files of the ZIP and gets its own checksum file,
    # which must not end in .sha256 (agents take a release's .sha256 asset as the ZIP checksum)
    $msiOutput = Join-Path $testRoot 'msi'
    & $builder -Version '1.2.5' -OutputPath $msiOutput -Msi
    $msiPath = Join-Path $msiOutput 'OctofleetAgent-v1.2.5.msi'
    Assert-True (Test-Path -LiteralPath $msiPath) 'MSI is built next to the ZIP'
    Assert-True (Test-Path -LiteralPath (Join-Path $failureState.MsiFiles 'OctofleetAgent.Service.exe')) 'MSI is built from the validated publish folder'
    $msiChecksum = (Get-Content -LiteralPath (Join-Path $msiOutput 'OctofleetAgent-v1.2.5.msi.sha256.txt') -Raw).Trim()
    Assert-True ($msiChecksum -eq (Get-FileHash -LiteralPath $msiPath -Algorithm SHA256).Hash) 'MSI checksum matches the MSI'
    Assert-True (([System.IO.File]::ReadAllBytes((Join-Path $msiOutput 'OctofleetAgent-v1.2.5.msi.sha256.txt'))).Length -eq 64) 'MSI checksum is exactly 64 ASCII bytes'
    $shaFiles = @(Get-ChildItem -LiteralPath $msiOutput -Filter '*.sha256' -File)
    Assert-True ($shaFiles.Count -eq 1 -and $shaFiles[0].Name -eq 'OctofleetAgent-v1.2.5.sha256') 'The only .sha256 file is the ZIP checksum'

    foreach ($failed in @('OctofleetAgent.Service', 'OctofleetScreenHelper')) {
        $failureState.Project = $failed
        $failureOutput = Join-Path $testRoot $failed
        Assert-Throws { & $builder -Version '1.2.4' -OutputPath $failureOutput } "Failed $failed build aborts packaging"
        Assert-True (-not (Test-Path -LiteralPath (Join-Path $failureOutput 'OctofleetAgent-v1.2.4.zip'))) "Failed $failed build creates no ZIP"
    }
    Write-Host "All $checks release packaging checks passed."
}
finally {
    # Delete only the unique fixture directory created under this checkout.
    $reportsRoot = [System.IO.Path]::GetFullPath((Join-Path $repoRoot 'tests/reports'))
    $resolvedTestRoot = [System.IO.Path]::GetFullPath($testRoot)
    if (-not $resolvedTestRoot.StartsWith($reportsRoot + [System.IO.Path]::DirectorySeparatorChar)) {
        throw 'Unsafe test cleanup path'
    }
    Remove-Item -LiteralPath $resolvedTestRoot -Recurse -Force
    Remove-Item Function:dotnet
    $global:LASTEXITCODE = 0
}
