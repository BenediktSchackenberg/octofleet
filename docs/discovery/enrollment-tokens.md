# Enrollment tokens

[Discovery](README.md) › Enrollment tokens

An enrollment token lets a new agent register. Use it in install commands instead of the API key of the fleet.

## Create a token

1. Open **Settings → Enrollment tokens** and press **Create token**.
2. Enter a name. Optional: expiry, **Maximum uses** and a **Target group**. Agents join the group after their first inventory.
3. Copy the token. It is shown only once.

Two other places create a token for you:

| Where | Valid |
|---|---|
| **Add device** | One use, 1 hour |
| **Install agent** on a Windows device in **Fleet → Discovered** | One use, 24 hours. Named *Install on* and the device. |

## Use it

**Add device** shows the install commands for Windows and Linux. For the MSI, pass the token as a property:

```powershell
msiexec /i OctofleetAgent-v<version>.msi SERVER_URL=https://octofleet.example.com ENROLL_TOKEN=<token> /qn
```

`ENROLL_TOKEN` is not written to the MSI log. It needs an MSI of version 0.11.1 or later. For Group Policy, ConfigMgr and Intune, see [Deployment](../../installer/README.md#deployment).

## Revoke a token

Revoke it in the list of existing tokens. New agents can no longer register with it. Registered agents are not affected.

## Security

- The server stores only a SHA-256 hash of the token.
- The agent sends the token as `X-Enrollment-Token`, gets a secret for one use and fetches its configuration with it. Then it deletes both.
- The agent stores its own key encrypted (DPAPI) on Windows, or in a file only root can read on Linux.
