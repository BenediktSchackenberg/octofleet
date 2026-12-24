# Build a release locally

Build the Windows agent and the server images on your own computer, for example when GitHub Actions is not available. The packages are the same as those of the workflow, and signed.

## Before you start

- A Windows computer with the newest .NET 10 SDK, and Docker for the server images
- The code-signing certificate, in the certificate store or on a smartcard
- All changes committed to `main`. To skip Actions, put `[skip ci]` into the commit message and run the tests yourself.

### Version rules

| Build | Version |
|---|---|
| Release | `<version>` from the tag `v<version>`, always higher than the last one and always from `main`. It always has an MSI. |
| Local or test build | `<version>.<n>`, set by `scripts/publish-local-agent-release.sh`. ZIP only: `Build-Release.ps1 -Msi` refuses four numbers. |
| Linux agent | `VERSION="<version>-linux"`, raised with every change to `agent.sh`. Local builds use `<version>-linux.local.<n>`. |

More: [Agent versions](agents/updates.md#agent-versions).

## Build the Windows agent

1. Run the tests:

   ```powershell
   ./tests/windows/Release-Package.Tests.ps1
   dotnet run --project tests/OctofleetAgent.Inventory.Tests -c Release
   ```

2. Check that the newest .NET SDK is installed. The agent contains its runtime.

   ```powershell
   $dotnetRelease = Invoke-RestMethod 'https://builds.dotnet.microsoft.com/dotnet/release-metadata/10.0/releases.json'
   $dotnetRuntime = $dotnetRelease.'latest-runtime'
   $dotnetSdk = $dotnetRelease.'latest-sdk'
   if ((dotnet --version).Trim() -ne $dotnetSdk) { throw "Use .NET SDK $dotnetSdk for this build" }
   if (-not (dotnet --list-runtimes | Select-String -SimpleMatch "Microsoft.NETCore.App $dotnetRuntime ")) { throw "Install the .NET SDK with runtime $dotnetRuntime first" }
   ```

3. Build from the clean commit. With a certificate in the Windows certificate store:

   ```powershell
   $version = Read-Host 'Release version (without v)'
   ./scripts/Build-Release.ps1 -Version $version -OutputPath "./release/v$version" -Msi -SigningThumbprint '<certificate thumbprint>'
   ```

   With a smartcard, export the **public** certificate to a `.cer` file. `certutil -scinfo` shows the provider and the key container. Enter the PIN only in the window of Windows.

   ```powershell
   ./scripts/Build-Release.ps1 -Version $version -OutputPath "./release/v$version" -Msi `
     -SigningCertificateFile './release/tools/certum-code-signing.cer' `
     -SigningCsp 'Microsoft Base Smart Card Crypto Provider' `
     -SigningKeyContainer '<container from certutil -scinfo>'
   ```

The script signs both programs and the MSI, checks the signatures and time stamps, and creates the ZIP and the MSI with their SHA-256 files. If signing fails, there is no package. Without signing parameters you get an unsigned test package. Nothing is uploaded unless you use `CreateRelease`.

## Build the server images

Use the same commit. Check the exit code after each command.

```powershell
$version = Read-Host 'Release version (without v)'
docker build --platform linux/amd64 --build-arg OCTOFLEET_VERSION="$version" -t "octofleet-backend:$version" ./backend
docker build --platform linux/amd64 -t "octofleet-frontend:$version" ./frontend
docker build --platform linux/amd64 -t "octofleet-pxe:$version" ./provisioning
docker save --output "./release/v$version/images.tar" "octofleet-backend:$version" "octofleet-frontend:$version" "octofleet-pxe:$version"
```

Then test the web UI, the start of the backend and the deployment configuration.

## Publish

1. Tag the tested commit and check the tag:

   ```powershell
   git tag "v$version"
   python scripts/check-release-version.py tag "v$version"
   ```

   The check refuses a version that is not higher than the newest release, and a commit that is not on `origin/main`. In this case, delete the tag with `git tag -d "v$version"` and use the next version.
2. Push the source and the tag.
3. Create a **draft** release on GitHub for the tag.
4. Attach the ZIP, the signed MSI, their checksum files, `images.tar` and `Install-OctofleetAgent.ps1` from the root of the repository.
5. Write the source commit, the test results, the image IDs, the signing results and the SHA-256 sums into the release notes. If Actions did not run, do not call the release verified by CI.
6. Check the attachments, then publish the draft.

## The workflow on GitHub

The workflow only makes unsigned test packages and publishes nothing, because the signing key is on the smartcard. Run it on the tag, not on a branch: **Run workflow → Use workflow from**, or

```powershell
gh workflow run release.yml --ref "v$version"
```

> [!WARNING]
> Never publish its unsigned MSI. Agents refuse to update with it.
