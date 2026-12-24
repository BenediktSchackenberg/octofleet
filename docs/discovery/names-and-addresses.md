# Names and addresses

[Discovery](README.md) › Names and addresses

Octofleet looks up computers from Active Directory in DNS, and the names of addresses seen by neighbor discovery. This way it recognizes that both are the same device.

The backend must reach the DNS servers of your domain. **Settings → Discovery → Status** shows the results as *AD names in DNS* and *Reverse DNS of neighbors*.

## What you see

| Text in the list | Meaning |
|---|---|
| *also at 192.0.2.63 (reverse DNS)* | The computer has a second address, for example wired and wireless |
| *also known as old-pc (reverse DNS)* | Reverse DNS gives another name. It is only a hint. |
| *Its DNS name points to 192.0.2.50, the address of NEW-PC* | Two computer accounts share one address, see below |
| *Cluster address 192.0.2.25, currently on SRV-01* | [A failover cluster name](#failover-cluster-names) |

## Old computer accounts

After a computer is replaced, the old account often stays in AD and its DNS record points to the new computer. Octofleet keeps both rows and gives the address to one:

1. The computer whose agent reports this name.
2. Otherwise the enabled account with the latest logon.

The other row shows *probably an old computer account* and is listed under **Probably stale**. **Review in AD** on the row says what to check:

- If the computer is gone, disable its account and delete it after your waiting period. Remove its DNS record too, unless DNS scavenging does it.
- If the name is only an alias, replace its A record with a CNAME.

Octofleet never changes AD or DNS.

## DNS aliases

Use a CNAME for a second name of a computer. With a second A record, one of the two names looks like another device:

```text
old-pc.example.com  CNAME  new-pc.example.com
```

## Failover cluster names

A failover cluster creates computer accounts for itself (CNO) and its roles (VCO). They have the kind *Cluster name*, need no agent and are never marked as stale because of their address.

The row shows the node that holds the address now. That node's page shows *Also holds the failover cluster address*. After a failover, this changes within 10 minutes of the node's next inventory.

If you set the kind of a cluster name by hand, it is treated as a normal computer.

## Lookup intervals

| Lookup | Repeated after |
|---|---|
| Name of an AD computer (A, AAAA) | 12 hours |
| Name of a neighbor address (PTR) | 7 days |
| No record found | 1 day |
| Lookup failed | 1 hour |

At most 50 queries per second are sent.
