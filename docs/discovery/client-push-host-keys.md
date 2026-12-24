# SSH host keys for client push

[Discovery](README.md) › [Client push](client-push.md) › SSH host keys

[Client push](client-push.md) connects only to targets whose SSH host key it trusts. Approve keys one by one, or import them for many targets.

## How a key is trusted

Installations and tests check these in order:

| | Way | Recommended |
|---|---|---|
| 1 | The key was approved before for this target | |
| 2 | An imported [`known_hosts` line or host CA](#import-known_hosts-and-host-cas) | Yes |
| 3 | [SSHFP records](#sshfp-records-in-dns) in DNS, validated with DNSSEC | Yes, if the zone is signed |
| 4 | [Trust on first use](#trust-on-first-use), if the account allows it | Only on a network path you trust |
| 5 | [Approval by hand](#approve-a-key-by-hand) | For a few targets |

A key that contradicts an approved key, an imported line, a host CA or a validated SSHFP record stops the installation. So does a revoked key. See [A key was refused](#a-key-was-refused).

## Approve a key by hand

1. Select **Approve host key** in the row in **Discovered** or in **Agent installations**, or **Approve SSH host key** in a Test result.
2. On the console of the target, or in a session you already trust, run:

   ```sh
   for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done
   ```

3. Copy the value `SHA256:...` from this output into the dialog, including `SHA256:`. **Approve** is enabled only if it matches the fingerprint the server received.

> [!WARNING]
> Never copy the fingerprint from the Octofleet page. If nothing matches, do not approve: another computer may be answering.

### Installations that wait

An installation waits up to 7 days after it was queued or retried, then it ends as *Expired: host key never approved*. Until then you find it here:

- the row in **Discovered** and **Agent installations**: *Host key needs approval*
- the bell and **Tasks**, for users with `discovery:push`
- alert rules (**Alerts → Rules**), if you create one for these events:

| Event | When |
|---|---|
| `client_push_host_key_waiting` | The installation starts to wait, then once a day |
| `client_push_host_key_expired` | It expired |

The events contain the target, the fingerprint and the job ID.

## Import known_hosts and host CAs

Import keys from a source you already trust, for example an export from Ansible or Puppet. Or collect them on a computer you trust:

```sh
ssh-keyscan -t ed25519 srv-01.example.com 2>/dev/null > known_hosts.import
ssh-keygen -lf known_hosts.import
```

Compare the fingerprints with the targets. `ssh-keyscan` itself does not check them.

1. Open **Settings → Discovery → Trusted host keys** and select **Import known_hosts**.
2. Paste the lines or read a file. Select **Import**.
3. If installations are waiting, select **Approve waiting jobs from known hosts** above **Agent installations**.

| Line | Effect |
|---|---|
| `srv-01.example.com,192.0.2.21 ssh-ed25519 AAAA...` | Trusts this key for the host |
| `@cert-authority *.example.com ssh-ed25519 AAAA...` | Trusts every valid host certificate signed by this CA |
| `@revoked * ssh-ed25519 AAAA...` | Refuses this key everywhere |

- Patterns (`*.example.com`, `!db-*`), hashed names (`|1|...`) and `[host]:22` work as in OpenSSH. Lines for other ports never match.
- Key types: Ed25519, ECDSA and RSA. At most 50,000 lines per import.
- A host certificate must be valid now and name the FQDN, the short name or the address as principal.
- Comments are not stored, because they often contain names of people.

## SSHFP records in DNS

Octofleet asks for SSHFP records if the target has a full DNS name. It uses them only if the DNS resolver confirms that it validated them with DNSSEC (the AD flag). Otherwise they are ignored.

1. Create the records on the target with `ssh-keygen -r srv-01.example.com` and add them to the signed zone.
2. Set `OCTOFLEET_DNSSEC_RESOLVER` on the backend to one or more validating resolvers, separated by commas. The path to them must be trusted. Without this variable the resolvers of the system are used, and the DNS of Docker may drop the flag.

`docker-compose.yml` does not pass this variable on. Add it to the `environment:` of the `backend` service.

## Trust on first use

An account can accept the first key that each target in its scope presents. This is off by default. Turning it on needs `discovery:push` and a confirmation.

> [!WARNING]
> Whoever impersonates a host at the first connection gets a root push. Use this only on a network path you trust, and with a scope.

A different key later still stops the installation.

## Manage trusted host keys

**Settings → Discovery → Trusted host keys** lists every decision. Search by name, address, fingerprint or user. Filter by source and key type. The **Client push** page shows the number of trusted and revoked keys, and the installations a refused key stopped in the last 7 days.

| Source | Meaning |
|---|---|
| Approved by hand | An admin approved it in the dialog |
| Approved automatically (first use) | Accepted by trust on first use |
| SSHFP (DNSSEC) | Matched a validated SSHFP record |
| Imported | From an imported `known_hosts` line |
| Host CA | An imported CA, or a key that this CA certified |
| Revoked | Refused everywhere |

One entry contains one key with all names and addresses of the host. Computers that only share a key, such as cloned VMs, have separate entries. **Last push** and **Last test** say when a sign-in last relied on the key.

A name is also trusted if the key was approved for the address it resolves to. The entry then says *trusted via the pin of 192.0.2.21*. This does not work the other way: a key approved for a name does not cover its address.

### Forget or revoke a key

Both work on one entry or on up to 500 chosen entries.

| | Forget | Revoke |
|---|---|---|
| Use it when | The host was reinstalled or got a new key on purpose | The key must never be trusted again: compromised, leaked or from a retired image |
| Effect | Removes all decisions of the entry. The next installation asks again, unless an imported line or a CA decides. | Refuses the key for every host and removes it from all other entries. For a CA, also removes the CA. |
| Undo | Approve or import the key again | **Forget** the revoked entry |

A revoked entry keeps a record of the hosts and of who had trusted the key.

## A key was refused

The installation shows *Stopped: host key refused* and the reason. It is not repeated.

1. Find out why the key changed. If the host was not reinstalled, another computer may be answering on its address.
2. Select **Check host keys** in the row. It opens **Trusted host keys** with a search for the target.
3. **Forget** the entry that refused the key, or import the right key.
4. Select **Retry now** in the row. It appears when nothing refuses the key any more.

All reasons are in [Host key messages](client-push-messages.md#host-key-messages).

## Permissions

Reading the list needs `discovery:read`. All changes need `discovery:push` and are [audited](client-push-logs.md#audit-log). The API is in [Host keys](../api/discovery.md#host-keys).
