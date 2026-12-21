# Client push: hands-on lab

[Discovery](README.md) › Client push: hands-on lab

A test target `srv-01.example.com` (`192.0.2.21`), a Linux VM you may break. Run the target commands as root on its
console. "Workstation" is your admin machine with OpenSSH. Octofleet's targets see it as `198.51.100.10`.

## Set up a test target

**(i) A dedicated push user with a generated key.** Create the account first (5.2, account A), then run its
**Commands for a target (as root)** on the target. Their shape, from `push_keys.setup_command`:

```sh
id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push
install -d -m 700 -o octofleet-push -g octofleet-push /home/octofleet-push/.ssh
echo 'from="198.51.100.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3Example octofleet-push-<account id>' >> /home/octofleet-push/.ssh/authorized_keys
chown octofleet-push: /home/octofleet-push/.ssh/authorized_keys && chmod 600 /home/octofleet-push/.ssh/authorized_keys
echo 'octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh' > /etc/sudoers.d/octofleet-push && chmod 440 /etc/sudoers.d/octofleet-push && visudo -cf /etc/sudoers.d/octofleet-push
```

Check:

```sh
ls -ld /home/octofleet-push/.ssh /home/octofleet-push/.ssh/authorized_keys   # drwx------ and -rw-------, owner octofleet-push
sudo -l -U octofleet-push                                                    # (root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh
```

**(ii) An existing automation account with its own key pair and passphrase.** On the workstation:

```sh
ssh-keygen -t ed25519 -N '<passphrase>' -f ./svc-automation-test -C svc-automation-test
scp ./svc-automation-test.pub root@srv-01.example.com:/tmp/svc-automation-test.pub
```

On the target, as root:

```sh
useradd --create-home --shell /bin/bash svc-automation-test
install -d -m 700 -o svc-automation-test -g svc-automation-test /home/svc-automation-test/.ssh
cat /tmp/svc-automation-test.pub >> /home/svc-automation-test/.ssh/authorized_keys
chown svc-automation-test: /home/svc-automation-test/.ssh/authorized_keys
chmod 600 /home/svc-automation-test/.ssh/authorized_keys
rm -f /tmp/svc-automation-test.pub
echo 'svc-automation-test ALL=(root) NOPASSWD: /home/svc-automation-test/octofleet-stage/install.sh' > /etc/sudoers.d/svc-automation-test
chmod 440 /etc/sudoers.d/svc-automation-test
visudo -cf /etc/sudoers.d/svc-automation-test
```

A real automation account usually has broader sudo rights; the line above is the narrowest that works for a push
(3.2). To limit the line to Octofleet's address as well, prefix it with `from="198.51.100.10" ` yourself:
Octofleet does not manage `from=` for an imported key.

## Create the accounts in Octofleet and run Test

1. Settings -> Discovery -> Client push: tick **Allow client push**.
2. **Account A** (generated key): **Add SSH account**, Name `Lab push`, User `octofleet-push`, Scope
   `srv-01.example.com, 192.0.2.21`, **Octofleet creates a key**, save. Copy its **Commands for a target** and run
   them on the target (5.1 (i)). Keep **Remove access after install** ticked.
3. **Account B** (imported key, needs `discovery:push`): **Add SSH account**, Name `Lab automation`, User
   `svc-automation-test`, Scope `srv-01.example.com, 192.0.2.21`, **Use an existing automation account's key**,
   choose the file `./svc-automation-test` (the private key, not `.pub`) with **or read the key file**, enter the
   passphrase, save. **Expected:** the account shows *Imported ssh-ed25519 key SHA256:... - the key itself is never
   shown.* Compare with `ssh-keygen -lf ./svc-automation-test.pub` on the workstation.
4. **Test against (host)** `srv-01.example.com`, **Test** on account A. **Expected:** *The target presented the
   host key SHA256:...*; approve it as in 3.5 (console command, typed value). Then *Connection succeeded*.
5. **from=**: if account A's line has no or a wrong `from=`, the Test offers *The target sees this server as
   198.51.100.10 - use it for from=?*; **Use it**, then replace the line on the target with the new **Key line**
   (step 7 of [section 2](client-push.md#first-push-on-linux-step-by-step)). Test again. **Expected:** *Connection succeeded -
   the target sees this server as 198.51.100.10 (matches from=)*.
6. **Test** on account B. **Expected:** *Connection succeeded* (the host key is pinned already).

## Test plan

Run the steps in this order; each needs the state the previous one left.

**Step 1: first push with approval.**

1. Trusted host keys: search `srv-01.example.com`, **Forget** the pin from 5.2 (so the push has to ask).
2. Fleet -> Discovered: search `srv-01`, **Install agent**, pick `Lab push`. Check the text *Installs the agent on
   srv-01.example.com as Lab push (octofleet-push).*, click **Install**. (Not listed: Client push -> Agent
   installations -> **Install on (host)** `srv-01.example.com` with `Lab push`.)
3. **Expected:** the row says *Host key needs approval* with the fingerprint; the bell shows *1 installations
   wait for a host key approval*, **Tasks** a *Host key approval* entry for `srv-01.example.com`; both open
   `/settings/discovery/push?approve=<job>` with the dialog open.
4. In the dialog type the console fingerprint with one character changed. **Expected:** *Does not match the
   fingerprint this server received - do not approve.*, **Approve** disabled.
5. Correct it. **Expected:** **Approve** enabled; after it the job runs: *Installing*, *Waiting for the agent*,
   *Installed*. The node appears under Nodes and the device leaves Discovered.

**Step 2: access removal.**

**Expected:** the job shows *Access removed: the key line is gone from the target*. On the target:

```sh
grep -c 'octofleet-push-' /home/octofleet-push/.ssh/authorized_keys   # 0
ls -l /home/octofleet-push/.ssh/authorized_keys                       # owner and mode unchanged
id octofleet-push && ls -l /etc/sudoers.d/octofleet-push              # user and sudoers file are still there
ls -ld /home/octofleet-push/octofleet-stage                           # No such file (staged files removed)
systemctl is-active octofleet-agent                                   # active
```

**Step 3: remove the agent from the console; the device reappears.**

1. Nodes -> `srv-01` -> **Remove node...** -> **Uninstall agent and delete node**, type the host name.
2. **Expected:** within a few minutes the node is gone; on the target `systemctl status octofleet-agent` says the
   unit could not be found and `ls /opt/octofleet-agent` fails. Fleet -> Discovered lists `srv-01` again, with the
   history *Installed ... - agent removed ... (node deleted)*.

**Step 4: known_hosts with a WRONG key.**

1. On the target, run account A's setup commands again (the key line was removed in step 2).
2. Trusted host keys: **Forget** the pin of `srv-01.example.com` (from step 1).
3. On the workstation, make a line with a key that is not the host's:

   ```sh
   ssh-keygen -t ed25519 -N '' -f ./wrong-hostkey -C wrong-hostkey
   printf 'srv-01.example.com %s\n' "$(cut -d' ' -f1,2 ./wrong-hostkey.pub)" > ./known_hosts.wrong
   cat ./known_hosts.wrong
   ```

4. Trusted host keys -> **Import known_hosts**: paste the line, **Import**. **Expected:** *Imported: 1 host keys,
   0 host CAs, 0 revoked; 0 already known, 0 lines skipped.*
5. Discovered: **Install agent** with `Lab push`, **Install**.
6. **Expected:** no approval is asked; the row says *Stopped: host key refused* with *The SSH host key of
   srv-01.example.com was refused: the host key does not match the imported known_hosts entry. Check the host
   before you push to it*; the primary button is **Check host keys** (link to Trusted host keys searched for the
   host); **Install with another account** is in **...**. Trusted host keys shows only the *Imported* entry for the
   host, no pin: nothing was trusted.

**Step 5: known_hosts with the right key (no click).**

1. On the workstation (or any host you trust), and compare with the console fingerprint:

   ```sh
   ssh-keyscan -t ed25519 srv-01.example.com 2>/dev/null > ./known_hosts.right
   ssh-keygen -lf ./known_hosts.right
   ```

2. Trusted host keys: **Forget** the wrong *Imported* entry (its fingerprint is the one of
   `ssh-keygen -lf ./wrong-hostkey.pub`). **Import known_hosts** with the content of `./known_hosts.right`.
3. Discovered: the row's primary button is now **Retry now** (a host key decision changed since the job stopped).
   Click it.
4. **Expected:** no dialog; *Installed*, then *Access removed: ...*. Trusted host keys shows the imported line and
   a pin for the host with source *Imported*.

**Step 6: the imported automation key, line unchanged.**

1. Remove the agent on the device, which also tests the goodbye. Copy `linux-agent/uninstall.sh` of your release to
   the target, then as root:

   ```sh
   chmod 700 ./uninstall.sh && ./uninstall.sh
   ```

   **Expected:** the node shows *Agent removed on the device ...*; the device is back in Discovered with that note.
2. On the target, before the push:

   ```sh
   sha256sum ~svc-automation-test/.ssh/authorized_keys | tee /root/authorized_keys.before
   ```

3. Discovered: **Install agent**, pick `Lab automation`, **Install**.
4. **Expected:** *Installed*, and **no** access line (no *Access removed*). Then:

   ```sh
   sha256sum ~svc-automation-test/.ssh/authorized_keys | diff - /root/authorized_keys.before && echo unchanged
   ```

   prints `unchanged`. The audit log has `discovery_credential.use` with `auth` `imported`.

**Lost agents** (optional, takes at least a day): set **Agent lost after** to 1 day, stop the agent
(`systemctl stop octofleet-agent`) and keep discovery seeing the device (a probe or neighbor row with its address
and name, or its MAC). **Expected:** after the day, *Agent lost: the device is on the network, its agent stopped
reporting* and the **Agent lost (1)** filter. Without fresh discovery evidence the node is only offline. Set the
value back to 3 afterwards.

## Audit log entries

**Audit** (`/audit`), filtered by action. Action names as written by the code:

| Step | Actions |
|---|---|
| Switch on | `client_push.settings` |
| Accounts | `discovery_credential.create`, `.import_key`, `.update` (scope, `from=`, removal, trust on first use), `.key` (rotate), `.replace_key`, `.previous_key_dismissed`, `.delete` |
| Test | `discovery_credential.test` (target, `ok`, the address the target saw) |
| Host key approved (dialog, known_hosts, CA, SSHFP, first use) | `client_push.trust_host_key` (with `via`) |
| Host key refused / expired | `client_push.host_key_refused`, `client_push.host_key_expired` |
| known_hosts, Forget, Revoke | `client_push.known_hosts_import`, `client_push.known_hosts_delete`, `client_push.forget_host_key`, `client_push.revoke_host_key` |
| Install / manual target / Retry | `client_push.queue`, `client_push.manual_target`, `client_push.retry_now` |
| Key used by a job | `discovery_credential.use` (account, job, target, `auth`; never the key) |
| Agent registered with the job's token | `enrollment_token.consume` |
| Uninstall agent and delete node | `node.uninstall_requested`, `node.uninstall_confirmed`, `node.uninstalled`, `node.deleted` (or `node.uninstall_failed`, `node.uninstall_cancelled`) |
| Uninstall on the device | `node.agent_removed`; a later install: `node.reinstalled` |
| Lost-agent setting | `discovery.agent_presence` |

Not in the audit log: the access removal after install (its result is on the job) and the expiry reminders (events
only).

## Revert

In this order:

1. **Agent and node.** Nodes -> `srv-01` -> **Remove node...** -> **Uninstall agent and delete node**. Wait until
   the node is gone. If the agent never confirms (host offline), the node can be deleted anyway after the waiting
   period (`NODE_REMOVAL_FORCE_DELETE_HOURS`, default 24).
2. **Installation accounts.** Settings -> Discovery -> Client push -> Installation accounts: delete `Lab push` and
   `Lab automation` (the trash icon; the imported one needs `discovery:push`). This deletes the stored keys and the
   passphrase. Past jobs stay, without an account.
3. **Host keys.** Trusted host keys: search `srv-01.example.com`, choose all rows (pins and imported lines), **Forget**.
   If you revoked a key during the tests, search its fingerprint and **Forget** the *Revoked* entry (hosts `*`).
4. **Target accounts and sudoers** (as root on the target):

   ```sh
   userdel -r octofleet-push
   userdel -r svc-automation-test
   rm -f /etc/sudoers.d/octofleet-push /etc/sudoers.d/svc-automation-test
   rm -f /root/authorized_keys.before ./uninstall.sh
   ```

5. **Workstation files:**

   ```sh
   rm -f ./svc-automation-test ./svc-automation-test.pub ./wrong-hostkey ./wrong-hostkey.pub ./known_hosts.wrong ./known_hosts.right ./known_hosts.import
   ```

6. **Octofleet, optional:** untick **Allow client push** if it was off before; **Ignore** the lab row in Discovered.
7. **Verify** on the target:

   ```sh
   grep -rn 'octofleet-\|svc-automation-test' /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys 2>/dev/null   # no output
   ls /etc/sudoers.d/ | grep -E 'octofleet-push|svc-automation-test'                                               # no output
   id octofleet-push; id svc-automation-test                                                                       # no such user
   systemctl status octofleet-agent                                                                                # Unit octofleet-agent.service could not be found.
   ls -ld /opt/octofleet-agent /var/log/octofleet-agent /etc/systemd/system/octofleet-agent.service /etc/logrotate.d/octofleet-agent   # No such file or directory
   ```

   And in Octofleet: no lab account under Installation accounts (no stored key), Trusted host keys searched for
   `srv-01.example.com` says *No host key matches.*, no `srv-01` node. The audit log entries and the finished
   jobs stay by design (Settings -> Retention deletes finished installations after 365 days).
