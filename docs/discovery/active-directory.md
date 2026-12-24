# Active Directory

[Discovery](README.md) › Active Directory

Octofleet reads the computer accounts of your domain and lists those without an agent in **Fleet → Discovered**, with the source *AD*. It only reads and never changes anything in AD.

## Choose a way

| | Through an agent (recommended) | From the server (LDAPS) |
|---|---|---|
| Who reads AD | One or two Windows nodes in the domain | The Octofleet server |
| Account | Computer account of the node | A read account that you create |
| Password stored | No | Yes, encrypted |
| Certificate on the domain controllers | Not needed | [Needed](ldaps.md) |
| Disabled accounts and cluster names are marked | No | Yes |
| Guide | [Active Directory through an agent](ad-agent.md) | This page |

## Set up LDAPS mode

1. Set [the discovery key](operations.md#the-discovery-key) (`OCTOFLEET_DISCOVERY_KEY`) once per server.
2. [Create a read account](#create-the-read-account) in AD.
3. Give the domain controllers a [certificate for LDAPS](ldaps.md) that Octofleet trusts.
4. [Add a source](#add-a-source).

## Create the read account

1. Create a normal domain user, for example `svc-octofleet`. It needs no admin rights and no extra group.
2. Set a random password of 30 or more characters.
3. Block interactive logon by Group Policy: *Deny log on locally* and *Deny log on through Remote Desktop Services*.
4. Under **Settings → Discovery → Active Directory → Read accounts**, press **Add read account**. Enter the UPN, for example `svc-octofleet@example.com`.
5. Press **Test**. **Test against (host)** can stay empty; the domain controllers are then found in DNS.

`EXAMPLE\svc-octofleet` and `svc-octofleet` alone are refused, because NTLM is not supported. A gMSA does not work, because the server is not a domain member.

If the password expires or changes, enter the new one with **Edit**. An empty password field keeps the stored one.

> [!WARNING]
> If you delete the account in Octofleet, its sources stop scanning.

## Add a source

1. Under **Settings → Discovery → Active Directory → Sources**, press **Add source**.
2. Fill in the fields:

   | Field | Example | Meaning |
   |---|---|---|
   | **AD domain** | `example.com` | The domain controllers are found in DNS (`_ldap._tcp.dc._msdcs.example.com`). |
   | **Pin one domain controller** | `dc01.example.com` | Optional. Use only this one, by the name in its certificate. |
   | **AD read account** | `svc-octofleet@example.com` | The account from above |
   | **Base DNs** | `OU=Workstations,DC=example,DC=com` | One per line, at most 20. `DC=example,DC=com` reads the whole domain. |
   | **Additional LDAP filter** | `(operatingSystem=Windows*)` | Optional. Always combined with `objectCategory=computer`. |
   | **Search scope** | Subtree | *One level* leaves out child OUs. |
   | **Scan interval (minutes)** | 60 | 15 to 10080 |
   | **Stale after (days)** | 90 | 1 to 3650. Computers without a logon for this long count as *probably stale*. |

3. Press **Preview**. It shows the number of computers and the first names. Nothing is stored.
4. Save and turn on **Scan on schedule**, or press **Scan now**.

### Filter examples

| Filter | Finds |
|---|---|
| `(operatingSystem=*Server*)` | Only servers |
| `(!(cn=LAB-*))` | All except names that start with `LAB-` |
| `(!(userAccountControl:1.2.840.113556.1.4.803:=2))` | All except disabled accounts |

Without the last filter, disabled accounts are listed as *disabled in AD*. They need no action and cannot be installed. With the filter, the next full scan removes them.

## What a scan does

| Scan | When | Reads |
|---|---|---|
| Full | First scan, once a day, after a change of the domain, domain controller, base DN, scope or filter, or when another domain controller answers | Everything. Computers deleted in AD disappear from the list. |
| Changes only | All others | Computers changed since the last scan |

If a domain controller does not answer or its certificate is not trusted, the next one is used. The source shows both, for example *answered by dc02.example.com; skipped: dc01.example.com - closed the TLS handshake*. After a wrong password, a missing base DN or a bad filter, the scan stops at once.

After each scan, up to 10 other domain controllers of the domain are checked with one TLS connection. **Status** lists the ones that fail. After 3 failures in a row an [alert](operations.md#alerts) is raised.

## What is read

Of each computer account: `objectGUID`, `dNSHostName`, `cn`, `operatingSystem`, `operatingSystemVersion`, `distinguishedName`, `lastLogonTimestamp`, `pwdLastSet`, `uSNChanged`, `userAccountControl`, `servicePrincipalName` and `description`.

Of `servicePrincipalName` only the service classes are stored, for example `HOST` or `MSClusterVirtualServer`. A `description` is stored only if it is the text of a failover cluster.

## Troubleshooting

A failed **Preview**, **Test** or scan shows the reason. For scans, it is under *Last scan*.

### Connection and DNS

| Message | Cause and fix |
|---|---|
| `no domain controllers found in DNS for <domain> (_ldap._tcp.dc._msdcs.<domain>)` | The domain name is wrong, or the server does not use the DNS servers of the domain. Change its DNS, or pin a domain controller. |
| `DNS lookup of _ldap._tcp.dc._msdcs.<domain> timed out / failed` | The DNS server did not answer. Check the DNS settings of the server. |
| `<host> cannot be resolved (DNS)` | Use the full DNS name and check the DNS settings of the server. |
| `no domain controller answered (dc01: ...; dc02: ...)` | All failed. The reason for each is in the message. |
| `LDAPS port 636 not reachable on <host>` | A firewall blocks the port, or LDAPS is not on. |

### Certificates

| Message | Cause and fix |
|---|---|
| `<host>:636 closed the TLS handshake - the server has no certificate for LDAPS` | [Set up a certificate](ldaps.md) with your CA (case b) or without one (case c). |
| `certificate not trusted (issuer: ...) - add the CA that issued it under Trusted certificates` | Add the certificate of the CA named in the message. |
| `certificate not trusted (self-signed: ...) - paste this DC's certificate under Trusted certificates` | The certificate is new or was renewed. Paste the current one. |
| `Not a CA and not self-signed: ... (issued by ...) - add the CA that issued it instead` | You pasted the certificate of a domain controller. Add the CA instead. |
| `The self-signed certificate ... names no host` | Create it again with `-DnsName`. |
| `Expired on <date>: ...`, `certificate expired on ...` | [Renew the certificate](ldaps.md#renew-the-certificate). |
| `host name does not match the certificate (...)` | Use the name in the certificate, not an IP address or alias. |
| `TLS handshake with <host>:636 timed out` / `failed (...)` | A firewall inspects TLS, or the domain controller only offers an old TLS version. |

### Account and search

| Message | Cause and fix |
|---|---|
| `bind failed: invalid credentials` | Wrong UPN or password. **Edit** the account. |
| `bind failed: the account is locked out / disabled / password has expired` | Fix the account in AD. |
| `bind failed: the domain controller requires a stronger authentication (signing or channel binding)` | Set the policy *Domain controller: LDAP server channel binding token requirements* to *When supported*. |
| `Use user@domain ...; NTLM (EXAMPLE\user) is not supported` | Enter the UPN of the account. |
| `AD credential is missing` | The read account was deleted. Choose another one in the source. |
| `Discovery credential cannot be decrypted with the configured key` | `OCTOFLEET_DISCOVERY_KEY` was changed. Enter the password again with **Edit**. |
| `the account may not read this base DN` | Give the account *Read* on this OU. |
| `base DN not found: <DN>` | Typing error, or the DN is in another domain. |
| `invalid LDAP filter` | Check the brackets and operators. |
| `LDAP search failed (...)` | The domain controller refused the search. The reason is in the brackets. |

For interrupted scans, see [Status messages](messages.md#active-directory).

## Turn it off

1. Turn off **Scan on schedule**, or delete the source. When you delete it, computers that only this source found are removed from the list. The dialog shows how many are removed and how many stay.
2. Delete the read account in Octofleet, then in AD.
3. Remove the certificates under **Trusted certificates**. If you created a self-signed one, [remove it from the domain controller](ldaps.md#remove-the-certificate-again).

Keep `OCTOFLEET_DISCOVERY_KEY` as long as other accounts are stored.
