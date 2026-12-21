# Discovery

Discovery finds devices that have no agent yet and lists them in **Fleet → Without agent**; client push installs the Linux
agent on them. Every method starts switched off and is set up under **Settings → Discovery**.

| Method | Finds | Needs | Switch it on |
|---|---|---|---|
| [Passive neighbor discovery](neighbor.md) | devices in the agents' neighbor (ARP) tables | nothing | select groups |
| [Active subnet probe](subnet-probe.md) | addresses that answer on SSH or WinRM HTTPS | nothing | switch on, queue a subnet |
| [Active Directory](active-directory.md) | computer objects in AD | the discovery key, a read account, [LDAPS](ldaps.md) | add a source |
| [Client push](client-push.md) | - (installs the Linux agent on what was found) | the discovery key, an SSH account on the targets | switch on, add an account |

Each method's page starts with a quick start; troubleshooting and how to undo it are at its end.

## Reference

- [Enrollment tokens](enrollment-tokens.md): tokens for installing agents (Windows MSI, Linux one-liner)
- [Data protection (GDPR)](data-protection.md): what is stored, for how long, and GDPR
- [Operating discovery](operations.md): the discovery key (backup)
