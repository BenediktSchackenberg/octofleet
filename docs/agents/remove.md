# Remove an agent

## Remove it from Octofleet

1. Open the page of the node and select **Remove node…**. You need `nodes:delete`.
2. Choose what to remove:

   | Choice | Effect |
   |---|---|
   | **Uninstall agent** | The agent removes itself. The node stays with its history and is marked as uninstalled. |
   | **Uninstall agent and delete node** | The node and all its data are deleted when the agent has confirmed the removal. |

3. Read the warnings and confirm.

If the computer never answers, you can delete the node after 24 hours. Change this time with `NODE_REMOVAL_FORCE_DELETE_HOURS`. A node that reports again becomes active again.

> [!IMPORTANT]
> A Group Policy, Intune or another tool may install the agent again. The dialog names such deployments. Take the computer out of them first.

## Remove it on the computer

Use this if Octofleet cannot reach the computer. Then delete the node in Octofleet.

**Windows,** in an elevated PowerShell, from the folder of the Octofleet source code:

```powershell
.\scripts\Uninstall-OctofleetAgent.ps1
```

**Windows, installed by the MSI:** you can also use **Programs and Features** or your deployment tool. The [installer guide](../../installer/README.md) says what stays on the computer.

**Linux:**

```bash
sudo /opt/octofleet-agent/uninstall.sh
```

The scripts remove the service, the program, the configuration and the logs. On Linux, a logrotate configuration you have taken over stays.

## Uninstall failed

The node page shows *Uninstall failed* with the reason, and the node is kept. For agents installed by the MSI, nothing is removed if Windows Installer fails.

The logs are on the computer in `C:\Windows\SystemTemp` (Windows 11 24H2, Server 2025) or `C:\Windows\Temp`:

| Log | Content |
|---|---|
| `octofleet-uninstall.log` | Steps of the removal |
| `octofleet-msi-uninstall.log` | Log of Windows Installer |

If another installation is running, the agent waits up to 5 minutes and tries again.
