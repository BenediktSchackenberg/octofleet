# PXE service

This folder contains the service that installs Windows and Ubuntu over the network. To set it up and use it, start with these pages:

- [PXE provisioning](../docs/PXE-PROVISIONING.md): set up the host and install a computer
- [Provisioning configuration](../docs/PROVISIONING-CONFIGURATION.md): all settings

## Quick start

1. Fill in **Settings → Provisioning** and select **Export PXE configuration**.
2. Save the file as `pxe.env` in this folder.
3. Run `./setup-pxe.sh`.

## How a Windows installation runs

```mermaid
flowchart TB
  A[DHCP: address, boot server, boot file] --> B[TFTP: iPXE]
  B --> C[HTTP: boot.ipxe, then the script of the computer]
  C --> D[wimboot loads WinPE]
  D --> E[startnet.cmd: network, partitions]
  E --> F[Download install.wim, apply it with DISM]
  F --> G[Answer file, boot loader, restart]
```

`scripts/startnet.cmd` downloads `images/win2025/install.wim` and applies index 2, *Standard (Desktop)*. Change the script for another image.

> [!CAUTION]
> `deploypart.txt` deletes everything on disk 0.

## Files you provide

| File | Folder | Source |
|---|---|---|
| `wimboot` (2.9.0 is known to work) | `images/winpe/` | [wimboot](https://github.com/ipxe/wimboot/releases) |
| `boot.wim` | `images/winpe/` | `sources/boot.wim` of a Windows ISO |
| `install.wim`, about 7 GB | `images/win2025/` | `sources/install.wim` of a Windows ISO |
| `ipxe.efi` (UEFI), `undionly.kpxe` (BIOS) | `tftpboot/` | [iPXE](https://ipxe.org/download) |
| `curl.exe` | `scripts/` | [curl for Windows](https://curl.se/windows/) |
| VirtIO drivers, for KVM | `drivers/virtio/` | [VirtIO](https://fedorapeople.org/groups/virt/virtio-win/) |

These are the folders of a checkout. If you set other folders in **Settings → Provisioning**, put the files there.

| Also in this folder | Purpose |
|---|---|
| `boot/` | Boot script per computer, named by its MAC address |
| `scripts/startnet.cmd` | Installs Windows in WinPE |
| `scripts/deploypart.txt` | Partitions for UEFI: EFI 100 MB (`S:`), MSR 16 MB, Windows (`W:`) |
| `scripts/winpeshl.ini` | Starts `startnet.cmd` |

Save `startnet.cmd` with Windows line ends: `unix2dos startnet.cmd`.

## Platforms

| Platform | Works | Notes |
|---|---|---|
| Hyper-V, generation 2 | Yes | Secure Boot off, standard network adapter (not legacy), SCSI disk. Steps: [Hyper-V](docs/HYPERV-SETUP.md) (German) |
| Hyper-V, generation 1 | No | wimboot stops with *Bad CPIO magic*. Use generation 2. |
| KVM, libvirt | Yes | VirtIO disks need `vioscsi.inf`, `vioscsi.sys` and `vioscsi.cat` in the boot script. Steps: [KVM](docs/KVM-LIBVIRT-SETUP.md) (German) |
| Physical computers | Not tested | May need drivers for network and storage, for example Intel RST or RAID |

Example of a boot script for Hyper-V:

```ipxe
#!ipxe
kernel http://192.0.2.5:9080/images/winpe/wimboot index=1
initrd http://192.0.2.5:9080/scripts/winpeshl.ini      winpeshl.ini
initrd http://192.0.2.5:9080/scripts/startnet.cmd      startnet.cmd
initrd http://192.0.2.5:9080/scripts/deploypart.txt    deploypart.txt
initrd http://192.0.2.5:9080/scripts/curl.exe          curl.exe
initrd http://192.0.2.5:9080/images/winpe/boot.wim     boot.wim
boot
```

## Optional: own DHCP and Samba

The service does not assign addresses. In a test network without a DHCP server, dnsmasq can do it:

```conf
# /etc/dnsmasq.d/pxe.conf
dhcp-range=192.0.2.100,192.0.2.200,12h
dhcp-match=set:ipxe,175
dhcp-match=set:efi64,option:client-arch,7
dhcp-boot=tag:!ipxe,undionly.kpxe
dhcp-boot=tag:efi64,tag:!ipxe,ipxe.efi
dhcp-boot=tag:ipxe,http://192.0.2.5:9080/boot.ipxe
enable-tftp
tftp-root=/srv/tftp
```

Images can also come from a Samba share. The old protocol NT1 is insecure, so use such a share only in an isolated network.

```ini
[global]
name resolve order = bcast host
map to guest = Bad User
server min protocol = NT1

[images]
path = /path/to/provisioning/images
guest ok = yes
read only = yes
```

## Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| *Bad CPIO magic* | BIOS mode | Use UEFI (Hyper-V generation 2) |
| SMB takes 3 to 5 minutes | Samba waits for DNS | `name resolve order = bcast host` |
| curl or PowerShell is missing | WinPE is minimal | Load `curl.exe` in the boot script |
| DISM error 87 | Linux line ends | `unix2dos startnet.cmd` |
| 100 Mbit instead of 1 Gbit | Legacy network adapter | Use the standard network adapter |
| *Missing PXE_SERVER_URL* | WinPE has no configuration | Embed [`octofleet-config.cmd`](../docs/PROVISIONING-CONFIGURATION.md#own-winpe-images) |
