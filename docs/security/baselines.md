# Baselines and posture

A configuration baseline is a list of settings that nodes should have. Octofleet compares it with the inventory and lists the deviations. The posture shows how one node changed over time.

## Create a baseline

You need `settings:write`.

1. Open **Secure → Compliance** and press **Create baseline**.
2. Import a CIS template, or add rules by hand. You can change imported rules.
3. Assign the baseline to nodes or groups with the [API](../api/security.md#configuration-baselines).
4. Open the baseline and press **Evaluate now**. Evaluations do not run by themselves.

Templates: *CIS Windows Server 2022/2025 L1* and *CIS Windows 11 Enterprise L1*.

| Rule | Checks |
|---|---|
| **Software** | Installed, not installed, a version or at least a version |
| **Service** | The state of a service, for example running |
| **Registry**, **Firewall**, **Custom** | Not checked: the inventory has no data for them. They count as *Skipped*. |

A node is *Compliant* when no rule failed. Check the number of skipped rules, too: the CIS templates contain registry rules.

## Handle deviations

**Compliance → Drift events** lists the failed rules.

| Button | Effect | Permission |
|---|---|---|
| **Acknowledge** | Marks it as known | `alerts:write` |
| **Waive** | Accepts it, with a reason | `alerts:write` |
| **Remediate** | Creates a job that fixes it | `jobs:create` |
| **Remediate all drifts** (on the baseline) | The same for all open and acknowledged ones | `jobs:create` |

**Remediate** needs a remediation action in the rule:

| Type | Job |
|---|---|
| `install_package` | Installs the package with winget |
| `start_service` | Starts the service and sets it to start automatically |
| `run_command` | Runs your command |

These jobs start without an approval and do not wait for a maintenance window.

## Posture of a node

**Secure → Config Posture** shows the snapshots of a node. The Windows agent creates one a day: operating system, installed packages, services, security settings and open ports.

The page compares the newest snapshot with the first one and lists what was added, removed or changed. The [API](../api/security.md#posture) also gives the changes between the snapshots.
