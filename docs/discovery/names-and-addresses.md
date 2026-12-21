# Names and addresses

[Discovery](README.md) › Names and addresses

An AD computer has a name but no address, a neighbor hit an address but no name. Octofleet looks both up in the
background, with the backend's DNS resolver (it has to reach the AD DNS servers): A and AAAA of each AD computer's
`dNSHostName`, and the PTR record of each neighbor hit. The lookups run in batches, at most 50 queries a second, each
name once per run; a name is asked again after 12 hours, an address after 7 days, a missing record after a day and a
failed lookup after an hour. A neighbor that moves to another address loses its old PTR name at once. **Status**
shows both, with a missing record and a failed lookup counted apart.

With the address, the AD row and the neighbor (or probe) row of one computer become one row. Rows are one device by
stable keys only, in this order: objectGUID, full DNS name (from AD, or a PTR name when there is nothing stronger,
case-insensitive), MAC, then an address that the AD computer's own A record gives - never by a short name.

**Two computer accounts, one address.** A real case: OLD-PC (Windows 7, last logon 86 days ago) was replaced by
NEW-PC (Windows 11, last logon 5 days ago); both still have an A record for the same address, and the PTR record
names OLD-PC. Octofleet then:

- never merges the two: different objectGUIDs are different computers, and both rows show the shared address as a
  conflict;
- gives the address to the name the device reports itself - the agent's host name, or the AD object matched to that
  node - and otherwise to the enabled object with the most recent `lastLogonTimestamp` / `pwdLastSet`. Only that row
  gets the address, so the neighbor row of that address merges with it;
- marks the other one: *its DNS name points to 10.0.0.50, the address of NEW-PC - probably an old computer account
  (last logon ...)*, with NEW-PC linked (the node by its UUID when it has an agent), and counts it under **Probably
  stale**;
- treats the PTR name as the weakest name: it never names or merges a row that has a stronger name, and shows it as
  *also known as*.

**One computer on two networks.** A notebook's A record names its WLAN address; on the wired network a neighbor
report sees it at another address, whose PTR record is exactly the notebook's `dNSHostName`. When no AD object's own
A record and no agent claims that address, it is the notebook's too: one row, *also at 10.0.0.63 (reverse DNS)*,
with the neighbor merged. In the OLD-PC/NEW-PC case the stale PTR merges nothing, because NEW-PC's own A record
claims the address.

Octofleet never changes AD or DNS. **Review in AD** on such a row says what to check: disable the old computer
object (and delete it after your waiting period), or, if the second name is meant as an alias, replace its extra A
record with a CNAME.

**Failover cluster names are not a conflict.** A cluster name (CNO) or a role's name (VCO) has a floating address:
the node that holds the cluster IP resource reports that address as its own too, and a failover moves it to another
node. A row of kind *Cluster name* therefore keeps the address of its own A record (with several addresses, as for
a multi-subnet cluster, the first, and each address is listed). It shows *Cluster address 10.0.0.25, currently on
SRV-01*, with the node linked by its UUID. This is never a conflict and never a *probably stale* reason. The node
keeps its own row and address; its page says *Also holds the failover cluster address 10.0.0.25 (CLU-01)*. After a
failover, the next ownership pass (at most 10 minutes after the node's next inventory) names the other node. Another
computer account whose A record points to a cluster address gets the cluster name as owner. A kind set by hand
decides: a cluster name set to another kind is treated as a computer again.

Each row lists what every method saw of the device - *Neighbor: 10.0.0.50, 02:a7:00:00:00:50 - seen by SRV-01
(Ethernet)*, with the node that reported it linked by its UUID - and the sources as badges (*AD*, *Neighbor*,
*Probe*).

## DNS aliases and old computer accounts

A CNAME (`old-pc.example.com CNAME new-pc.example.com`) keeps the address's PTR record on the real name, and the
alias has no address of its own: discovery sees one computer. Two A records for one address do not: whichever record
the PTR names, one of the two computer accounts looks like a second device on that address. Use CNAMEs for aliases,
and remove A records (and computer objects) of computers that are gone; DNS scavenging removes stale dynamic records
for you.

The old pages **Fleet → Without agent** (`/without-agent`) and **Discovered systems** (`/discovered-systems`)
redirect to this list (the latter with the PXE filter); their API routes (`/api/v1/without-agent`,
`/api/v1/discovered-systems`, including the boot scripts' `POST /api/v1/discovered-systems/register`) are
unchanged. The list's own route is `GET /api/v1/discovered` (`discovery:read`; `source`, `kind`, `os_name`, `ou`,
`search`, `view` (`needs_action`, `install`, `unknown`, `requested`, `unmanaged`, `not_seen`, `stale`,
`disabled`, `cluster`, `ignored`, `all`), `sort`
(`kind` - the default with a view - or `last_seen`), `row` (one row by its UUID), `limit` 1-200, `offset`; without
`view`, the list as before: newest first, ignored and stale rows only with `include_ignored` / `include_stale`),
`GET /api/v1/discovered/summary` (the summary line's counts, and the stale reasons counted),
`PATCH /api/v1/discovered/{host|pxe}/{id}/ignore` (`discovery:manage`, body `{"ignored": true}`),
`PATCH /api/v1/discovered/host/{id}/unmanaged` (`{"unmanaged": true}`) and `/kind` (`{"kind": "printer"}`,
`null` gives it back to the rules), `POST /api/v1/discovered/bulk` (`{"keys": ["host:<uuid>", ...], "action":
"kind"|"unmanaged"|"managed"|"ignore"|"restore", "kind": ...}`, `discovery:manage`) and
`POST`/`DELETE /api/v1/discovered/host/{id}/install-request` (`discovery:push`; the answer holds the token and the
one-liners once).

**Export CSV** (Fleet → Discovered) downloads every row that matches the list's filters, not only the page:
`GET /api/v1/discovered/export` with the same query parameters, or `keys=host:<uuid>,...` for chosen rows
(`discovery:read`). One line per device with
key, origin, sources, kind and confidence, host name, FQDN, IP, MAC, MAC vendor, OS (reported and detected), OS
end of life, OU, first/last seen, last logon, stale, ignored (and by which rule), PXE manufacturer/model, the
push state and, last, `addresses` (every address of the row, space-separated, IPv6 compressed) - no evidence
details. The file is UTF-8 with a BOM and CRLF line ends (Excel opens it right); a cell
that a spreadsheet would run as a formula starts with an apostrophe. The rows are streamed from a database cursor
in batches of 2,000, so memory stays flat: 55,000 rows (11 MB) took 17 s on the load-test stack. Each export is
in the audit log with its filters (an export of data that can be personal), never with its rows. For other tools
use the same route with an API key of the `read` scope; the Discovered list's JSON route pages up to 200 rows.

The two tables stay separate and the API joins them: `discovery_hosts` (AD, neighbor, probe, manual) and the
provisioning registry `discovered_systems` (PXE). The registry is the provisioning workflow's own state and is
written by boot scripts in the field; merging its rows into another table would change that storage under
running installations for no gain in the list. Which nodes exist is read once per request (hash anti-joins),
so the list stays fast with 10,000 nodes and tens of thousands of discovered rows.
