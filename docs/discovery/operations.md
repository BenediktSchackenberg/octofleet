# Operating discovery

[Discovery](README.md) › Operating discovery

## The discovery key

The key `OCTOFLEET_DISCOVERY_KEY` encrypts the passwords of read accounts, SSH private keys and the SNMP account. Without it, you cannot save accounts (the API answers 503). Neighbor discovery, the probe and [AD through an agent](ad-agent.md) work without it.

1. Generate a key on the server:

   ```bash
   docker compose exec backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

2. Add it to `.env`:

   ```text
   OCTOFLEET_DISCOVERY_KEY=<key>
   ```

3. Restart the backend:

   ```bash
   docker compose up -d backend
   ```

4. Back up the key, but not together with the database. Whoever has both can read the passwords.

> [!WARNING]
> Do not just replace the key. The stored passwords can then no longer be read, and you must enter each one again. Rotate it instead.

### Rotating the key

1. Generate a new key as above.
2. In `.env`, set both keys. Separate several old keys with commas.

   ```text
   OCTOFLEET_DISCOVERY_KEY=<new key>
   OCTOFLEET_DISCOVERY_KEY_PREVIOUS=<old key>
   ```

3. Run `docker compose up -d backend`. The backend encrypts everything with the new key at the start.
4. Open **Settings → Discovery → Status → Discovery key**. Wait until it shows *0 cannot be decrypted* and all secrets on the current key.
5. Remove `OCTOFLEET_DISCOVERY_KEY_PREVIOUS` and run the command again.
6. Destroy the old key. Together with it, old database backups can still be read.

Accounts that show *cannot be decrypted with the configured key* must be entered again. If somebody has the old key and a copy of the database, also change the passwords in AD and replace the SSH keys (**Rotate key**).

## Delete an account

The dialog says what ends with the account:

| Account | Effect |
|---|---|
| AD read account | Its sources stop scanning. |
| SSH installation account | Its open installations are cancelled and their enrollment tokens revoked (`client_push.job_cancelled` in the audit log). Finished ones keep their history. |

A failed installation whose account was deleted has no **Retry now**. Use **Install agent** with another account.

## Permissions

Assign them under **Users → Roles**. No permission shows stored passwords or keys.

| Permission | Allows |
|---|---|
| `discovery:read` | See and export **Fleet → Discovered**. See **Settings → Discovery**, status, rules, reference data and installations. |
| `discovery:manage` | Change **Settings → Discovery**: methods, accounts, sources, certificates, probes, rules. Ignore devices, keep them unmanaged, set their kind. |
| `discovery:push` | Install the agent: client push, and install commands for Windows. Import host keys and existing SSH keys. |

| Role or key | Has |
|---|---|
| admin | All |
| operator, viewer, auditor | `discovery:read` |
| API keys with the scope `read` or `write` | `discovery:read` |

After an upgrade from a version without these permissions, custom roles get the ones that match their old permissions, once. `nodes:write` gives none: add `discovery:manage` to roles that should ignore devices.

## Network traffic

| Method | From | To | Port |
|---|---|---|---|
| Neighbor discovery | Agents | Octofleet server | The normal port of the agents |
| Subnet probe | Server | Each address of the subnet | TCP 22, 5986 |
| Fingerprinting | Server | Each address of the subnet | TCP 9100, 631, 515, 443, 80, 445, 3389, 902, 8006, 2049; UDP 623; UDP 161 with an SNMP account |
| AD from the server | Server | Domain controllers | TCP 636 |
| AD through an agent | The chosen nodes | Domain controllers | 53, 88, 389 |
| Names, addresses and domain controllers | Server | Its DNS servers | 53 |
| Client push | Server | Device | TCP 22 |
| Reference data | Server | `standards-oui.ieee.org`, `endoflife.date` | TCP 443 |

The source is the address of the backend, or of the Docker host. Your security team needs it, and so does the `from=` option of SSH keys (`OCTOFLEET_PUSH_FROM`, see [Installation account](client-push-account.md)).

## Alerts

Create the rules under **Alerts**. None exists by default.

| Event | When |
|---|---|
| *Discovery: a method failed 3 times in a row* (`discovery_method_failing`) | A method, or a single domain controller, failed 3 times in a row. Sent once, and again only after a success. |
| *AD discovery: trusted certificate expires within 30 days* (`discovery_certificate_expiring`) | Once per certificate. See [Renew the certificate](ldaps.md#renew-the-certificate). |
| *Discovery: a new device without an agent was seen* (`discovery_new_device`) | [New devices that need action](discovered-list.md#get-an-alert-for-new-devices) |
| `agent_lost` | [An agent stopped reporting](agent-removed.md#agent-lost) |

Without a rule, look at **Settings → Discovery → Status** regularly. All texts are explained in [Status messages](messages.md).

## Large environments

Measured on a server with 8 cores and 16 GB of memory, with 55,000 discovered devices and 10,000 nodes:

| Task | Time |
|---|---|
| Open the list | 0.3 seconds, about 0.5 with 100,000 devices |
| Save an AD scan | About 18,500 computers per second |
| Probe a /16 with 1,000 new targets per second and 1,000 connections | About 200 seconds |
| Export 55,000 devices as CSV (11 MB) | 17 seconds |
| Apply a changed classification rule | About 2,200 devices per second |

Several backend processes can run at the same time. They share the work.

## Audit log

Every change is under **Audit**, never with a password, key or token.

| Entry | Records |
|---|---|
| `discovery_credential.*` | Accounts and keys. An edit names the changed fields. |
| `discovery_source.*` | AD sources, with old and new values |
| `discovery_trusted_certificate.*` | Trusted certificates |
| `discovery_probe.*` | Probes: queue, cancel, resume, settings, `discovery_probe.schedule` |
| `discovery_fingerprint.*` | Fingerprinting and the SNMP account |
| `discovery_neighbor_policy.update`, `discovery_neighbor_settings.update` | Groups, interfaces to skip, interval |
| `discovery_rule.*`, `discovery_ignore_rule.*` | Classification and ignore rules |
| `discovery_miss_settings.update`, `discovered.remove_missed` | Limits, and how many devices were removed |
| `discovered.ignore`, `discovery_host.ignore`, `discovered.unmanaged`, `discovered.kind`, `discovered.bulk.*` | Decisions in the list |
| `discovered.install_request`, `discovered.install_request.cancel` | Install commands for Windows |
| `discovered.export` | Exports, with the filters |
| `client_push.*` | Client push |
| `os_eol_override.*`, `settings.oui_sync`, `settings.os_eol_sync` | Reference data |

For removed and lost agents, see [Where it is recorded](agent-removed.md#where-it-is-recorded).

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| **Fleet → Discovered** is empty | No method is on. Turn one on under **Settings → Discovery**, and check **Status**. |
| An AD source fails | See [Troubleshooting](active-directory.md#troubleshooting) for LDAPS or [Errors](ad-agent.md#errors) for agents. |
| A probe stays *Queued* | It is outside the time window, or an overlapping subnet is being probed. |
| *could not be probed: ... ran out of sockets* | Lower **Connections at once** or raise `nofile` of the container. |
| *cannot be decrypted with the configured key* | The key was changed. Set the old one as `OCTOFLEET_DISCOVERY_KEY_PREVIOUS`. |
| A device is listed although it has an agent | Its node reports no matching MAC address or DNS domain. See [One row per device](discovered-list.md#one-row-per-device). |
| An installation fails | See [Client push: troubleshooting](client-push-troubleshooting.md). |
| A role does not see **Discovered** | Give it `discovery:read` under **Users → Roles**. |

What is deleted when: [Retention](data-protection.md#retention).
