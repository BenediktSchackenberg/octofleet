# Build-Release.ps1
# Builds and packages the Octofleet Windows Agent for release
#
# Version: X.Y.Z for a release (its tag vX.Y.Z), or X.Y.Z.N for a local build N commits after release
# X.Y.Z (scripts/publish-local-agent-release.sh computes it from git). A local build is a ZIP only:
# Windows Installer compares just the first three fields of an MSI's ProductVersion, so 0.10.0.4 ->
# 0.10.0.5 would be no upgrade. An MSI and a public release need X.Y.Z.
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^\d+\.\d+\.\d+(\.[1-9]\d*)?$')]
    [string]$Version,
    
    [switch]$CreateRelease,

    # Also build OctofleetAgent-v<Version>.msi (installer/) from the same files as the ZIP
    [switch]$Msi,

    [string]$OutputPath = ".\release",

    [string]$SigningThumbprint,

    # Smartcards may expose the certificate without adding it to the Windows store.
    [string]$SigningCertificateFile,
    [string]$SigningCsp,
    [string]$SigningKeyContainer,

    [string]$TimestampServer = "http://time.certum.pl"
)

$ErrorActionPreference = "Stop"

if ($SigningThumbprint -and $SigningCertificateFile) {
    throw 'Choose either SigningThumbprint or SigningCertificateFile'
}
if ($SigningCertificateFile -and (-not $SigningCsp -or -not $SigningKeyContainer)) {
    throw 'SigningCertificateFile requires SigningCsp and SigningKeyContainer'
}
if (($SigningCsp -or $SigningKeyContainer) -and -not $SigningCertificateFile) {
    throw 'SigningCsp and SigningKeyContainer require SigningCertificateFile'
}
if ($CreateRelease -and -not ($SigningThumbprint -or $SigningCertificateFile)) {
    throw 'A public release requires signed executables and MSI; provide signing parameters'
}
if ($CreateRelease -and -not $Msi) {
    throw 'A public release must include the MSI; use -Msi'
}
$localBuild = $Version.Split('.').Count -eq 4
if ($localBuild -and ($Msi -or $CreateRelease)) {
    throw "Version $Version has a fourth part (a local build): build it as a ZIP only. An MSI or a release needs X.Y.Z (Windows Installer ignores a fourth field)"
}
# AssemblyVersion and FileVersion have four parts: X.Y.Z.0 for a release, X.Y.Z.N for a local build
$fourPartVersion = if ($localBuild) { $Version } else { "$Version.0" }

# Find solution/project
$projectPath = "$PSScriptRoot\..\src\OctofleetAgent.Service\OctofleetAgent.Service.csproj"
if (-not (Test-Path $projectPath)) {
    throw "Project not found: $projectPath"
}

Write-Host "Building Octofleet Windows Agent v$Version..." -ForegroundColor Cyan

# Use a new staging directory for every build. dotnet publish does not remove
# unrelated files, so never package the repository's old publish directory.
New-Item -ItemType Directory -Path $OutputPath -Force | Out-Null

# Build paths
$publishPath = Join-Path $OutputPath ("publish-" + [guid]::NewGuid().ToString('N'))
$zipPath = "$OutputPath\OctofleetAgent-v$Version.zip"

# Publish Service (self-contained, single file). IncludeAllContentForSelfExtract: the assemblies are unpacked
# once to ProgramData\Octofleet\extract and loaded from there - otherwise the runtime opens the 170 MB exe for
# every assembly and Microsoft Defender scans each open (36 x ~0.9 s, longer than the 30 s service start).
Write-Host "Publishing Service..." -ForegroundColor Yellow
dotnet publish $projectPath `
    -c Release `
    -r win-x64 `
    --self-contained true `
    -p:PublishSingleFile=true `
    -p:IncludeNativeLibrariesForSelfExtract=true `
    -p:IncludeAllContentForSelfExtract=true `
    -p:Version=$Version `
    -p:AssemblyVersion=$fourPartVersion `
    -p:FileVersion=$fourPartVersion `
    -p:InformationalVersion=$Version `
    -o $publishPath

if ($LASTEXITCODE -ne 0) {
    throw "Service build failed; refusing to package an incomplete release"
}

# Publish Screen Helper (self-contained, single file)
$helperProjectPath = "$PSScriptRoot\..\src\OctofleetScreenHelper\OctofleetScreenHelper.csproj"
if (Test-Path $helperProjectPath) {
    Write-Host "Publishing Screen Helper..." -ForegroundColor Yellow
    dotnet publish $helperProjectPath `
        -c Release `
        -r win-x64 `
        --self-contained true `
        -p:PublishSingleFile=true `
        -p:IncludeNativeLibrariesForSelfExtract=true `
        -p:IncludeAllContentForSelfExtract=true `
        -p:Version=$Version `
        -p:AssemblyVersion=$fourPartVersion `
        -p:FileVersion=$fourPartVersion `
        -p:InformationalVersion=$Version `
        -o $publishPath

    if ($LASTEXITCODE -ne 0) {
        throw "Screen Helper build failed; refusing to package an incomplete release"
    } else {
        Write-Host "Screen Helper included in release" -ForegroundColor Green
    }
} else {
    Write-Host "Screen Helper project not found - skipping" -ForegroundColor Yellow
}

# Copy installer script
$installerSrc = "$PSScriptRoot\..\Install-OctofleetAgent.ps1"
Copy-Item -LiteralPath $installerSrc -Destination $publishPath

# Fail before creating an archive if a legacy or unexpected agent is present.
& "$PSScriptRoot\Test-AgentPackage.ps1" -Path $publishPath `
    -RequireScreenHelper:(Test-Path $helperProjectPath)

# Sign before packaging so the checksum covers the signed executables.
if ($SigningThumbprint -or $SigningCertificateFile) {
    if ($SigningCertificateFile) {
        $certificatePath = (Resolve-Path -LiteralPath $SigningCertificateFile -ErrorAction Stop).Path
        $certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($certificatePath)
        $expectedThumbprint = $certificate.Thumbprint
        $certificate.Dispose()
        $signingArgs = @('/f', $certificatePath, '/csp', $SigningCsp, '/kc', $SigningKeyContainer)
    } else {
        $expectedThumbprint = $SigningThumbprint
        $signingArgs = @('/sha1', $SigningThumbprint)
    }
    $signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
    if (-not $signtool) {
        $signtool = Get-Item "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $signtool) { throw 'signtool.exe not found; install the Windows SDK before signing' }

    $executables = @(Get-ChildItem -LiteralPath $publishPath -Filter '*.exe' -File)
    & $signtool sign @signingArgs /fd SHA256 /tr $TimestampServer /td SHA256 @($executables.FullName)
    if ($LASTEXITCODE -ne 0) { throw 'Code signing failed; refusing to package an unsigned release' }
    foreach ($executable in $executables) {
        & $signtool verify /pa $executable.FullName
        if ($LASTEXITCODE -ne 0) { throw "Signature verification failed: $($executable.Name)" }
        $signature = Get-AuthenticodeSignature -LiteralPath $executable.FullName
        if ($signature.Status -ne 'Valid' -or
            $signature.SignerCertificate.Thumbprint -ne $expectedThumbprint -or
            -not $signature.TimeStamperCertificate) {
            throw "Unexpected signer or missing timestamp: $($executable.Name)"
        }
    }
}

# Create ZIP
Write-Host "Creating ZIP archive..." -ForegroundColor Yellow
Compress-Archive -Path "$publishPath\*" -DestinationPath $zipPath -Force

# Calculate hash
$hash = (Get-FileHash $zipPath -Algorithm SHA256).Hash
Write-Host "SHA256: $hash" -ForegroundColor Green

# Save hash to file
[System.IO.File]::WriteAllText(
    (Join-Path $OutputPath "OctofleetAgent-v$Version.sha256"),
    $hash,
    [System.Text.Encoding]::ASCII
)

if ($Msi) {
    # Same (validated, signed) files as the ZIP. The checksum file must not end in ".sha256":
    # agents and Install-OctofleetAgent.ps1 take a release's .sha256 asset as the ZIP's checksum.
    Write-Host "Building MSI..." -ForegroundColor Yellow
    $msiProject = "$PSScriptRoot\..\installer\OctofleetAgent.Installer.wixproj"
    $msiBuildPath = Join-Path $OutputPath ("msi-" + [guid]::NewGuid().ToString('N'))
    $agentFiles = (Resolve-Path -LiteralPath $publishPath).Path
    # The project adds the trailing separator. Ending this native argument with a backslash escapes
    # PowerShell's closing quote on Windows and breaks paths containing spaces.
    dotnet build $msiProject -c Release "-p:Version=$Version" "-p:AgentPublishDir=$agentFiles" -o $msiBuildPath
    if ($LASTEXITCODE -ne 0) {
        throw "MSI build failed"
    }
    $msiPath = "$OutputPath\OctofleetAgent-v$Version.msi"
    Copy-Item -LiteralPath (Join-Path $msiBuildPath "OctofleetAgent-v$Version.msi") -Destination $msiPath -Force

    if ($SigningThumbprint -or $SigningCertificateFile) {
        & $signtool sign @signingArgs /fd SHA256 /tr $TimestampServer /td SHA256 $msiPath
        if ($LASTEXITCODE -ne 0) { throw 'Code signing of the MSI failed' }
        & $signtool verify /pa $msiPath
        if ($LASTEXITCODE -ne 0) { throw 'MSI signature verification failed' }
        $msiSignature = Get-AuthenticodeSignature -LiteralPath $msiPath
        if ($msiSignature.Status -ne 'Valid' -or
            $msiSignature.SignerCertificate.Thumbprint -ne $expectedThumbprint -or
            -not $msiSignature.TimeStamperCertificate) {
            throw 'Unexpected MSI signer or missing timestamp'
        }
    }

    $msiHash = (Get-FileHash $msiPath -Algorithm SHA256).Hash
    [System.IO.File]::WriteAllText(
        (Join-Path $OutputPath "OctofleetAgent-v$Version.msi.sha256.txt"),
        $msiHash,
        [System.Text.Encoding]::ASCII
    )
}

Write-Host "`nBuild complete!" -ForegroundColor Green
Write-Host "  ZIP: $zipPath"
Write-Host "  Hash: $hash"
if ($Msi) {
    Write-Host "  MSI: $msiPath"
    Write-Host "  MSI hash: $msiHash"
}

# Create GitHub release if requested
if ($CreateRelease) {
    Write-Host "`nCreating GitHub release..." -ForegroundColor Yellow
    
    # Check for gh CLI
    if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
        Write-Warning "GitHub CLI (gh) not found. Please create release manually."
        Write-Host "  gh release create v$Version '$zipPath' --title 'v$Version' --notes 'See CHANGELOG.md'"
        exit 0
    }
    
    # Create release
    $releaseNotes = @"
## Octofleet Windows Agent v$Version

See [CHANGELOG.md](https://github.com/BenediktSchackenberg/octofleet/blob/main/CHANGELOG.md) for details.

### Installation
``````powershell
irm https://github.com/BenediktSchackenberg/octofleet/releases/download/v$Version/Install-OctofleetAgent.ps1 | iex
``````

### SHA256
``$hash``
"@
    
    gh release create "v$Version" $zipPath "$OutputPath\OctofleetAgent-v$Version.sha256" `
        $msiPath "$OutputPath\OctofleetAgent-v$Version.msi.sha256.txt" $installerSrc `
        --title "v$Version" `
        --notes $releaseNotes
    
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Release created successfully!" -ForegroundColor Green
    }
}
