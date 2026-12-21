# Client push: failure messages

[Discovery](README.md) › Client push: failure messages

## SSH failure messages

| Message | Cause | Fix |
|---|---|---|
| *SSH key login to ... was refused: the key line ending octofleet-push-<id> is missing in ~<user>/.ssh/authorized_keys (check on the host: grep -c ...), was removed after an install, or its from= does not allow ...* | the line is not in `~/.ssh/authorized_keys` of that user (often: another account's line was copied), it was removed, or `from=` lists another address than the target sees | run the `grep -c` from the message on the host (0: the line is missing - copy it from that account, picked in the SSH keys section); check `from=` against the address in the target's `/var/log/auth.log` (*Connection from ...*) |
| *SSH password login to ... was refused* | a password account with a wrong password, or the target allows keys only | switch the account to a key |
| *The SSH host key of ... does not match the approved key* | the host was reinstalled, or something else answers on its address | approve the new key only if you know why it changed |
| *SSH connection to ... was closed before the SSH greeting: ... PerSourcePenalties ... MaxStartups* | OpenSSH 9.8+ refuses an address for a while after failed logins; or too many connections at once | wait, fix the cause of the failed logins |
| *SSH installation failed with exit code 1: sudo: a password is required - the account needs root or the sudoers line for .../install.sh* | no sudoers line, or one for another path | add the sudoers line from the account's commands |
| *SSH installation failed with exit code N: ... - the staged files did not check out* | a staged file changed on the way (`sha256sum -c`) | push again; check disk space and the account's home on the target |
| *SSH installation failed with exit code N: <the installer's line> - the installer output is on the job* | the installer stopped (packages, the server not reachable from the target, enrollment not approved) | read the output in the job's **Details** |
| *SSH host key could not be read: ...* | the target closed the connection or did not answer on port 22 (the reason follows) | as for the connection messages above |
| *SSH connection to ...:22 failed (...)* | no route, port closed, timeout | network and firewall |

## Every message

`...` stands for a value (host, address, path, list). "Row" is the install state in **Fleet -> Discovered**;
"Installations" is **Agent installations** on the Client push page and the Jobs page; "Notice" is the error notice
after a button; "Test" is the Test result under Installation accounts; "Account" is the Add/Edit dialog or the key
panel; "Dialog" is the host key approval dialog.

**Job states and notes (UI texts, `en.json`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| Queued / Installing / Waiting for the agent / Installed | Row, Installations | normal progress | - |
| Retry pending | Row, Installations | a failure that may pass by itself - timeout, refused or reset connection, a name that does not resolve, sshd closing before its greeting; next attempt in an hour | wait, or fix the network and **Retry now** |
| Installer timed out - one automatic retry | Row, Installations | the installer did not finish within 15 minutes, the agent has not checked in, and the installer was stopped (still running after 5 more minutes: SIGTERM, then SIGKILL) or had ended; next attempt in 5 minutes. When the agent had checked in, the install counts as done and is not run again | wait; a second time-out is **Failed - needs action** with the installer's output so far (Details) |
| Failed - needs action | Row, Installations | a failure no retry fixes - a refused key or password login, sudo refused, the installer's own error, a staging error, a credential that cannot be decrypted; not retried (step `needs_action`) | fix the cause (the error says which), then **Retry now** |
| Cancelled (Cancelled by ...) | Row, Installations | **Cancel install** ended an open install (its enrollment token revoked) | install again with **Install agent** |
| Cancelled: its installation account was deleted | Row, Installations | the account was deleted while the install was open | **Install agent** with another account |
| Its installation account was deleted: install again with another account (Install agent). | Row, Installations | a failed job's account is gone; no **Retry now** | **Install agent** with another account |
| Failed | Row, Installations | the job ended (error below the state) | see the error |
| Host key needs approval | Row, Installations | no trust source decided the host key | [3.5](client-push-pitfalls.md#host-key-approval) |
| Stopped: host key refused | Row, Installations | the key contradicts a pin, known_hosts line, CA, revocation or SSHFP | check the host; then Trusted host keys |
| Expired: host key never approved | Row, Installations | the job waited 7 days | approve or import, then **Retry now** |
| Check host keys - a retry only works after the entry that refused the key is forgotten or replaced | Row (primary button), Installations | refused key, no trust decision since | Forget the entry that refused it or import the right key |
| Access removed: the key line is gone from the target | Row, Installations | removal after install worked | - |
| Access removal: the key line was not on the target (already removed?) | Row, Installations | no line with the account's comment | check the target; nothing to remove |
| Access was not removed | Row, Installations | removal failed (details follow) | remove the line by hand |
| 1 installation waits / {n} installations wait for a host key approval | Installations | jobs waiting | approve, or **Approve waiting jobs from known hosts** |
| {n} installations wait for a host key approval | bell, Tasks | jobs waiting | open the entry |
| {n} jobs stopped by a key mismatch / a revoked key in the last {days} days (one job: named, "1 job stopped ... on srv-01.example.com") | Client push (Trusted host keys line), Trusted host keys, its overview card | refused keys | the count is a link: one job opens its Details, more the installations filtered by that reason |
| {n} jobs stopped by a revoked key in the last {days} days | Client push (Trusted host keys line), Trusted host keys | the key the job met is revoked now | expected if you revoked it; else check the hosts |
| Does not match the fingerprint this server received - do not approve. | Dialog | typed fingerprint differs | compare again on the console |
| The target presented the host key {fingerprint}. Compare it with the target and approve it; the Test then goes on. | Test | Test met an unapproved key | **Approve SSH host key** |
| Connection failed | Test | prefix of a failed Test | see the text after it |
| No from=: the key works from any address. Run Test against a target: ... | Account | `from=` empty | [3.1](client-push-pitfalls.md#from-shows-the-container-address) |
| from= names ... - an address of the backend container's own network. ... | Account | container address in `from=` | [3.1](client-push-pitfalls.md#from-shows-the-container-address) |
| No scope: this key may be used on every host. ... | Account | imported key without scope | set a scope |
| No installation account yet | Row | no SSH account | add one |
| No installation account yet: add an SSH account under Settings -> Discovery -> Client push ... | Install dialog | no SSH account | add one |
| Outside the account's scope (...). | Install dialog | the pre-check found the host outside the scope | another account, or widen the scope ([3.4](client-push-pitfalls.md#scope-formats-and-host-names)) |
| Already has an agent: ... | Install dialog | an agent with its name, MAC or address checks in | open the node; nothing to install |
| An install is already running or waiting. | Install dialog | an open job for the host | wait, or **Cancel install** in **...** |
| The SSH host key is not known yet: the install waits until you approve it ... | Install dialog | no pin, known_hosts line or CA; first use off | install, then approve ([3.5](client-push-pitfalls.md#host-key-approval)) |
| The name does not resolve now: each attempt resolves it again. | Install dialog | DNS has no answer now (warning, the install starts) | fix DNS or install by address |
| SSH installation failed with exit code N: ... | Row, Installations | `install.sh` failed; the line names the error | **Details** - the installer output ([Where are the logs](client-push-logs.md#where-the-logs-are)) |
| This install was cancelled: start a new one with Install agent | Notice | Retry now on a cancelled job (API 409) | **Install agent** |
| The installation account of this job was deleted: install again with another account (Install agent) | Notice | Retry now on a job without account (API 409) | **Install agent** |
| Only an open install can be cancelled - this one is ... | Notice | Cancel on a finished job (API 409) | - |
| Add an SSH account under Discovery settings -> Client push. | Installations (manual target) | no SSH account | add one |
| SSH push needs an installation account (an SSH login that can run sudo -n, ...), port 22 and curl, jq, bc on the device. | Row (hover) | no SSH account | add one |
| Agent lost: the device is on the network, its agent stopped reporting | node page, Discovered (Agent lost filter) | no contact for N days, device seen | check the agent, or **Reinstall** |
| Agent removed on the device ... | node page, Discovered | goodbye from an uninstall | **Install agent** again if wanted |

**Starting and retrying (`client_push.py`, `provisioning_config.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| Client push is disabled | Notice | switch off | tick **Allow client push** |
| Windows client push is not available: it would need NTLM, ... (MSI with ENROLL_TOKEN). | Notice, Row (step `windows_push_unavailable`), Test | Windows target or WinRM | MSI with enrollment token |
| Target must be a host name or an IPv4 or IPv6 address | Notice (Install on (host)) | invalid manual target | fix the entry |
| Discovered host not found | Notice | row deleted or ignored | reload Discovered |
| Host already has an agent | Notice | a node matches the device (also a node uninstalled from the console but not deleted) | [3.8](client-push-pitfalls.md#removing-an-agent-and-why-a-device-reappears) |
| The computer account is disabled in AD: no agent to install | Notice | AD account disabled | - |
| A failover cluster name (CNO/VCO): install the agent on the cluster's nodes instead | Notice | cluster name | push to the nodes |
| The device was not seen recently: check that it still exists first | Notice | discovery missed it | check the device |
| Transport does not match the discovered operating system | Notice | API call with a wrong transport | use SSH |
| Host has no reachable address | Notice | row without name or address | - |
| Installation credential and transport do not match | Notice | account missing or not SSH | pick an SSH account |
| Host already has an active push job | Notice | a job is queued, running or waiting | wait, or act on that job |
| Invalid Host header - set the API server URL in Settings > Provisioning | Notice | no API server URL and an unusable Host header | set the URL in Settings -> Provisioning |
| The host key is still refused (...): check Trusted host keys ... | Notice (Retry now) | retry while the key is still refused | [3.5](client-push-pitfalls.md#host-key-approval) |
| Job is not failed or waiting for retry | Notice | job already moved on | reload |
| Job is not waiting for a host key | Dialog | already approved, expired or stopped | reload |
| Fingerprint mismatch | Dialog | typed value differs from the received one | compare again |

**During the job (`client_push.py`, `push_waiting.py`, `push_scope.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| ... does not resolve (DNS) | Row, Installations (retried), Notice | no address in discovery data or DNS | fix DNS or use the address |
| ... is outside the scope ...: ... | Notice, Test, Row (step `scope_changed`) | target not in the scope (reasons below) | [3.4](client-push-pitfalls.md#scope-formats-and-host-names) |
| its address is in none of the networks | (reason of the line above) | address not in any network entry | add the network |
| its name is not in ... | (reason) | no domain entry matches | add the domain or test by FQDN |
| it has no name to match the domains | (reason) | target is an address without a name | add the network |
| its OU ... is not in ... | (reason) | AD computer in another OU | add the OU |
| its OU is not known (not an AD computer) | (reason) | OU entry, but no AD row | add a network or domain entry |
| SSH host key could not be read | Row, Installations (retried after a timeout or a refused connection, else needs action) | port 22 closed, host down, timeout | network and firewall |
| Installation credential is missing | Row, Installations | the account was deleted | **Install with another account** |
| Installation credential cannot be decrypted | Row, Installations (needs action) | discovery key changed, or the imported key no longer loads | restore `OCTOFLEET_DISCOVERY_KEY` (or set the old one as `OCTOFLEET_DISCOVERY_KEY_PREVIOUS`); **Replace key** |
| Agent did not check in within seven days | Row, Installations (step `expired`) | installed, but the agent never reported | check the agent on the target: `journalctl -u octofleet-agent` |
| Expired: the host key was never approved | Row, Installations | waited 7 days for approval | [3.6](client-push-pitfalls.md#jobs-waiting-for-approval) |
| SSH installation failed: the staged files did not check out, or sudo -n refused (the account needs root or the sudoers line for .../install.sh) | Row, Installations (needs action) | no or wrong sudoers line, checksum failed, or install.sh failed (its output is discarded) | [3.2](client-push-pitfalls.md#the-push-user-and-the-sudoers-line) |
| Access was not removed: ... | Row, Installations (not retried) | removal failed after install; one of the reasons below | remove the line by hand |
| removing the key line failed: ~/.ssh/authorized_keys could not be rewritten | (reason of the line above) | file not writable or missing | check owner and mode |
| no approved host key | (reason) | the host key was forgotten before the removal | remove the line by hand |

**SSH errors (`client_push.ssh_error_message`, used by jobs and Test)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| SSH key login to ... was refused: the key line ending octofleet-push-<id> is missing in ~<user>/.ssh/authorized_keys (check on the host: grep -c 'octofleet-push-<id>' ~<user>/.ssh/authorized_keys), was removed after an install, or its from= does not allow the address this server connects from | Row, Installations (needs action), Test | generated key not on the target (the grep says 0), removed, or `from=` wrong | [3.1](client-push-pitfalls.md#from-shows-the-container-address), [3.3](client-push-pitfalls.md#the-second-push-after-remove-access-after-install) |
| SSH key login to ... was refused: the automation account's key is not authorized there for this user (its line in ~/.ssh/authorized_keys, or a from= that does not allow Octofleet's address), or the account is not on that host | Row, Installations, Test | imported key not on the target, or its own `from=` | check the automation account on that host |
| SSH password login to ... was refused (wrong password, or the target allows keys only) | Row, Installations, Test | old password account | **Switch to a key** |
| SSH connection to ... was closed before the SSH greeting: sshd may refuse this server's address for a while after failed logins (OpenSSH 9.8+ PerSourcePenalties), or hit MaxStartups | Row, Installations, Test | sshd penalty or too many connections | wait, fix the failed logins |
| SSH login to ... failed: the target offered no method this account can use | Row, Installations, Test | sshd allows no public key (or no password) | allow `publickey` for the user |
| SSH connection to ...:22 failed (...) | Row, Installations, Test | no route, closed port, timeout; the name in brackets is the error class. Also a file error while staging (for example `PermissionError` when the home is not writable, `FileNotFoundError` when the server misses its Linux agent files) | network, firewall; home directory; agent files in the backend image |
| SSH failed (...) | Row, Installations, Test | other SSH error | check sshd's log on the target |
| The SSH host key of ... does not match the approved key. Approve the new key only if you know the host was reinstalled or its key was changed | Row, Installations | the key changed between check and login | check the host; Forget if expected |
| SSH host key has not been approved | Test | internal guard: no trusted key | run Test again |

**Host key refusals (`client_push.py`, `push_trust.py`)**. A job shows *The SSH host key of ... was refused:
<reason>. Check the host before you push to it* (state *Stopped: host key refused*, not retried, audited as
`client_push.host_key_refused`); a Test shows *The SSH host key of ... was refused: <reason>*.

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| The SSH host key of ... was refused: ... | Row, Installations, Test | one of the reasons below | check the host first |
| it does not match the key approved before (...). If the host was reinstalled, Forget its key under Trusted host keys and push again | (reason) | another key than the pinned one | reinstalled: Forget; else investigate |
| it does not match the key approved automatically on first use (...). If the host was reinstalled, ... | (reason) | as above, pin from trust on first use | as above |
| the host key does not match the imported known_hosts entry | (reason) | an imported line of that type has another key | fix or Forget the line, import the right one |
| the host offers none of the key types listed for it in known_hosts | (reason) | line of a type the host does not have | import a line of a type it has |
| the host key is revoked (Trusted host keys) | (reason) | the key was revoked | Forget the revoked entry only if that was a mistake |
| it does not match the DNSSEC-validated SSHFP records of ... | (reason) | SSHFP records name another key | update the records (`ssh-keygen -r`) |
| the host certificate was refused: ... | (reason) | host CA applies, certificate not accepted (reasons below) | fix the certificate |
| not a certificate | (certificate reason) | the host sent no certificate | configure `HostCertificate` in sshd |
| unsupported certificate type | (certificate reason) | not Ed25519, ECDSA or RSA | re-sign with a supported type |
| not a host certificate | (certificate reason) | a user certificate | sign with `ssh-keygen -h` |
| the certificate cannot be read | (certificate reason) | malformed certificate | re-sign |
| the certificate is not valid now | (certificate reason) | expired or not yet valid | renew |
| the certificate does not name this host | (certificate reason) | principals lack FQDN, short name or address | re-sign with `-n` naming the host |
| no trusted CA signed it | (certificate reason) | another CA | import that CA, or re-sign |
| the certified host key is revoked | (reason) | the certified key is `@revoked` | check the host |
| The SSH host key of ... has not been approved yet | Test | no trust source decided | **Approve SSH host key** |
| The SSH host key of ... could not be read | Dialog (Test approval) | host not reachable at the checked address | network |
| Fingerprint mismatch: the host presents another key than the one typed | Dialog (Test approval) | typed value is not the host's key | compare again |
| SSH installation account not found | Dialog (Test approval) | account deleted or not SSH | reload |

**known_hosts and Trusted host keys (`client_push.py`, `push_trust.py`, `push_host_keys.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| No usable line: ... | Import known_hosts | no line could be used; up to 5 reasons below | fix the lines |
| line ...: unknown marker ... | Import known_hosts | marker other than `@cert-authority` or `@revoked` | fix the line |
| line ...: expected hosts, key type and key | Import known_hosts | too few fields | fix the line |
| line ...: unsupported key type ... | Import known_hosts | DSA or a certificate type | use a plain key type |
| line ...: the key is not valid base64 of a ... key | Import known_hosts | damaged or mismatched key | copy the line again |
| Entry not found | Notice (API) | entry deleted already | reload |
| not a host key row: ... | Notice (API) | invalid row key in a Forget/Revoke call | reload |
| source: one of ... | API | invalid filter | - |
| sort: one of ... | API | invalid sort | - |

**Accounts (`agentless_discovery.py`, `push_keys.py`, `push_scope.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| Target hostname is required | Test | **Test against (host)** empty | enter the host |
| Credential not found | Test, Account | account deleted meanwhile | reload |
| WinRM accounts cannot be added: Windows client push is not available because it would need NTLM, which Octofleet does not support | Account | WinRM account | [Windows](client-push.md#windows) |
| New SSH accounts use a key: leave the password empty, then put the key line the account shows on the targets | Account | password for a new SSH account | leave it empty |
| This account uses a key; it does not take a password | Account | password for a key account | - |
| This account uses an imported key; it does not take a password | Account | password for an imported key | - |
| An imported key's line belongs to its automation account: Octofleet never removes it | Account | removal switched on for an imported key | - |
| Permission denied: discovery:push | Account | changing or deleting an imported key, or turning on trust on first use, without `discovery:push` | ask an admin |
| Trust on first use is for SSH installation accounts | Account | not an SSH account | - |
| Only SSH accounts have keys | Account | **Rotate key** on another kind | - |
| This account uses an imported key: replace it with the automation account's new key | Account | **Rotate key** on an imported key | **Replace key** |
| Only an account with an imported key takes a replacement key | Account | **Replace key** on a generated key | **Rotate key** |
| from=: ... is not an IP address or network (e.g. 192.0.2.10 or 192.0.2.0/24) | Account | host name or typo in `from=` | addresses or networks only |
| from=: at most 32 addresses or networks | Account | too many entries | use networks |
| scope: ... is not an IP address, network, domain or OU (e.g. ...) | Account | invalid scope entry | [3.4](client-push-pitfalls.md#scope-formats-and-host-names) |
| scope: ... is not an OU (e.g. ou:OU=Servers,DC=example,DC=com) | Account | `ou:` without a valid DN | fix the DN |
| scope: at most 32 scope entries | Account | too many entries | use networks or domains |
| The private key cannot be used: ... | Account | imported key refused, reason below | - |
| not a private key in OpenSSH or PEM format | (reason) | wrong file (a public key?) | use the private key file |
| the key is protected by a passphrase: enter it | (reason) | passphrase missing | enter it |
| this key has no passphrase: leave it empty | (reason) | passphrase given for a plain key | leave it empty |
| the passphrase is wrong | (reason) | wrong passphrase | - |
| ECDSA curve ... is not supported (P-256, P-384, P-521) | (reason) | other curve | another key |
| RSA keys need at least 3072 bits (this one has ...) | (reason) | short RSA key | a longer or Ed25519 key |
| only Ed25519, ECDSA and RSA keys are supported (no DSA) | (reason) | DSA | another key |
| OCTOFLEET_DISCOVERY_KEY is required for discovery credentials | Account, Test | discovery key not set | [Step 1: the discovery key](operations.md#the-discovery-key) |
| ... must be a Fernet key | Account, Test | invalid discovery key | generate a Fernet key |
