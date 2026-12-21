# Discovery

Discovery finds devices that have no agent yet and lists them in **Fleet → Discovered**; client push installs the Linux
agent on them. Every method starts switched off and is set up under **Settings → Discovery**.

| Method | Finds | Needs | Switch it on |
|---|---|---|---|
| [Passive neighbor discovery](neighbor.md) | devices in the agents' neighbor (ARP) tables | nothing | select groups |
| [Active subnet probe](subnet-probe.md) | addresses that answer on SSH or WinRM HTTPS | nothing | switch on, queue a subnet |
| [Fingerprinting](fingerprinting.md) | printers, BMCs, hypervisors, storage, web pages | the probe | switch on |
| [Active Directory](active-directory.md) | computer objects in AD | a domain-joined Windows node with the agent ([recommended](ad-agent.md)), or the discovery key, a read account and [LDAPS](ldaps.md) | add a source |
| [Client push](client-push.md) | - (installs the Linux agent on what was found) | the discovery key, an SSH account on the targets | switch on, add an account |

Each method's page starts with a quick start; troubleshooting and how to undo it are at its end.

## Settings → Discovery

One card per method with its switch, last run, result and at most one amber (warning) or red (failed) line;
a line with a count links to what it counts. **Discovery schedule** below the cards says when each method
runs next; **Status** opens the table of every method. Each method has a page of its own:

| Page | Path |
|---|---|
| Active Directory | `/settings/discovery/ad` |
| Passive neighbor discovery | `/settings/discovery/neighbors` |
| Active subnet probe (and fingerprinting) | `/settings/discovery/probe` |
| Client push | `/settings/discovery/push` |
| Trusted host keys | `/settings/discovery/host-keys` |
| Reference data | `/settings/discovery/reference` |
| Classification rules, ignore rules, end-of-life dates | `/settings/discovery/rules`, `/ignore`, `/eol` |

## Reference

- [Fleet → Discovered: the list](discovered-list.md): **Fleet → Discovered**: one row per device, views, filters, actions
- [Names and addresses](names-and-addresses.md): how AD names and network addresses become one device
- [Classification](classification.md): kinds, the rules and how sure a kind is
- [Status and failure messages](messages.md): every status and failure message
- [Reference data](reference-data.md): MAC vendors and OS end-of-life dates
- [Enrollment tokens](enrollment-tokens.md): tokens for installing agents (Windows MSI, Linux one-liner)
- [When an agent is removed or stops reporting](agent-removed.md): what a row shows when an agent is removed or lost
- [Client push: the installation account on the targets](client-push-account.md): client push: the key line, from=, sudoers, removing access
- [Client push: SSH host keys](client-push-host-keys.md): client push: SSH host keys, known_hosts, host CAs
- [Client push: failure messages](client-push-troubleshooting.md): client push: failure messages
- [Client push: timeline, diagnostics and logs](client-push-logs.md): client push: timeline, diagnostics, logs, audit
- [Client push: pitfalls](client-push-pitfalls.md): client push: pitfalls
- [Client push: hands-on lab](client-push-lab.md): client push: a test lab with a complete revert
- [Data protection (GDPR)](data-protection.md): what is stored, for how long, and GDPR
- [Operating discovery](operations.md): the discovery key (backup, rotation), permissions, sizing, traffic, monitoring, retention
