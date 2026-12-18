# Data protection (GDPR)

[Discovery](README.md) › Data protection (GDPR)

Discovery stores machine data, not personal data: host name, FQDN, OS, OU, AD object GUID,
`lastLogonTimestamp` / `pwdLastSet` (when the computer account logged on or changed its password,
not a user), and for neighbors and probes IP and MAC addresses. No user names, no logon history,
no group memberships. Account passwords are encrypted and never returned or logged; error
messages never contain the account name or the raw LDAP answer. A full AD scan removes computers
that left the source; ignored entries stay until deleted. Neighbor and probe entries are kept
until removed - if a machine can be assigned to one person (a personal laptop), its MAC and IP
address are personal data, so enable passive discovery only for groups that need it and document
it in your record of processing activities.
The end-of-life dates and the MAC vendor listings are public reference data; downloading them sends nothing about the
installation or its devices (only product names and the listing paths).
Fingerprinting stores what devices answer: page titles, server headers, certificate names, Redfish vendor and
product, and SNMP sysDescr/sysName. A certificate name or sysName can contain a person's name on a personal device;
fingerprint only subnets of infrastructure, keep client and guest networks out, and use ignore rules for anything
personal that slips in. Probe rows are kept until removed.
MAC addresses of personal devices (a laptop, a phone) can appear in neighbor reports and in the server's neighbor
table, and identify a person's device even when the MAC is randomised per network: they follow the same retention
and ignore rules as every row - ignore such devices, or limit passive discovery to server groups. The vendor lookup
happens locally; no MAC leaves the server.
The subnet probe also keeps each hit's SSH banner (the SSH software and its version) and its reverse DNS name.
A PTR name can name a person (`jdoe-laptop.example.com`); it comes from your own DNS, is shown only to users
with `nodes:read`, and follows the same retention and ignore rules as the row. Method status rows hold counts
and error reasons only, never device names, user names or secrets.

**Client push keys.** An account stores its key pair (the private key encrypted), its `from=` addresses and who
created or rotated it (audit log, without key material). A push job stores the target, its steps and whether
access was removed; its timeline (at most 200 steps, deleted with the job) holds our words, and the installer output
of its latest attempt is masked (token, passwords, keys, credentials) before it is stored. The log lines name the
account by its name, never a user name, password, key or token. The key line names the account's ID, no person. The setup commands create a technical user
(`octofleet-push`) on the targets, not a personal one.
