# Client push: SSH host keys

[Discovery](README.md) › Client push: SSH host keys

How Octofleet decides to trust a target's SSH host key, and how to approve keys one by one or at scale.

## How a host key gets approved - in this order

Every installation job, and an account's **Test**, decides the host key a target presents the same way:

| # | Way | Setting | Recommended |
|---|---|---|---|
| 1 | **Pinned key** - approved before for this target (by hand or by one of the ways below) | - | - |
| 2 | **Host CA** (`@cert-authority`) or an imported **known_hosts** line | [Trusted host keys](#trusted-host-keys) | yes: the keys come from a source you already trust |
| 3 | **SSHFP** records of the target's DNS name, only with a **DNSSEC-validated** answer | always tried for an FQDN | yes, where the zone is signed |
| 4 | **Trust on first use** | per installation account, **off** by default | only on a network path you trust |
| 5 | **Approval by hand** - the dialog: the fingerprint typed from the target | - | the fallback |

A key that contradicts a step stops the job (`host_key_mismatch`, not retried): a revoked key, a known_hosts line or
validated SSHFP records with another key, a certificate the CA did not sign - and **a key other than the pinned one**
(*The SSH host key of ... was refused: it does not match the key approved before (SHA256:...). If the host was
reinstalled, Forget its key under Trusted host keys and push again*). Every automatic approval is pinned, listed on
Trusted host keys with its source and audited (`client_push.trust_host_key` with `via`).

Such a job offers **Check host keys** (Trusted host keys, searched for the target), not **Retry now**: a retry
would only be refused again. Which of the two the row offers - and whether the server accepts a retry
(`POST /client-push/jobs/{id}/retry`, else 409) - follows the **current** trust state of the key the job stopped at,
not what happened since the stop: it is still refused while the key is revoked, while the host's name or address has
a pin with another key, or while an imported line names the host or address (plainly) with another key of that type.
A revoked key that is forgotten offers Retry now; revoked again, Check host keys again. Patterns, host CAs and SSHFP
are left to the check itself: a retry they refuse stops again with its reason.

**SSHFP and DNSSEC.** The server asks its resolver for the SSHFP records (RFC 4255) of the target's FQDN with the
DNSSEC OK and AD bits set, and counts the answer only when the reply has **AD** (Authenticated Data): the resolver
validated the DNSSEC chain. Octofleet does not validate signatures itself, so the resolver must be a validating one
on a path you trust: set `OCTOFLEET_DNSSEC_RESOLVER` (comma-separated addresses, e.g. a local unbound or the
validating resolver of the network) - without it the system's resolvers are asked, and Docker's embedded DNS may not
pass AD on. **Without AD SSHFP does not count** (no DNSSEC for the zone, a resolver that does not validate): the job
goes on to trust on first use, if the account allows it, or waits for an approval by hand, as without SSHFP.
Validated records for other key types only say nothing about this key. Create the records on a target with
`ssh-keygen -r <fqdn>`.

**Trust on first use** (the installation account's *Trust the first host key a target in this account's scope
presents*; off by default; turning it on needs `discovery:push` and a confirm) stores the first key a target presents
as *Approved automatically (first use)* - listed on Trusted host keys, audited with `via` *first use*; a later
different key still stops the job. The risk in one sentence: **whoever impersonates a host at the first connection
gets a root push.** For comparison: Ansible (`host_key_checking = False`) and Puppet Bolt (`host-key-check: false`)
can turn the check off entirely - every key, every time; OpenSSH's `StrictHostKeyChecking accept-new` is trust on
first use as here. All of them document it as a convenience for networks you trust, not as a default; here it is
limited to the account's scope, off by default, and never replaces a pinned key.

## When an installation waits for an approval

A job that reaches step 5 waits (*Host key needs approval*, the fingerprint received, **Approve**) - in the
Discovered row (the rows follow a moving job every 5 s), the installations list and the job's own state. Nobody has
to look for it:

- **The bell** and **Tasks** show *N installations wait for a host key approval* to users with `discovery:push`; the
  entry opens the oldest job's approval dialog (`/settings/discovery/push?approve=<job>`).
- **Events**: `client_push_host_key_waiting` once per job when it starts to wait and once a day while it waits
  (*still waits*), `client_push_host_key_expired` when its deadline (7 days after it was queued) passes - to the
  channels of the alert rules for these events (Alerts -> Rules), with the cooldown of the rule. They carry the
  target, the fingerprint received and the job id; no user data.
- At the deadline the job ends: failed, step `host_key_expired`, *Expired: host key never approved* (audited as
  `client_push.host_key_expired`).

**Test** on an installation account meets the same decision: a key that is not approved yet is offered in the Test
result (*The target presented the host key SHA256:...*) with **Approve SSH host key** - the same dialog; the server
reads the key again at the address the scope check passes and pins it only when the typed fingerprint matches.
The Test then goes on. Approving needs `discovery:push`.

## Approving host keys at scale: known_hosts and host CAs

One click per host does not scale. **Import known_hosts** on [Trusted host keys](#trusted-host-keys) imports
`known_hosts` lines - pasted, or read from a file: from `ssh-keyscan` run on a host you trust, or exported from
Ansible, Puppet or another inventory that already knows the keys:

| Line | Effect |
|---|---|
| `srv-01.example.com,10.0.0.21 ssh-ed25519 AAAA...` | pre-approves that host's key; patterns (`*.example.com`, `!db-*`), hashed names (`\|1\|...`) and `[host]:22` work as in OpenSSH |
| `@cert-authority *.example.com ssh-ed25519 AAAA...` | trusts a host CA: a host that presents a certificate signed by it - a host certificate, valid now, naming the host (FQDN, short name or address) as a principal - is accepted; its certified key is pinned |
| `@revoked * ssh-ed25519 AAAA...` | refuses that key everywhere |

A job whose host has no approved key checks these first: a matching key is approved without a click (audited as
`client_push.trust_host_key` with `via` *known_hosts* or the CA's fingerprint); a key that contradicts an entry of
its type - or a certificate the CA did not sign, expired, or for another name - **stops the job** (failed,
`host_key_mismatch`, not retried; audited as `client_push.host_key_refused`). An entry that lists only other key
types makes the server ask the host for that type. **Approve waiting jobs from known hosts** (above the agent
installations, while jobs wait) runs the same check for every waiting job after an import. Imports and deletions are
audited (counts and CA fingerprints); comments of the lines are not stored, as they often name a person. Importing and
deleting needs `discovery:push`.

## Trusted host keys

**Settings -> Discovery -> Trusted host keys** (`/settings/discovery/host-keys`; the Client push section shows one
line, *N trusted host keys, M revoked - Manage* - a revoked key is never counted as trusted -, and how many jobs a key mismatch stopped in the last 7 days, in amber - a job a revoked key stopped is counted apart, *1 job stopped by a revoked key*) lists
every trust decision in one table:

| Source | What it is |
|---|---|
| Approved by hand | a key an admin approved in a push job's or a Test's dialog, pinned for that host |
| Approved automatically (first use) | the first key a target presented to an account with trust on first use |
| SSHFP (DNSSEC) | a key that matched the target's DNSSEC-validated SSHFP records |
| Imported | an imported `known_hosts` line, or a key a job pinned because such a line matched |
| Host CA | an `@cert-authority` line, or a certified key a job pinned because the CA signed it |
| Revoked | an `@revoked` line or a revoked key: refused everywhere |

**One entry per key and host.** A key is pinned per name a Test or a job used, and an imported line names the hosts
it lists - so one host often has several decisions: a Test against `srv-01`, a push to `srv-01.example.com`, a push
to `192.0.2.96` and an imported line for `192.0.2.96`. The list shows them as **one entry** with every alias of the
host (names first, then addresses) and every decision in it. Decisions are one entry only when they are about the
**same key** and their names meet: the same name or address, the address the key was read at (each pin keeps the
address its Test or job connected to), names the discovery data knows as one device (host name, FQDN, address, PTR
name), or an imported line whose pattern (`*.example.com`, a hashed name) matches the other's names. **A shared key
alone never joins two hosts:** cloned VMs with the same host key but other names and addresses stay separate
entries - a search for the fingerprint shows all of them.

**The names listed are the names the check accepts.** A connection by a name is trusted when the name's own pin has
the key it presents - or, when the name has no pin of its own, when that key equals the pin of the **address the name
resolves to** (from the discovery data, else DNS), as OpenSSH's `CheckHostIP` does. The name is then pinned as well,
with the address pin's source and approver, audited as `client_push.trust_host_key` with `via` *the pin of its
address 192.0.2.96*; the entry says so on that name's line (*srv-01: trusted via the pin of 192.0.2.96*), not
*pinned by a Test*. A key pinned for `192.0.2.96` therefore also covers `srv-01.example.com` and `srv-01` when they
resolve to that address: the entry lists them (the discovery data's names for a pinned address). A mismatch on
either side stops the job or the Test: another key at the address, or a name whose own pin disagrees with its
address's pin (*it does not match the key pinned for its address 192.0.2.96*). The address a key was merely read at
is not listed: a pin of `srv-01` read at `192.0.2.96` does not trust a connection to `192.0.2.96`.

Each entry shows the host and its aliases (IPv4, IPv6, names, `*.example.com`; a hashed name stays hidden), the key
type, the SHA256 fingerprint (**Copy**), its sources, who added it and when, and **every decision in it with where it
was made** - *srv-01: Approved automatically (first use), pinned by a Test*, *srv-01.example.com: Approved by hand,
pinned by a push (admin)*, *192.0.2.96: Imported, imported line (admin)* - (a key pinned before this was recorded
says *pinned*). **Last push** and **Last test** say when a push job's or an account Test's login last relied on the
key: a login counts when the SSH connection got past the host key check (a successful install, or a refused login or
a failed install step - the key was checked), for the pin of the name it connected to with that key and the imported
line or host CA that approved it; *never* when neither has happened yet. A pin that gets another key starts at
*never* again. A pin made before these were recorded gets its **Last push** from the jobs once, at the start: the
newest install that ran on that target name after the pin got its key (a Test left no trace: its **Last test** stays
*never* until the next one).
The list is paged on the server (50 entries); the search finds an entry by any alias - a part of a name, an FQDN, an
address (an IPv6 address in any notation) -, a fingerprint or a user; filters by source and key type; sorted by date,
last use (push or Test) or host. Each change of a decision rebuilds the entries of its key only (one indexed read), so the page
reads one table, sorted by its indexes.

- **Forget** - the host was reinstalled or got a new key on purpose: the **whole entry** is removed - every pin and
  imported line of that key for the host's aliases -, and the next push to the host asks for an approval again
  (unless another imported line or a host CA decides). Forgetting a revoked entry takes the refusal back.
- **Revoke** - the key must never be trusted again (a compromised host, a key that leaked, a retired image): it
  becomes an `@revoked` entry for every host (`*`), and every pin and host line with that key is removed - of this
  host and of any other host that shares the key. A push that meets it stops with *The SSH host key of ... was
  refused* (not retried). Revoking a host CA's key also removes the CA entry. The revoked entry keeps the record:
  *Was trusted for srv-01, 192.0.2.96 - imported by admin, approved on first use; revoked by operator at ...* - the
  hosts and who had trusted the key are kept for the record only (the search finds the entry by them); the entry
  still names `*`, the record never makes the key match a host.

Both work on one entry or on the entries chosen (at most 500 at a time) after a confirm in an Octofleet dialog (not
the browser's) that names each host with its aliases and the fingerprint, and says what happens; for Revoke the button
is red and Cancel has the focus. They need
`discovery:push` (reading the list needs `discovery:read`) and are audited as `client_push.forget_host_key` and
`client_push.revoke_host_key` with the hosts and fingerprints.
