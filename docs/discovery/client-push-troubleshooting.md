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
