# Agent updates

Agents update themselves from your Octofleet server. They look for a new version 2 minutes after their start and then every 6 hours.

## Find outdated agents

| Place | Shows |
|---|---|
| **Admin → Agent Monitor** | *n of m agents outdated*, a mark per agent, the filter *Outdated* |
| **Fleet → Nodes** | *Agent outdated* |
| Page of a node | *update available*. Point at it to see why the agent has not updated yet. |

To make an agent look for updates now, restart it with **Deploy → Jobs → New job → Restart the agent**.

## Provide new versions

The server downloads new releases from GitHub, checks them and offers them to the agents. Turn this on or off in **Admin → Agent Monitor**.

| Situation | What to do |
|---|---|
| Server behind a proxy | Set `HTTPS_PROXY` and `NO_PROXY` for the backend container. |
| Server without internet access | Turn the mirror off. Copy the MSI with its `.msi.sha256.txt` and the ZIP with its `.sha256` to `agent-releases/`. See [Server without internet access](../../agent-releases/README.md#a-server-without-internet-access). |
| Never download, whatever the setting says | Set `AGENT_RELEASE_MIRROR=off` in `.env`. |

The newest version wins, no matter where it comes from. If the versions are equal, the file in `agent-releases/` wins.

## Agents installed by the MSI

The node page shows how an agent was installed (*Installed by*) and whether it updates itself (*Self-update*).

- The agent downloads the newest MSI, checks its checksum and signature, and starts the installation.
- The MSI must be signed by the same publisher as the installed agent. Otherwise it is deleted.
- If the installation fails, the old version stays. The agent tries again after 24 hours. If another installation was running, it tries at the next check.
- If the server has no newer MSI, the agent cannot update, even if a newer ZIP exists.

### Agents deployed by another tool

| Deployed by | Who updates the agent |
|---|---|
| Group Policy software installation, startup script, or a scheduled task that is applied again and again | The policy. Deploy the new MSI there. |
| Intune | Intune. Deploy the new MSI there. |
| Group Policy task that is applied once | The agent |
| ConfigMgr | The agent. ConfigMgr then reports the old version as missing. Replace the application with the new MSI, or detect the agent by its UpgradeCode or file version. See the [installer guide](../../installer/README.md). |

## Agent versions

An agent only updates to a higher version.

| Build | Version | Example order |
|---|---|---|
| Windows release | `<version>` with three numbers | 1 |
| Local Windows build | `<version>.<n>` | 2, above its release and below the next one |
| Linux release | `<version>-linux` | 1 |
| Local Linux build | `<version>-linux.local.<n>` | 2, above its release and below the next one |

Agents with a local build take the next release by themselves. Local Windows builds are ZIP files only, because Windows Installer compares only three numbers.

How versions are set is described in [How it works](how-it-works.md#versions).
