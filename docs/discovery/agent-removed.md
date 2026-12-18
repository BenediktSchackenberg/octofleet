# When an agent is removed or stops reporting

[Discovery](README.md) › When an agent is removed or stops reporting

## When an agent is removed on the device, or stops reporting

Two things bring a device that has an agent back into **Discovered**. Neither deletes a node.

**Agent removed on the device.** An agent uninstalled on the machine itself tells the server once:

| Where | When it says goodbye | Never |
|---|---|---|
| Windows MSI (Apps & features, `msiexec /x`, GPO removal) | a real uninstall (`REMOVE=ALL`) | on an upgrade (`UPGRADINGPRODUCTCODE`: the old version's removal) |
| Linux `sudo /opt/octofleet-agent/uninstall.sh` | always (`--no-goodbye` skips it) | - |
| a future DEB/RPM package: `linux-agent/prerm.sh` | `remove`/`purge` (DEB), `0` (RPM `%preun`) | `upgrade` (DEB), `1`+ (RPM) |

The agent claims a secret of its own once, after its first inventory (`POST /api/v1/agent/goodbye-secret/{node}`;
Windows: DPAPI-encrypted for SYSTEM in `service-config.json`, Linux: `/opt/octofleet-agent/goodbye.secret`, root
only). The goodbye sends it (`POST /api/v1/agent/removed/{node}`, header `X-Octofleet-Goodbye`): one call, 5 s at
most, it never fails or holds the uninstall. The server marks the node *Agent removed on the device <time>*
(audited as `node.agent_removed`), spends the secret, stops counting the node as managed (dashboard) and lists
the device in Discovered again with that note and **Install agent**. The note is found by every row of the device,
not only the one that leads it, by stable keys of any member: the AD object GUID, the full DNS name (FQDN or PTR
name) against the node's full name, a MAC of the node's adapters, or an address of an adapter whose MAC does not
contradict the row's (a device on a reused address is not taken for the removed one) - never a short name. A replayed goodbye, another node's secret
or a guess is refused (403) and changes nothing. A node the console is removing (**Uninstall agent and delete
node**) keeps that flow. An agent that reports again for the node (reinstalled) makes it active again.
Not covered: an agent from before this change (no secret yet: it claims one at its next inventory), and an agent
removed by hand without its uninstall (files deleted) - the next point finds those.

**Agent lost.** A node whose last contact is older than **Settings -> Discovery -> Agents removed or lost** (3
days by default; *Off* switches it off) while discovery still sees its device alive, more recently than that
contact, by a stable key: the AD computer object's last logon (by objectGUID), a neighbor row with one of the
node's MACs, or a probe row at the node's address whose reverse DNS name is the node's name (an address alone
does not count: DHCP reuses it). Then: *Agent lost: the device is on the network, its agent stopped reporting*
on the node page, the **Agent lost (N)** filter in Discovered with **Reinstall** (the account is named and
confirmed first). When it starts, the backend logs `agent_presence: lost node=<id> host=<name> last_seen=<time>
seen_by=<method>` (and `back ...` when it ends; no user data), writes the audit entries `node.agent_lost` /
`node.agent_back`, puts a notification in the bell (on by default, no alert rule needed; *Bell notification when
an agent is lost* switches it off - with an enabled `agent_lost` rule the rule's entry is the bell's), and raises
one `agent_lost` event for alert rules; a rule that fails is logged and counted, never silent. The check runs
every 10 minutes and right after the setting is saved, so *Lost now* and the nodes agree at once. No fresh evidence: the
node is just offline - a device that is away (on vacation, switched off) is not lost, however long; only one still
seen on the network while its agent stays silent is. The setting's help says so. One SQL definition (`agent_presence.LOST`) for the list, the count and the node page; it
reads the nodes silent for longer than the setting by `nodes (last_seen)`, then one indexed lookup per source.
