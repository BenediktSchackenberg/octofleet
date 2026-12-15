# Agent releases

Windows agent releases served by the backend at `/api/v1/agent/releases/latest`.
The installer and the agent's auto-updater check this server first and only fall
back to GitHub when no release is published here (see `UpdateFromServer` /
`UpdateFallbackToGitHub` in `service-config.json`).

Each release is a pair of files, as produced by `scripts/Build-Release.ps1`:

```
OctofleetAgent-v<version>.zip
OctofleetAgent-v<version>.sha256
```

This folder is yours: the backend reads it and never writes to it. Next to it the
server keeps a **mirror** of the newest GitHub release (below); per package the
newest version of both is offered, and a file here wins over the mirror's copy
of the same version.

The newest version in this folder is offered to agents (`<version>`: the release number without the `v`, as in the file names). To build one from the
current checkout, run on the Octofleet server (Linux; the script builds the
Windows agent in a .NET SDK container, so it needs Docker):

```bash
sudo bash scripts/publish-local-agent-release.sh
```

The script sets the version from git: `<version>.<n>`, the newest release in the
checkout's history and the commits since it. It sorts above that release and
below the next one, so agents update to the build and later take the next
release by themselves. It refuses a version that is not above the newest build
in this folder; a local build is a ZIP only, no MSI
([docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md#agent-versions)).

`sudo` is only needed because a server installation's checkout, and with it this
folder, belongs to root. To build as a user in the `docker` group, check the
version against this folder, write the files to another folder and copy them in:

```bash
version=$(bash scripts/publish-local-agent-release.sh --version-only)
AGENT_RELEASES_DIR=~/agent-staging bash scripts/publish-local-agent-release.sh "$version"
sudo install -m 644 ~/agent-staging/OctofleetAgent-v"$version".* agent-releases/
```

Only the newest version is needed for updates; older pairs can be deleted
(each ZIP is about 100 MB).

Official releases do not have to be copied here: the mirror (below) downloads
them. To serve one by hand (a server without internet access), see
[A server without internet access](#a-server-without-internet-access).

## MSI

Agents installed with the MSI (double-click, `msiexec`) update with the MSI:
they ask `/api/v1/agent/releases/latest?package=msi` for the newest MSI here
and install it with `msiexec` (a major upgrade; the configuration stays).
Put the MSI and its checksum file next to the ZIPs, with the names the GitHub
release uses:

```
OctofleetAgent-v<version>.msi
OctofleetAgent-v<version>.msi.sha256.txt
```

The MSI is built on Windows only (`scripts/Build-Release.ps1 -Msi`; the
Actions workflow makes unsigned test packages only); `publish-local-agent-release.sh` builds the ZIP. ZIPs and
MSIs are looked up separately, so a folder may hold an MSI for some versions
only. For self-update, publish a code-signed MSI from a production release:
the agent verifies its Windows signature and requires the installed agent's
trusted publisher. An unsigned build or a checksum from the same server is
not enough. Agents deployed by Group Policy, Intune or ConfigMgr do not update
themselves: that tool installs the new MSI (see `installer/README.md`).

## Mirror of the GitHub releases

The backend keeps the newest release of GitHub's `BenediktSchackenberg/octofleet`
(not drafts or prereleases) in its own folder, `/app/agent-releases-mirror` in the
backend container (the Docker volume `agent_release_mirror`): the MSI with its
`.msi.sha256.txt` and the ZIP with its `.sha256`, under the same names as here. So a
server no longer pins agents to the version someone once copied into this folder.

- **When:** 90 seconds after the backend starts, then every hour, 6 hours, day or
  week (*Admin -> Agents*, below; an unchanged release costs one request, answered
  *304 Not Modified*), and with **Check now** in *Admin -> Agents*. GitHub's rate
  limits are respected.
- **Checks before a file is offered:** it is downloaded to a temporary name; its
  SHA256 must match the release's checksum file; the MSI's Authenticode signature
  must be valid (`osslsigncode`; when the certificate authority's revocation list
  cannot be read, the signature is checked without it and the page says so) and
  its signer must be the pinned publisher (`AGENT_RELEASE_PUBLISHER`, by default
  `CN=Open Source Developer Jan-Benedikt Schackenberg`) - and the signer of the MSI
  the server offers now, if that one is signed; its version must be newer than what
  the server offers (never a downgrade). Then it is renamed into place. A file that
  fails a check is deleted and not offered; the error stays on the page.
- **ZIPs** are not Authenticode-signed: their trust is GitHub's (HTTPS from
  github.com and the SHA256 from the same release). The agent checks the ZIP's
  SHA256 again before it installs it; an MSI is checked again by the agent itself
  (Windows signature, same publisher as the installed agent).
- **Kept:** the newest two versions per package; older mirror files are deleted.
  Nothing in this folder is ever deleted or replaced.
- **Off:** the switch in *Admin -> Agents*, or `AGENT_RELEASE_MIRROR=off` in `.env`
  (below). Nothing is downloaded; the server keeps offering the packages the
  mirror downloaded before and what is in this folder.
- **Upgrade:** nothing to do. `docker compose up -d` creates the new volume; files
  in this folder keep being offered as before (a newer release from the mirror
  wins).

*Admin -> Agents* shows what the server offers (ZIP, MSI, Linux agent and where
each comes from), the mirror's last check and error, and the agents that are
older than that.

### On, off and how often

*Admin -> Agents -> Agent releases on this server -> Release mirror* has a switch
and the interval (every hour - the default -, every 6 hours, daily, weekly).
Changing them needs `settings:write`, is written to the audit log
(`settings.agent_release_mirror`) and applies at once, without a restart: a
change wakes the scheduler, so a shorter interval or turning the mirror on starts
a check that is due right away. The setting is stored in `system_settings`
(key `agent_release_mirror`, `{"enabled": true, "interval_hours": 1}`);
the API is `GET`/`PUT /api/v1/admin/agent-releases/setting`.

`AGENT_RELEASE_MIRROR` in `.env` decides first:

| `AGENT_RELEASE_MIRROR` | Setting | Mirror |
|---|---|---|
| unset or `on` | on (default) | checks GitHub at the chosen interval |
| unset or `on` | off | off |
| `off` | any | off - the switch is disabled with *Turned off by the server configuration (AGENT_RELEASE_MIRROR=off)* |

Use `AGENT_RELEASE_MIRROR=off` for locked-down installs where nobody may turn the
mirror on from the web interface. Off - either way - means no request to GitHub at
all (no DNS lookup, no signature check). The packages the mirror downloaded before
keep being offered (*Off - serving the packages already downloaded (<versions>)*),
and files you put into this folder are offered as always.

### When GitHub cannot be reached

A failed check is tried again after 15 minutes, then 30 minutes, 1 hour, 2 hours
and so on, never later than the interval. The backend log gets **one** WARNING
when checks start failing (`GitHub not reachable: <reason>; retrying, next at
<time>`), the further failures at DEBUG, and one INFO when a check works again
(`GitHub reachable again (<n> failed checks since <time>)`). *Admin -> Agents*
shows *GitHub not reachable since <time> (<n> failed checks), next try <time>*.
Agents are not affected: they get what the server offers. A rate limit from
GitHub (403/429, `Retry-After`) is waited out as before.

### Through a proxy

The backend uses the standard proxy variables. Set them on the backend container,
e.g. in `docker-compose.override.yml`:

```yaml
services:
  backend:
    environment:
      HTTPS_PROXY: http://proxy.example.com:3128
      NO_PROXY: localhost,127.0.0.1,db
```

The mirror needs outbound HTTPS to `api.github.com`, `github.com` and the host
GitHub redirects downloads to (`release-assets.githubusercontent.com`).

### A server without internet access

1. Turn the mirror off: the switch in *Admin -> Agents*, or
   `AGENT_RELEASE_MIRROR=off` in `.env` (then `docker compose up -d backend`).
2. On a computer with internet access, download from the release page
   (https://github.com/BenediktSchackenberg/octofleet/releases/latest)
   the packages your agents use, each with its checksum file:
   - MSI: `OctofleetAgent-v<version>.msi` and `OctofleetAgent-v<version>.msi.sha256.txt`
   - ZIP: `OctofleetAgent-v<version>.zip` and `OctofleetAgent-v<version>.sha256`
3. Copy them into this folder (`agent-releases/` of the server's checkout). They
   are offered at once; *Admin -> Agents* shows the new version with the source
   *agent-releases folder*.
