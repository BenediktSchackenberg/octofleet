# Client push messages

[Discovery](README.md) › [Client push](client-push.md) › Messages

Look up messages of dialogs, host keys, imports and accounts. For states and errors of an installation, see [Client push problems](client-push-troubleshooting.md). `...` stands for a name, an address or a list.

## Start an installation

### In the Install dialog

| Message | What to do |
|---|---|
| *No installation account yet ...*, *Add an SSH account under Discovery settings -> Client push.*, *SSH push needs an installation account ...* | [Add an SSH account](client-push-account.md) |
| *Pick an installation account and a host* | Choose both under **Install on (host)** |
| *The SSH host key is known: the install starts without a question.* | Nothing |
| *The SSH host key is not known yet: this account trusts it on first use.* | Nothing, see [Trust on first use](client-push-host-keys.md#trust-on-first-use) |
| *The SSH host key is not known yet: the install waits until you approve it ...* | Install, then [approve the key](client-push-host-keys.md#approve-a-key-by-hand) |
| *The name does not resolve now: each attempt resolves it again.* | The installation can start. Fix DNS, or install by address. |
| *Outside the account's scope (...).* | Use another account or change the [scope](client-push-account.md#limit-the-account-with-a-scope) |
| *Not an SSH installation account.*, *No longer in the list.* | Reload the page |

### Refused installations

These appear in the dialog or as a notice.

| Message | Cause | What to do |
|---|---|---|
| *Client push is disabled* | It is off | Tick **Allow client push** |
| *Windows client push is not available: it would need NTLM ...*, *Windows: no client push - use the enrollment command.* | Windows target or WinRM | See [Windows](client-push.md#windows) |
| *Already has an agent: ...*, *... already has an agent: ...*, *Host already has an agent* | A node matches the device, also one whose agent was uninstalled but that was not deleted | Open the node. To install again, [delete the node](../agents/remove.md). |
| *An install is already running or waiting.*, *Host already has an active push job* | Another installation is open | Wait, or select **Cancel install** in the **...** menu |
| *The computer account is disabled in AD: no agent to install* | Disabled in Active Directory | Check the computer account |
| *A failover cluster name (CNO/VCO): install the agent on the cluster's nodes instead* | The name belongs to a cluster | Install on the cluster nodes |
| *The device was not seen recently: check that it still exists first* | Discovery no longer finds it | Check the device |
| *No address to connect to.*, *Host has no reachable address* | The row has no name or address | Use **Install on (host)** |
| *Target must be a host name or an IPv4 or IPv6 address* | Typing error in **Install on (host)** | Correct it |
| *Discovered host not found* | The row was deleted or ignored | Reload **Discovered** |
| *Transport does not match the discovered operating system* | API call with the wrong transport | Use `ssh` |
| *Installation credential and transport do not match*, *Installation account not found* | The account is gone or not an SSH account | Choose an SSH account |
| *Invalid Host header - set the API server URL in Settings > Provisioning* | No usable server address | Set the API server URL |

### Retry, cancel and approve

| Message | Cause | What to do |
|---|---|---|
| *This install was cancelled: start a new one with Install agent* | Cancelled installations cannot be retried | **Install agent** |
| *The installation account of this job was deleted: install again with another account (Install agent)* | The account is gone | **Install agent** with another account |
| *The host key is still refused (...): check Trusted host keys ...* | The key is still revoked, or another key is trusted | See [A key was refused](client-push-host-keys.md#a-key-was-refused) |
| *Job is not failed or waiting for retry*, *Only an open install can be cancelled - this one is ...*, *Job is not waiting for a host key*, *Push job not found* | The state has changed | Reload the page |

## Host key messages

### In the approval dialog and the Test

| Message | What to do |
|---|---|
| *The target presented the host key .... Compare it with the target and approve it; the Test then goes on.*, *The SSH host key of ... has not been approved yet* | Select **Approve SSH host key** |
| *Does not match the fingerprint this server received - do not approve.*, *Fingerprint mismatch* | Compare again on the console. Include `SHA256:` and check that the key type is the same. |
| *Fingerprint mismatch: the host presents another key than the one typed* | The host answers with another key now. Check the host. |
| *The SSH host key of ... could not be read* | The host is not reachable. Check the network. |
| *SSH installation account not found* | The account was deleted. Reload the page. |

### Reasons for a refused key

They follow *The SSH host key of ... was refused:*. Check the host before you change anything.

| Reason | What to do if the host is fine |
|---|---|
| *it does not match the key approved before (...)*, *... approved automatically on first use (...)* | **Forget** the old key |
| *it does not match the key pinned for its address ... (...)* | **Forget** the key of the address, for example after the address moved to another host |
| *the host key does not match the imported known_hosts entry* | **Forget** the line and import the right one |
| *the host offers none of the key types listed for it in known_hosts* | Import a line for a key type the host has |
| *the host key is revoked (Trusted host keys)*, *the certified host key is revoked* | **Forget** the revoked entry only if revoking it was a mistake |
| *it does not match the DNSSEC-validated SSHFP records of ...* | Update the records with `ssh-keygen -r` |
| *the host certificate was refused: ...* | See below |

| Certificate reason | Fix |
|---|---|
| *not a certificate* | Set `HostCertificate` in `sshd_config` |
| *unsupported certificate type* | Sign an Ed25519, ECDSA or RSA key |
| *not a host certificate* | Sign with `ssh-keygen -h` |
| *the certificate cannot be read* | Sign the key again |
| *the certificate is not valid now* | Renew it |
| *the certificate does not name this host* | Sign with `-n` and the FQDN, short name or address |
| *no trusted CA signed it* | Import this CA, or sign with a trusted one |

### Counts of waiting and stopped installations

| Text | What to do |
|---|---|
| *... installations wait for a host key approval* | Approve them, or select **Approve waiting jobs from known hosts** |
| *... jobs stopped by a key mismatch ... in the last 7 days* | Follow the link and check the hosts |
| *... jobs stopped by a revoked key ... in the last 7 days* | Expected if you revoked the key. Otherwise, check the hosts. |

## Import known_hosts

| Message | Fix |
|---|---|
| *No usable line: ...* | Nothing was imported. Up to 5 reasons from the rows below follow. |
| *line ...: unknown marker ...* | Only `@cert-authority` and `@revoked` are allowed |
| *line ...: expected hosts, key type and key* | The line is incomplete |
| *line ...: unsupported key type ...* | DSA keys and certificates are not supported. Use an Ed25519, ECDSA or RSA key. |
| *line ...: the key is not valid base64 of a ... key* | The key is damaged. Copy the line again. |
| *Entry not found*, *not a host key row: ...* | The entry was deleted already. Reload the page. |
| *source: one of ...*, *sort: one of ...* | API only: invalid filter or sort value |

## Accounts

### Add or change an account

| Message | What to do |
|---|---|
| *No from=: the key works from any address. ...* | Run **Test** and select **Use it**, see [from=](client-push-account.md#from-the-addresses-the-targets-see) |
| *from= names ... - an address of the backend container's own network. ...* | Targets never see this address. Run **Test** and select **Use it**. |
| *from=: ... is not an IP address or network (...)* | Use addresses or networks, not host names |
| *from=: at most 32 addresses or networks* | Use networks |
| *No scope: this key may be used on every host. ...* | Set a [scope](client-push-account.md#limit-the-account-with-a-scope) |
| *scope: ... is not an IP address, network, domain or OU (...)* | Correct the entry. Only a leading `*.` is a wildcard. |
| *scope: ... is not an OU (...)* | Write `ou:` and the full DN, for example `ou:OU=Servers,DC=example,DC=com` |
| *scope: at most 32 scope entries* | Use networks or domains |
| *New SSH accounts use a key: leave the password empty ...* | Leave it empty and put the key line on the targets |
| *This account uses a key; it does not take a password*, *This account uses an imported key; it does not take a password* | Leave the password empty |
| *An imported key's line belongs to its automation account: Octofleet never removes it* | **Remove access after install** is not possible for imported keys |
| *Trust on first use is for SSH installation accounts* | Not possible for this kind of account |
| *Permission denied: discovery:push* | You need this permission for imported keys and trust on first use |
| *WinRM accounts cannot be added: ...* | See [Windows](client-push.md#windows) |

### Keys

| Message | What to do |
|---|---|
| *Only SSH accounts have keys* | **Rotate key** is not possible for this kind of account |
| *This account uses an imported key: replace it with the automation account's new key* | Use **Replace key** |
| *Only an account with an imported key takes a replacement key* | Use **Rotate key** |
| *The private key cannot be used: ...* | See the reasons below |

| Reason | What to do |
|---|---|
| *not a private key in OpenSSH or PEM format* | Choose the private key, not the `.pub` file |
| *the key is protected by a passphrase: enter it*, *the passphrase is wrong* | Enter the right passphrase |
| *this key has no passphrase: leave it empty* | Leave it empty |
| *ECDSA curve ... is not supported (P-256, P-384, P-521)*, *only Ed25519, ECDSA and RSA keys are supported (no DSA)* | Use another key |
| *RSA keys need at least 3072 bits (this one has ...)* | Use a longer key or Ed25519 |

### Test and discovery key

| Message | What to do |
|---|---|
| *Target hostname is required* | Fill in **Test against (host)** |
| *Credential not found* | The account was deleted. Reload the page. |
| *OCTOFLEET_DISCOVERY_KEY is required for discovery credentials* | Set [the discovery key](operations.md#the-discovery-key) |
| *... must be a Fernet key* | Generate a valid key |

## Agent removed or lost

| Text | What to do |
|---|---|
| *Agent lost: the device is on the network, its agent stopped reporting* | Check the agent, or select **Reinstall** in **Discovered** |
| *Agent removed on the device ...* | Select **Install agent** if you want it back |

See [When an agent is removed or stops reporting](agent-removed.md).
