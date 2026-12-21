# Enrollment tokens

[Discovery](README.md) › Enrollment tokens

**Settings → Enrollment tokens** creates a named token with an optional expiry, maximum use
count and static target group. The raw token appears only in the creation response; the database
stores its SHA-256 digest. Revoking it stops new registrations. The Add Device dialog can create
a one-use token valid for one hour; **Install agent** on a Windows row of Fleet → Discovered one valid for 24
hours, named *Install on <device>*. The token replaces the fleet API key in the Windows and Linux
installation commands. Agents register with `X-Enrollment-Token`, receive a one-time registration
secret, fetch their configuration and then discard both secrets. Their agent key is protected by
DPAPI on Windows or a root-only config file on Linux. An optional target group is assigned after
the first inventory push.

The MSI accepts `SERVER_URL=https://octofleet.example.com ENROLL_TOKEN=...`. `ENROLL_TOKEN` is a
secure, hidden MSI property; it and its deferred custom action data are omitted from MSI logs.
Windows client push requires a newly built MSI (v0.11.1 or later). Existing v0.11.0 packages do
not understand this property.
