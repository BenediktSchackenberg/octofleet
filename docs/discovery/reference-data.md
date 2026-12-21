# Reference data

[Discovery](README.md) › Reference data

**Settings → Discovery → Reference data** shows the downloaded data discovery uses, where it comes from and how old
it is, with a switch and **Sync now**. Each one ships as a snapshot inside the image, so discovery works without
internet access; the line says which is in use: *From the IEEE registry, synced 16.12.2026 09:42 (54,795 entries)*
or *Bundled snapshot of 16.12.2026 - the sync failed: timeout reaching https://standards-oui.ieee.org*.

**MAC vendors (IEEE OUI).** A MAC address's first 24, 28 or 36 bits name the organisation the IEEE assigned them to
(*Super Micro Computer, Inc.*, *VMware, Inc.*); the Discovered list shows it under the MAC and the classification
uses it as evidence. Source: the IEEE Registration Authority's public listings
(`https://standards-oui.ieee.org/oui/oui.csv`, `oui28/mam.csv`, `oui36/oui36.csv`), downloaded once a week
(about 4 MB) into the table `oui_vendors`; the image carries the MA-L listing of 16.12.2026
(`backend/data/oui-ma-l.tsv.gz`). Only the IEEE's public files are requested - nothing about the installation is
sent. A failed sync keeps the previous copy and says why (Status: *MAC vendor data (IEEE)*). Off: the switch, or
`OUI_SYNC=off` on the backend (installations without internet access). A *locally administered* MAC (the second
bit of the first octet: randomised Wi-Fi addresses of phones and laptops, KVM's `52:54:00`, containers) has no
vendor and says so.

**Operating system end of life (endoflife.date).** When each release of Ubuntu, Debian, RHEL, Rocky Linux,
AlmaLinux, CentOS, SLES, FreeBSD, Windows, Windows Server and macOS leaves standard support and, where there is one,
extended support (Ubuntu ESM, Debian ELTS, RHEL ELS). Source: the [endoflife.date](https://endoflife.date) API
(`https://endoflife.date/api/v1/products/<product>`, MIT-licensed, no documented rate limit), one request per product
a second apart, once a week, into the table `os_eol_releases`; the image carries a snapshot of 16.12.2026
(`backend/data/os-eol.json.gz`). Only product names are requested. Off: the switch, or `OS_EOL_SYNC=off`.

A row's operating system comes from its classification (an SSH banner rule names Ubuntu 16.04 or Debian 13) or from
the AD computer's `operatingSystem` and `operatingSystemVersion` (*Windows 10 Enterprise*, *10.0 (19045)* is Windows
10 22H2, Enterprise channel). The OS column then says, for example:

| Line | Colour | Meaning |
|---|---|---|
| *Ubuntu 24.04 (LTS) - supported until 2029-05* | none | standard support runs |
| *Debian 11 (Bullseye) - extended support only, until 2031-06* | amber | standard support is over; extended (paid or community) support still runs |
| *Ubuntu 16.04 (LTS) - unsupported since 2021-04* | red | standard and extended support are over; the date is the end of standard support |
| *FreeBSD - release not in the EOL data* | none | the product is known, the release is not (a banner without a release, a release the data lacks): add an admin date or a classification rule that names the release |

For Windows and Windows Server, endoflife.date's end of support is the end of security updates (paid Extended
Security Updates are not counted). **End-of-life dates set by an admin** (**Settings → Discovery → End-of-life dates**) replace the downloaded dates
of one product and release - for a support contract that runs longer, or a release the data does not know; the row
then says *(admin date)*. Override API: `GET /api/v1/discovery/eol-overrides`, `PUT` with
`{"product", "release", "eolFrom", "eoesFrom", "note"}`, `DELETE /{product}/{release}` (`discovery:read` /
`discovery:manage`, audited). Nodes with an agent do not use these dates yet.

**MACs of probe hits.** The probe has no MAC from the network; for a subnet the server is attached to, it reads
the MAC of each hit from the server's own neighbor table (`/proc/net/arp`, no extra traffic). In a container on a
bridge network (the default `docker compose` setup) that table only holds the container network, so probe hits
get no MAC there; with host networking they do. Neighbor reports and PXE registrations always carry the MAC.
