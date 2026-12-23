# Agent releases

This folder holds Windows agent packages that your server offers to agents and installers. In most cases you leave it empty: the server [mirrors the newest release](#mirror-of-the-github-releases) from GitHub.

| You want to | Go to |
|---|---|
| Run a server without internet access | [A server without internet access](#a-server-without-internet-access) |
| Turn the mirror on or off | [On, off and how often](#on-off-and-how-often) |
| Offer your own build | [Build from the checkout](#build-from-the-checkout) |

**Admin → Agent Monitor** shows what the server offers, where it comes from, and which agents are older.

## Files

| Package | Files | Used by |
|---|---|---|
| ZIP | `OctofleetAgent-v<version>.zip`, `OctofleetAgent-v<version>.sha256` | Installer script and agents installed with it |
| MSI | `OctofleetAgent-v<version>.msi`, `OctofleetAgent-v<version>.msi.sha256.txt` | Agents installed with the MSI |

- The newest version of this folder and the mirror is offered, separately for ZIP and MSI. If both have the same version, the file in this folder wins.
- The server never changes or deletes files here. You can delete old versions; a ZIP has about 100 MB.
- Agents ask this server first. They use GitHub only if nothing is published here, see `UpdateFromServer` and `UpdateFallbackToGitHub` in the [agent configuration](../docs/agents/windows.md#configure).
- An agent installs an MSI only if it has a valid signature of the same publisher as the installed agent.
- Agents deployed by another tool are updated there, see [Agent updates](../docs/agents/updates.md#agents-deployed-by-another-tool).

## Mirror of the GitHub releases

The backend downloads the newest release of `BenediktSchackenberg/octofleet`, without drafts and prereleases. The files are in the volume `agent_release_mirror`, in the container at `/app/agent-releases-mirror`. The newest two versions of each package are kept.

It checks 90 seconds after the start of the backend, then at the interval you set, and when you select **Check now**.

A file is offered only if:

1. its SHA-256 matches the checksum file of the release,
2. it is newer than what the server offers,
3. for an MSI: the signature is valid, and the signer is the one in `AGENT_RELEASE_PUBLISHER`, by default `CN=Open Source Developer Jan-Benedikt Schackenberg`, and the same as for the MSI offered now.

Otherwise the file is deleted and the page shows the error. If the revocation list of the certificate cannot be read, the page says so and the file is still offered. ZIP files have no signature; they are trusted through HTTPS and the checksum.

### On, off and how often

Open **Admin → Agent Monitor → Agent releases on this server → Release mirror**. Set the switch and the interval: every hour (default), every 6 hours, daily or weekly. This needs `settings:write`, applies at once and is in the audit log as `settings.agent_release_mirror`.

To forbid the mirror for everyone, set `AGENT_RELEASE_MIRROR=off` in `.env`:

| `AGENT_RELEASE_MIRROR` | Setting on the page | Mirror |
|---|---|---|
| Not set, or `on` | On (default) | Checks at the interval |
| Not set, or `on` | Off | Off |
| `off` | Any | Off. The switch says *Turned off by the server configuration (AGENT_RELEASE_MIRROR=off)*. |

When the mirror is off, the server sends no request to GitHub. It still offers this folder and what it downloaded before: *Off - serving the packages already downloaded (...)*.

The setting is stored in `system_settings`, key `agent_release_mirror`: `{"enabled": true, "interval_hours": 1}`. Requests are in the [API reference](../docs/api/agents.md#agent-releases-on-this-server).

### When GitHub cannot be reached

The page shows *GitHub not reachable since ...* with the time of the next try. The server tries again after 15 minutes, 30 minutes, 1 hour, 2 hours and so on, at most at the interval. Rate limits of GitHub (403, 429) are waited out. Agents still get what the server has.

| Line in the backend log | Level |
|---|---|
| `GitHub not reachable: <reason>; retrying, next at <time>` | WARNING, once. Further failures are DEBUG. |
| `GitHub reachable again (<n> failed checks since <time>)` | INFO |

The backend needs HTTPS to `api.github.com`, `github.com` and `release-assets.githubusercontent.com`.

### Through a proxy

Set the proxy for the backend, for example in `docker-compose.override.yml`:

```yaml
services:
  backend:
    environment:
      HTTPS_PROXY: http://proxy.example.com:3128
      NO_PROXY: localhost,127.0.0.1,db
```

### A server without internet access

1. Turn the mirror off on the page, or set `AGENT_RELEASE_MIRROR=off` in `.env` and run `docker compose up -d backend`.
2. On a computer with internet access, download the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest): the packages your agents use, each with its checksum file. The names are in the [table above](#files).
3. Copy the files into the folder `agent-releases/` of the server's checkout.

They are offered at once. **Admin → Agent Monitor** shows the new version with the source *agent-releases folder*.

## Build from the checkout

On the Octofleet server (Linux with Docker), build a ZIP from the current source:

```bash
sudo bash scripts/publish-local-agent-release.sh
```

The version is `<version>.<n>`: the newest release and the number of commits since then. Agents update to it and later take the next release. The script refuses a version that is not newer than the builds in this folder.

To build without root, as a user of the group `docker`, build in another folder and copy the files:

```bash
version=$(bash scripts/publish-local-agent-release.sh --version-only)
AGENT_RELEASES_DIR=~/agent-staging bash scripts/publish-local-agent-release.sh "$version"
sudo install -m 644 ~/agent-staging/OctofleetAgent-v"$version".* agent-releases/
```

An MSI is built on Windows with `scripts/Build-Release.ps1 -Msi`, see [Build a release locally](../docs/MANUAL-RELEASE.md). For updates it must be signed.
