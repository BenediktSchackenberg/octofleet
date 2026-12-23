# Process auditing on Windows

Without this setting, processes that live less than a second appear without their command line and path. If Windows audits process creation, the agent reads them from Security event 4688 instead.

The setting is optional. It is part of Microsoft's security baselines and the CIS benchmarks.

> [!WARNING]
> Command lines can contain passwords. With this setting, Windows also writes them to the Security log. Administrators and members of *Event Log Readers* can read it.

## Turn it on

Use a Group Policy, or the same settings in Intune or ConfigMgr. A setting made by hand with `auditpol` is overwritten by a domain policy.

Under **Computer Configuration → Policies**:

| Setting | Value |
|---|---|
| Windows Settings → Security Settings → Advanced Audit Policy Configuration → Audit Policies → Detailed Tracking → **Audit Process Creation** | **Success** |
| Administrative Templates → System → Audit Process Creation → **Include command line in process creation events** | **Enabled** |
| Administrative Templates → Windows Components → Event Log Service → Security → **Specify the maximum log file size (KB)** | **Enabled**, at least **196608** (192 MB) |

- **Do not use the basic policy** *Audit process tracking* under Local Policies. It creates many other events, and Microsoft advises against mixing both kinds.
- **The log needs the larger size.** Each process adds an entry, about 6,000 a day on a test server with a database. The default of 20 MB would remove older entries sooner. The new size applies after a restart of Windows.
- **Use the size setting named above.** The older one under *Security Settings → Event Log* had no effect on Windows Server 2025.

## Check it

1. Run `gpupdate /force` on the node.
2. Restart the agent, or wait up to an hour.
3. Open the **Security** tab of the node, section **Process auditing**. It shows both settings and the source in use.

On the node:

| Command | Shows |
|---|---|
| `gpresult /scope computer /r` | The applied policies |
| `auditpol /get /subcategory:"{0CCE922B-69AE-11D9-BED3-505054503030}"` | The audit setting, in every Windows language |

The size of the log is in **Event Viewer → Windows Logs → Security → Properties**.

If you remove the policy, the agent goes back to the process trace within an hour.
