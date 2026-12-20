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

**Agent lost.** A node whose last contact is older than its limit (below) while discovery still sees its device
answer, at least 30 minutes after that contact, by a stable key: the AD computer object's last logon (by
objectGUID), a neighbor entry with one of the node's MACs in state **Reachable**, or a probe row at the node's
address whose reverse DNS name is the node's name (an address alone does not count: DHCP reuses it). Only Reachable
counts because it is the one state that says the device answered recently: Stale, Delay and Probe mean "no longer
known to be reachable" ([Get-NetNeighbor](https://learn.microsoft.com/en-us/powershell/module/nettcpip/get-netneighbor),
[NL_NEIGHBOR_STATE](https://learn.microsoft.com/en-us/windows/win32/api/nldef/ne-nldef-nl_neighbor_state),
[ip-neighbour(8)](https://man7.org/linux/man-pages/man8/ip-neighbour.8.html)), and an ARP entry stays Stale long
after a notebook left - without this rule a notebook on vacation looked "seen". The 30 minutes keep a device that
shuts down right after its agent's last report from counting as seen while silent.

The limit, in **Settings -> Discovery -> Client push -> Agents removed or lost**:

| Nodes | Default | Why |
|---|---|---|
| Servers: Windows Server, domain controllers, Linux, unknown | 3 days | A server is not silent on purpose |
| Workstations: what Windows reports as a workstation (Windows 10/11; before the first report: a Windows without "Server" in its name) | 30 days | Two weeks of leave and the weekends around them |
| A group with an exception, its subgroups included | its own (days or Off) | Field staff, lab VMs, Linux desktops |

Each limit can be *Off*. The nearest group with an exception wins; two at the same distance: the longer limit, Off
first. Deleting a group deletes its exception. The page shows how many nodes each limit applies to; the node page's
lost line names the limit that applied (`(limit 30 days: workstations)`); `GET /api/v1/nodes/{node}/presence`
returns it for any node (`lostAfter`). Changes are audited (`discovery.agent_presence`,
`discovery.agent_presence_group`; a save that changes nothing is no entry). An upgrade from one limit for all keeps
*Off* as Off and gives workstations 30 days.

Then: *Agent lost: the device is on the network, its agent stopped reporting* on the node page, the **Agent lost
(N)** filter in Discovered with **Reinstall** (the account is named and confirmed first). When it starts, the backend
logs `agent_presence: lost node=<id> host=<name> last_seen=<time> seen_by=<method> limit=<days> rule=<server|workstation|group>`
(and `back ...` when it ends; no user data), writes the audit entries `node.agent_lost` (with the limit and rule) /
`node.agent_back`, puts a notification in the bell (on by default, no alert rule needed; *Bell notification when
an agent is lost* switches it off - with an enabled `agent_lost` rule the rule's entry is the bell's), and raises
one `agent_lost` event for alert rules; a rule that fails is logged and counted, never silent. The check runs
every 10 minutes and right after a limit is saved, so *Lost now* and the nodes agree at once. No fresh evidence: the
node is just offline - a device that is away (on vacation, switched off) is not lost, however long; only one still
seen answering on the network while its agent stays silent is. One SQL definition (`agent_presence.LOST`) for the
list, the count and the node page; it reads the nodes silent for longer than the shortest limit by `nodes (last_seen)`,
then the node's limit (its groups walked up, at most 20 levels) and one indexed lookup per source. Measured with
10,000 nodes, 2,000 of them silent and 60 nested groups: the check 1.5 s (1,300 newly lost in one go, each audited),
the settings page 0.7 s, a node page 11 ms.
