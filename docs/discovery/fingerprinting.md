# Fingerprinting (active, opt-in)

[Discovery](README.md) › Fingerprinting (active, opt-in)

With it on, a probe run also asks each address on a list of ports (printers, BMCs, hypervisors, storage, web
pages) and reads what answers, without a login: devices without SSH show up too, with evidence for their kind.

## Quick start

1. **Settings → Discovery → Active subnet probe → Fingerprinting**: switch on **Fingerprint probed subnets**.
2. Optional: an SNMP account (read-only, the system group) for SNMP answers.
3. Tell your security team (the ports and the rate below), then queue a probe run as usual.

## Setup

Off by default. With **Fingerprint probed subnets** on (**Settings → Discovery → Active subnet probe →
Fingerprinting**), a probe run also asks every address of the subnet on a port list and reads what answers,
without a login. Every address with an open port is a hit, so printers, BMCs, switches and appliances without SSH
show up too. What is asked:

| Method | Port | What is read | When |
|---|---|---|---|
| Port check | the port list (default 9100, 631, 515, 443, 80, 445, 3389, 902, 8006, 2049/tcp) | open, closed or filtered (TCP connect, closed at once) | always |
| IPMI presence ping | 623/udp | an RMCP pong: a BMC, and whether it speaks IPMI | 623/udp in the list (default) |
| TLS certificate | 443/tcp | subject, issuer, SANs, expiry - the certificate is read, not trusted | 443 open, **Read the TLS certificate** on |
| Web page | 80, 443/tcp | one GET of `/`: the page title and the `Server` header; a redirect is not followed | 80 or 443 open, **GET / and /redfish/v1** on |
| Redfish | 443/tcp | one GET of `/redfish/v1` (the service root, readable without login): Vendor, Product, the OEM section's name | 443 open, same switch |
| SNMP | 161/udp | one GET of sysDescr, sysObjectID and sysName (the system group) | only with an SNMP account |

**What it never does:** log in, try a default or common password, follow a link, write anything (no SNMP SET, no
POST), or ask more than one request per method and address. UDP besides 623 and 161 is not supported (a UDP port
needs a protocol-specific probe).

**Rate.** Every connection attempt and packet of a run goes through one limit, **Connections per second** (default
50, across all addresses). A /24 with the default ports is about 2,800 attempts: about a minute.

**Firewalls and IDS.** To an intrusion detection system this is a port scan. Before switching it on, give your
security team: the source - the Octofleet server's address as the devices see it (in the default `docker compose`
setup the host's address; behind NAT the NAT address); the ports in the table and the port list; the subnets you
probe; and the rate. Keep fragile devices out - medical and OT equipment, old printers and anything that misbehaves on
a scan: probe only the subnets you mean, and add ignore rules for what slips in. This follows the passive/active split
of Microsoft Defender for Endpoint's device discovery (standard discovery is active, with exclusions) and ConfigMgr's
network discovery (SNMP device discovery with named read-only communities).

**SNMP account** (optional): a v2c community, or an SNMPv3 user with authentication (SHA-1 or SHA-256) and
optionally privacy (AES-128), with read access to the system group. Stored encrypted with
`OCTOFLEET_DISCOVERY_KEY`, never returned by the API or written to the audit log (only that one was set, and its
version). Without one, SNMP is not asked. Give it a read-only view of the system group only.

**Evidence and rules.** The answers are evidence for the [classification](classification.md): `open_port`
(`9100/tcp`, `623/udp`), `tls_subject` (the subject and the SANs), `tls_issuer`, `http_title`, `http_server`,
`redfish` (vendor and product, the OEM name), `snmp_descr`, `snmp_object_id`. Shipped rules cover printer ports
and pages (LaserJet, Brother, Kyocera, Ricoh, Lexmark, Xerox, Canon, Konica Minolta, Epson web pages and print
servers), BMCs (iLO, iDRAC, IMM/XCC, Supermicro, the IPMI ping, any Redfish root), hypervisors (ESXi port 902 and
its pages, Proxmox VE port 8006 and certificate), storage (DiskStation, QNAP, TrueNAS, ONTAP pages), network devices
(Cisco, Juniper, Aruba, MikroTik, FortiGate pages and SNMP descriptions, their enterprise OIDs), Windows (RDP and
SMB ports as weak hints, IIS, its SNMP description and OID). A sysName is shown, not used as evidence (it is a name).

**What a row and a run say.** A row lists the open ports and one line per method that answered (*HTTPS: iLO 5
(Server: HPE-iLO-Server/1.30)*, *Certificate: ...*, *IPMI: a BMC answered the presence ping*, *SNMP: ...*), and
one line per method that failed, with the reason. A run says how many addresses had open ports, per port; a method
that failed on every address it was tried on is the run's error under **Status** (*Fingerprinting: tls: failed on
all 12 addresses: handshake failed: ...*; *SNMP: failed on all 30 addresses: no answer on 161/udp*).

| Method | Message | Cause | Fix |
|---|---|---|---|
| SNMP | *no answer on 161/udp within 2 s (2 tries)* | no SNMP agent, a firewall, or a wrong v2c community (agents drop those silently) | check the community and the device's SNMP access list (it must allow the Octofleet server's address) |
| SNMP | *unknown user name* / *wrong digest (authentication password)* / *decryption error (privacy password)* | SNMPv3 account does not match the device | correct the user, the protocol (SHA-1 or SHA-256) or the passwords |
| SNMP | *the SNMP account cannot be decrypted with the configured OCTOFLEET_DISCOVERY_KEY* | the key changed | enter the account again |
| TLS certificate | *handshake failed: ...* | 443 is not TLS, or only old protocols | nothing; the other methods still count |
| Redfish | *HTTP 404* / *not a Redfish service root* | no Redfish on that device | nothing (shown as "none", not as a failure) |
| Web page | *timeout* / *ConnectError* | the port accepted the connection but the server does not answer HTTP | nothing |

Borrowed from: Nmap's service probes (one cheap probe per port, the answer's fields as evidence), runZero
(unauthenticated fingerprinting with TLS certificates and HTTP titles), Lansweeper (SNMP sysDescr and sysObjectID as
the device type), ConfigMgr network discovery (SNMP device discovery with read-only community names).

## Undo

- Switch **Fingerprint probed subnets** off: the next runs ask only SSH and WinRM again.
- Delete the SNMP account; remove it on the devices as well if it was made only for Octofleet.
