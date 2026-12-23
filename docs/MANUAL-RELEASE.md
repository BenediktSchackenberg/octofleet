# Build a Windows agent release locally

Use this path when GitHub Actions is unavailable. It builds the same service and
screen helper as CI without installing or starting either program.

1. Commit the source changes to `main`. When Actions must not run, include
   `[skip ci]` in that commit message; run the checks locally. The version is
   the release tag `v$version`: it must be above the newest published release
   and on `main` (step 4 checks both; a version is never typed into a file).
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

4. Tag the tested commit as `v$version` and check the tag before pushing it.
   The check refuses a version that is not above the newest published release
   (the same or lower) and a tag whose commit is not on `origin/main`:

   ```powershell
   git tag "v$version"
   python scripts/check-release-version.py tag "v$version"
   ```

   On a refusal, delete the local tag (`git tag -d "v$version"`) and use the
   next version. Then push the source and the tag.
5. Create the GitHub release manually for that tag. Attach the ZIP, its checksum,
   the signed MSI, its checksum and repository-root `Install-OctofleetAgent.ps1`. Include the source commit and
   test results in the release notes. Verify the attachments before publishing.

The manual Actions workflow only creates unsigned test artifacts. It does not
publish a GitHub release: the Certum signing key stays on the local smartcard.
Run it on the release tag (*Run workflow*, *Use workflow from*: the tag, or
`gh workflow run release.yml --ref "v$version"`): it takes the version from the
tag, runs the same check as step 4 first, and stops on a branch.
Never upload its unsigned MSI as a production asset; MSI self-update rejects it.

## Version rules

- A release is `<version>` from its tag, forward only, from `main`.
- Local and test builds are `<version>.<n>` (`scripts/publish-local-agent-release.sh`
  computes it from git) and ZIPs only: Windows Installer ignores a fourth
  number, so `Build-Release.ps1 -Msi` refuses one. A release always has an MSI.
- The Linux agent's `VERSION="<version>-linux"` moves forward with every change
  to `agent.sh` (pull request check); builds that are not releases use
  `<version>-linux.local.<n>`.

Details: [Agent updates](agents/updates.md#agent-versions).

## Build the server images locally

Use the same clean source commit as the Windows package:

```powershell
$version = Read-Host 'Release version (without v)'
docker build --platform linux/amd64 --build-arg OCTOFLEET_VERSION="$version" -t "octofleet-backend:$version" ./backend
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
