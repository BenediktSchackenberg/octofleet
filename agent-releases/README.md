# Agent releases

Windows agent releases served by the backend at `/api/v1/agent/releases/latest`.
The installer and the agent's auto-updater check this server first and only fall
back to GitHub when no release is published here (see `UpdateFromServer` /
`UpdateFallbackToGitHub` in `service-config.json`).

Each release is a pair of files, as produced by `scripts/Build-Release.ps1`:

```
OctofleetAgent-v0.7.2.zip
OctofleetAgent-v0.7.2.sha256
```

The newest version in this folder is offered to agents. To build one from the
current checkout:

```bash
sudo bash scripts/publish-local-agent-release.sh 0.7.2
```

To serve an official release instead, download its ZIP and SHA256 file from
GitHub into this folder.

## MSI

Agents installed with the MSI (double-click, `msiexec`) update with the MSI:
they ask `/api/v1/agent/releases/latest?package=msi` for the newest MSI here
and install it with `msiexec` (a major upgrade; the configuration stays).
Put the MSI and its checksum file next to the ZIPs, with the names the GitHub
release uses:

```
OctofleetAgent-v0.7.2.msi
OctofleetAgent-v0.7.2.msi.sha256.txt
```

The MSI is built on Windows only (`scripts/Build-Release.ps1 -Msi`; the
Actions workflow makes unsigned test packages only); `publish-local-agent-release.sh` builds the ZIP. ZIPs and
MSIs are looked up separately, so a folder may hold an MSI for some versions
only. For self-update, publish a code-signed MSI from a production release:
the agent verifies its Windows signature and requires the installed agent's
trusted publisher. An unsigned build or a checksum from the same server is
not enough. Agents deployed by Group Policy, Intune or ConfigMgr do not update
themselves: that tool installs the new MSI (see `installer/README.md`).
