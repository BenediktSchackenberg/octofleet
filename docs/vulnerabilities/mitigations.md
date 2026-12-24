# Mitigations

A mitigation is a workaround that protects a node before an update is installed or while there is none. Examples are a rewrite rule in IIS or a disabled service.

If the mitigation is in place, the CVE is *mitigated*: it leaves the open findings and is listed apart, with what showed it and since when. It is open again as soon as the check fails.

## Microsoft's mitigations for Exchange

Octofleet reads Microsoft's list of [emergency mitigations](https://learn.microsoft.com/exchange/exchange-emergency-mitigation-service) once a day. New ones work without an update of Octofleet. You can turn them off, but not edit them.

- To read the list now, open **Settings → Mitigations** and press **Sync Microsoft now**.
- With `MSRC_SYNC=off`, the list is not read.
- Without internet access, [import Microsoft's page](../api/vulnerabilities.md#mitigations).

## Add your own mitigation

You need `settings:write`. Every change is in the audit log.

1. Open **Settings → Mitigations** and add a mitigation.
2. Enter one or more CVEs.
3. Choose the check:

| Check | The CVE is mitigated when |
|---|---|
| **Exchange EM mitigation applied** (`exchange_em`) | Exchange reports the mitigation, for example `M2`, as applied and not blocked. If it is a rewrite rule, the rule must also be active. |
| **IIS URL Rewrite rule** (`iis_rewrite_rule`) | An active rule on an application of the Exchange site, such as `/owa` or `/ecp`, has the given fields and conditions. Its name does not matter. |
| **Windows service** (`service`) | The service has the given start mode or state, for example `Spooler` *Disabled* |

A new or changed mitigation applies to all nodes at once.

## What the agent reports

The checks run on the server. The Windows agent only reports:

- The build of Exchange, the state of the mitigation service, and the applied and blocked mitigations, at most every 6 hours.
- The rewrite rules in effect for each application of *Default Web Site*, from `applicationHost.config` and the `web.config` files.
- The services with their start mode and state.

If a rule cannot be read or was removed, the CVE stays open.
