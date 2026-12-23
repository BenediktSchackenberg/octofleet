# Provisioning configuration

**Settings → Provisioning** holds the addresses and folders for [PXE provisioning](PXE-PROVISIONING.md). Reading needs `settings:read`; saving and exporting need `settings:write`.

## Apply a configuration

1. Enter the addresses and folders and select **Save**. New boot scripts and jobs use them at once.
2. Create the folders and mount the ISO files. If the backend and the PXE service run on different hosts, both need the same storage at the same paths.
3. Select **Export PXE configuration** and save the file as `provisioning/pxe.env` in a checkout on the PXE host.
4. Put `ipxe.efi` and `undionly.kpxe` into the TFTP folder. The image does not contain them.
5. Start the service:

   ```bash
   ./provisioning/setup-pxe.sh

   # the same, from the folder provisioning/
   docker compose --env-file pxe.env up -d --build --force-recreate
   ```

Saving moves no files, installs no tools and creates no NFS exports. ISO files must be mounted before the container starts. After you mount another one, run step 5 again.

### Own WinPE images

For images that use the supplied `.cmd` scripts:

1. Select **Export WinPE configuration**.
2. Put `octofleet-config.cmd` next to `startnet.cmd` in the image, normally `X:\Windows\System32`.
3. Rebuild the image. Repeat this after each change of the settings.

The scripts stop before the installation if an address or share is missing. DNS and domain come from the answer file of the job.

### After you change an address

- Boot scripts and answer files that already exist keep the old address. Create them again.
- Images and own templates may contain fixed addresses. Replace them with `${PXE_SERVER}` or `${API_SERVER}`.

## Settings

Until you save for the first time, environment variables of the backend provide the values. After that, the saved values win, even empty ones.

### Server and network

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| **PXE base URL** | `PXE_SERVER_URL` | - | Address the new computers reach, with port. A base path needs a proxy that removes it. |
| **Public API base URL** | `API_SERVER` | - | Address for agents and installation feedback, without `/api/v1` |
| **API address for the PXE container** | `OCTOFLEET_API` | Public address | An internal address. HTTPS needs a trusted certificate. |
| **Default DNS servers** | `PROVISIONING_DNS_SERVERS` | - | At most 6 addresses, separated by commas. A job can set its own; an empty list there means none. |
| **HTTP port of the PXE container** | `PXE_HTTP_PORT` | `9080` | |
| **PXE network interface** | `PXE_INTERFACE` | All | For example `eth0` |
| **ProxyDHCP network address** | `PXE_PROXY_DHCP_SUBNET` | Off | An IPv4 network such as `192.0.2.0`. Empty: set the boot server in your DHCP. |

### Ubuntu and NFS

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| **NFS server** | `NFS_SERVER` | - | Server that exports the live system, without a port |
| **NFS export path** | `NFS_EXPORT_PATH` | `/mnt/ubuntu-{version}` | `{version}` becomes the version, for example `/mnt/ubuntu-24.04` |
| **Ubuntu SSH keys** | - | - | At most 10 public keys, one per line |

### Windows shares and virtual machines

| Setting | Variable | Default |
|---|---|---|
| **SMB share for images** | `PROVISIONING_SMB_IMAGES_SHARE` | - |
| **SMB installation share** | `PROVISIONING_SMB_INSTALL_SHARE` | - |
| **Hyper-V storage path** | `PROVISIONING_HYPERV_STORAGE_PATH` | `D:\Hyper-V\Virtual Hard Disks` |
| **KVM storage path** | `PROVISIONING_KVM_STORAGE_PATH` | `/var/lib/libvirt/images` |

The shares are optional and only for the supplied Windows scripts. Octofleet does not create them and stores no passwords for them. `storage_path` of a job wins over the storage path. Hyper-V accepts drive and UNC paths.

### Folders and tools

| Setting | Variable | Default |
|---|---|---|
| **ISO folder** | `PROVISIONING_ISO_PATH` | `/mnt/isos` |
| **Image folder** | `PROVISIONING_IMAGES_PATH` | `/srv/images` |
| **Answer files** | `PROVISIONING_ANSWERS_PATH` | `/srv/answers` |
| **Device boot scripts** | `PROVISIONING_BOOT_PATH` | `/srv/boot` |
| **Driver folder** | `PROVISIONING_DRIVERS_PATH` | `/srv/drivers` |
| **Installation scripts** | `PROVISIONING_SCRIPTS_PATH` | `/srv/scripts` |
| **TFTP folder** | `TFTP_ROOT` | `/tftpboot` |
| **Windows installation source** | `PROVISIONING_WINDOWS_INSTALL_PATH` | `/srv/wininstall` |
| **Base for ISO mounts** | `PROVISIONING_MOUNT_BASE` | `/mnt` |
| **ISO manager script** | `ISO_MANAGER_SCRIPT` | `/opt/octofleet/scripts/iso-manager.sh` |

- Use absolute Linux paths without spaces or special characters.
- Ubuntu ISO files are mounted at `<base>/ubuntu-<version>`, Windows at `<base>/winiso`, VirtIO at `<base>/virtio`.
- The ISO manager runs on the backend host. Install the script there and give it the `sudo` rights it needs.
- The addresses `/images/` and `/drivers/` stay the same when you move the folders.

### Older variable names

| Variable | Also accepted |
|---|---|
| `PXE_SERVER_URL` | `PXE_SERVER`, or `PXE_SERVER_IP` with `PXE_HTTP_PORT` |
| `API_SERVER` | `OCTOFLEET_INVENTORY_URL`, `OCTOFLEET_API_URL` |
| `PROVISIONING_ISO_PATH` | `ISO_PATH` |

## The exported file

`pxe.env` contains no API keys or passwords. You can also use it to give a new backend its first values.

- The Compose file mounts each folder at the same path in the container. If your installation used relative mounts such as `./images:/srv/images`, enter the real path of the host and make it available to the backend too. Keep a copy of the old configuration.
- `generate-boot.sh`, `setup-grub-pxe.sh` and `test-pxe.sh` read `provisioning/pxe.env`. `PXE_CONFIG_FILE` selects another file. Use only files that an administrator exported, because the scripts run their content.
- Start the image with `--check` to create all files and test nginx and dnsmasq without starting them. This does not replace a test with a real computer.

## Troubleshooting

| Problem | Cause |
|---|---|
| Saving is refused | A field is not valid: unknown protocol, wrong port, user or password in an address, `..` in a path, or special characters |
| *Configure Settings > Provisioning: ...* (503) | A required setting is empty. The job does not start until you fill it in. |
| *Export PXE configuration from Settings > Provisioning and save it as ...* | `pxe.env` is missing in the folder `provisioning/`. |

The settings are stored in the table `system_settings`, key `provisioning`, with the user who changed them. Requests are in the [API reference](api/provisioning.md#settings).
