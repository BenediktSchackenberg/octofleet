# Build a Windows agent release locally

Use this path when GitHub Actions is unavailable. It builds the same service and
screen helper as CI without installing or starting either program.

1. Choose an unused version and commit the source changes. When Actions must
   not run, include `[skip ci]` in that commit message; run the checks locally.
2. Run the regression checks:

   ```powershell
   ./tests/windows/Release-Package.Tests.ps1
   dotnet run --project tests/OctofleetAgent.Inventory.Tests -c Release
   ```

3. The agent is self-contained and carries the .NET runtime of the SDK that
   builds it. Check that the newest .NET 10 runtime is installed with its SDK:

   ```powershell
   $dotnetRelease = Invoke-RestMethod 'https://builds.dotnet.microsoft.com/dotnet/release-metadata/10.0/releases.json'
   $dotnetRuntime = $dotnetRelease.'latest-runtime'
   $dotnetSdk = $dotnetRelease.'latest-sdk'
   if ((dotnet --version).Trim() -ne $dotnetSdk) { throw "Use .NET SDK $dotnetSdk for this build" }
   if (-not (dotnet --list-runtimes | Select-String -SimpleMatch "Microsoft.NETCore.App $dotnetRuntime ")) { throw "Install the .NET SDK with runtime $dotnetRuntime first" }
   ```

   Build from the clean commit. If the code-signing certificate is in the
   Windows certificate store, supply its thumbprint:

   ```powershell
   $version = Read-Host 'Release version (without v)'
   ./scripts/Build-Release.ps1 -Version $version -OutputPath "./release/v$version" -Msi -SigningThumbprint '<certificate thumbprint>'
   ```

   For a smartcard certificate that is not in the store, export its **public**
   certificate to a `.cer` file and supply the provider and key container from
   `certutil -scinfo`. Keep the smartcard connected and enter the PIN only in
   the Windows prompt:

   ```powershell
   ./scripts/Build-Release.ps1 -Version $version -OutputPath "./release/v$version" -Msi `
     -SigningCertificateFile './release/tools/certum-code-signing.cer' `
     -SigningCsp 'Microsoft Base Smart Card Crypto Provider' `
     -SigningKeyContainer '<container from certutil -scinfo>'
   ```

   The script creates a fresh staging directory, validates its contents, signs
   both executables and the MSI, verifies their signatures and timestamps, and
   creates the ZIP and MSI with separate SHA256 files.
   Signing failure aborts packaging. Omitting signing parameters produces an
   unsigned test package. No files are uploaded unless `CreateRelease` is used.

4. Tag the tested commit as `v$version` and push the source and tag.
5. Create the GitHub release manually for that tag. Attach the ZIP, its checksum,
   the signed MSI, its checksum and repository-root `Install-OctofleetAgent.ps1`. Include the source commit and
   test results in the release notes. Verify the attachments before publishing.

The manual Actions workflow only creates unsigned test artifacts. It does not
publish a GitHub release: the Certum signing key stays on the local smartcard.
Never upload its unsigned MSI as a production asset; MSI self-update rejects it.

## Build the server images locally

Use the same clean source commit as the Windows package:

```powershell
$version = Read-Host 'Release version (without v)'
docker build --platform linux/amd64 -t "octofleet-backend:$version" ./backend
docker build --platform linux/amd64 -t "octofleet-frontend:$version" ./frontend
docker build --platform linux/amd64 -t "octofleet-pxe:$version" ./provisioning
docker save --output "./release/v$version/images.tar" "octofleet-backend:$version" "octofleet-frontend:$version" "octofleet-pxe:$version"
```

Check the exit code after each command before continuing. Validate the production
frontend build, backend imports and deployment configuration locally. Keep the
source commit, image IDs, executable signing results and artifact SHA256 sums
with the release. A local release must not be described as CI-verified when
GitHub Actions did not run.

Create a release draft through the GitHub API or CLI, targeting the exact source
commit. Attach the local artifacts, verify them, then publish the draft. No
workflow dispatch or successful Actions run is required for these local builds.
