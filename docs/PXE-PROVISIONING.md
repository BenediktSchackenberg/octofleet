# PXE provisioning

Install Windows or Ubuntu over the network on a known computer or a new virtual machine.

> [!NOTE]
> PXE provisioning is beta. Test it on a spare computer or VM first.

```mermaid
sequenceDiagram
  participant C as Computer
  participant D as DHCP server
  participant P as PXE host
  participant O as Octofleet
  participant N as NFS server
  C->>D: Address?
  D-->>C: Address, PXE host, boot file
  C->>P: TFTP: load iPXE
  C->>P: HTTP: boot script with the token of the job
  P->>O: Ask for the job
  O-->>C: Boot script for the platform and image
  C->>N: Ubuntu only: live system over NFS
  C->>O: Progress, then done
```

If there is no job for the computer, iPXE shows a menu: boot WinPE, local disk, iPXE shell or restart. After 10 seconds it boots from the local disk.

## Set up the PXE host

You need a Linux host with Docker Engine and its Compose plugin.

1. Fill in **Settings → Provisioning**. All fields are explained in [Provisioning configuration](PROVISIONING-CONFIGURATION.md).
2. Prepare the folders, mount the ISO files and put `ipxe.efi` and `undionly.kpxe` into the TFTP folder.
3. Select **Export PXE configuration** and save the file as `provisioning/pxe.env` in a checkout on the PXE host.
4. Start the service:

   ```bash
   ./provisioning/setup-pxe.sh
   ```

5. Point your DHCP server to the PXE host, see below.
6. Add the operating systems in **Provision → Provisioning → Images and boot server**.

| Service | Port | Purpose |
|---|---|---|
| TFTP | 69 UDP | iPXE |
| HTTP | 9080 TCP | Boot scripts, menu, images, requests to Octofleet |
| NFS | 2049 TCP | Live system of Ubuntu, on your NFS server |

### DHCP

Use `undionly.kpxe` for BIOS and `ipxe.efi` for UEFI. Example for ISC DHCP:

```
next-server 192.0.2.5;

if option arch = 00:07 {
    filename "ipxe.efi";
} else {
    filename "undionly.kpxe";
}
```

If you cannot change the DHCP server, enter a **ProxyDHCP network address** in the settings.

### NFS for Ubuntu

The live system of Ubuntu starts over NFS only. HTTP (`url=`) does not work.

```bash
sudo apt install nfs-kernel-server
sudo mkdir -p /mnt/ubuntu-24.04
sudo mount -o loop /path/to/ubuntu-24.04-live-server-amd64.iso /mnt/ubuntu-24.04

# "insecure" is required for PXE clients
echo '/mnt/ubuntu-24.04 *(ro,sync,no_subtree_check,insecure)' | sudo tee -a /etc/exports
sudo exportfs -ra
```

### ISO files on a network share

Mount the share in **Images and boot server → NFS Shares**, or by hand:

```bash
sudo mkdir -p /mnt/isos
echo '192.0.2.24:/export/isos /mnt/isos nfs defaults,_netdev 0 0' | sudo tee -a /etc/fstab
sudo mount -a
```

Then open **ISO Files**, select **Scan** and **Setup** for each ISO. This registers its images.

## Install a computer

1. Open **Provision → Provisioning** and select **New job**.
2. Choose **Known machine** and enter the MAC address, or **New virtual machine** and choose the Hyper-V or KVM host.
3. Choose the platform and the operating system.
4. Set the network and the options, then select **Create job**.
5. Select the eye button of the job to show its **protected boot URL**. Use this URL in the boot configuration of this computer, or enter it in the iPXE shell with `chain`.
6. Start the computer from the network.

The tab **Jobs** shows the progress. A MAC address can have only one active job.

| Platform | Value in the API |
|---|---|
| Hyper-V, generation 2 | `hyperv-gen2` |
| KVM | `kvm-libvirt` |
| VMware | `vmware` |
| Physical computer, UEFI or BIOS | `baremetal-uefi`, `baremetal-bios` |

### Create many jobs

```bash
for mac in 00:00:5E:00:53:01 00:00:5E:00:53:02; do
  curl -sX POST http://<server>:8080/api/v1/provisioning/tasks \
    -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
    -d "{\"mac_address\": \"$mac\", \"platform\": \"baremetal-uefi\", \"image_name\": \"ubuntu-24.04-server\"}"
done
```

Without `hostname`, the name is made from the MAC address. All fields are in the [API reference](api/provisioning.md#tasks).

## The boot token

Each job has its own token. Without it, a computer does not get its job, even if the MAC address matches.

- Keep boot URLs private, and use HTTPS for the PXE and API addresses.
- The token stops working when the job is done or has failed.
- The general `boot.ipxe` uses the token from the iPXE variable `provisioning-token`.
- Own Windows boot templates can use `${PROVISIONING_TOKEN}`.
- Own installation scripts send it as the header `X-Provisioning-Token`, see [Requests during an installation](api/provisioning.md#requests-during-an-installation).

## Ubuntu: sign in after the installation

The password of the local user `octofleet` is locked, and SSH accepts no passwords. For access, enter public keys in **Settings → Provisioning → Ubuntu SSH keys** before you create the job. Without keys, no SSH server is installed. Users with a key can use `sudo` without a password.

Computers that were installed with the old shared password keep it. Change it or lock the account there.

## Troubleshooting

| Problem | What to do |
|---|---|
| The computer gets no address or does not boot | Check `next-server` and the boot file on the DHCP server. |
| It shows the menu instead of installing | The token is missing or the job is closed. Use the protected boot URL. |
| *Configure Settings > Provisioning: ...* | Fill in the settings named in the message. |
| Ubuntu hangs at NFS | Add `insecure` to `/etc/exports` and run `sudo exportfs -ra`. |
| *casper* not found, or a kernel panic | The live system must come from NFS, not HTTP. Check the NFS server and export path. |
| *Active task already exists for MAC ...* | Delete the old job or wait for it. |
| *No platform templates.* | Create a template per platform with the [API](api/provisioning.md#images-and-templates). Examples are in `backend/schema-provisioning.sql`. |
| The page cannot load its data | The backend must run. Check `docker logs octofleet-inventory-api`. |
| WinPE problems | See the [provisioning folder](../provisioning/README.md#troubleshooting). |

## Permissions

| To do this | You need |
|---|---|
| See jobs | `nodes:read` |
| Create and delete jobs, show the boot URL | `nodes:write` |
| See images and settings | `settings:read` |
| Change images and settings, export the configuration | `settings:write` |

The menu entry **Provisioning** needs `services:read`.
