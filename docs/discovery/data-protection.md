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
