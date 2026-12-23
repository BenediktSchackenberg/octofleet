# Results and error codes

You find results on the job page and on the node's **Updates** tab under **Installations from Octofleet**. Hover over an error code to see what it means. For common codes, Octofleet also says what to do.

## Results of a Windows installation

| Result | Meaning | What to do |
|---|---|---|
| Installed | Done | - |
| Waiting for restart | Windows finishes the update at the next restart | Restart the node |
| Already installed | Windows installed it in the meantime | - |
| Replaced by … | A newer update contains it | Install the newer one |
| No longer offered | WSUS or Microsoft withdrew it | Search again |
| Not started | An earlier update stopped the installation | Fix that update, then install again |
| Postponed | Windows needs a restart first | Restart, then install again |
| Not installed: the job was cancelled | You canceled the job | - |
| Failed | See the code | See below |

Only *Failed*, *Not started* and *Postponed* need attention. An installed update can show *Installed (history: Failed)*: an earlier attempt failed, but the update is installed.

## Common problems

| Problem | Cause and solution |
|---|---|
| `0x800F0823` | Windows installed a newer servicing stack first. Restart, then install the update again. |
| `0x800F081F` | Repair files are missing, often on WSUS clients. A plain `DISM /RestoreHealth` fails the same way. Allow Windows Update as repair source with the policy *Specify settings for optional component installation and component repair*, or give DISM a source: `/Source:wim:<path>\install.wim:<index> /LimitAccess`. |
| `0x80070070` | The disk is full. Free space on the system drive, then install again. |
| `0x8024401C` | WSUS did not answer. Check the server. |
| `0x8024000B`, `0x80242008` | The installation was canceled, often because SQL Server setup needs a restart first. Restart, then install again. |
| The job reports *still running* after 30 minutes | This is not an error. Octofleet never stops a running Windows installation. It finishes in the background. |
| The update is offered again after the restart | See [Troubleshooting](../TROUBLESHOOTING.md#windows-update-installation-failed-or-the-update-is-offered-again-after-the-restart). |

SQL Server updates are always installed first and on their own, because their setup refuses to run while a restart is pending.

Codes that Octofleet does not know show the message from Windows, marked *Windows:*.

## Common problems on Linux

| Problem | Cause and solution |
|---|---|
| *install pacman-contrib on the node* | Run `sudo pacman -S pacman-contrib`. The search needs it. |
| The job fails because a version is missing | The repository has a newer one. Search again. |
| The search fails | A package source is not reachable. The job shows the lines of the package manager. |
| pacman stops with a question or a conflict | Update the node by hand once. |

See also [Read the result](linux-updates.md#read-the-result).
