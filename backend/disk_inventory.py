"""Disk rules shared by the hardware overviews.

- Pseudo block devices are not disks: zram (compressed swap in RAM), loop (mounted images),
  ram disks. Older Linux agents report them, so the server leaves them out of every count.
- A Linux file system mounted several times (btrfs subvolumes, bind mounts) is one volume:
  sizes are counted once per device, not once per mount point.
- Disks of a virtual machine without a health status are "virtual": they have no SMART,
  their health belongs to the host's storage, and that is not an unknown/problem state.
- Windows partitions without a drive letter (EFI, System Reserved, recovery) are not volumes:
  a recovery partition is normally almost full, so they have their own rules (system_partition_issues).
"""
import re

_PSEUDO_DISK = re.compile(r"^(?:/dev/)?(?:zram|loop|ram)\d+$")


def is_pseudo_disk(disk: dict) -> bool:
    """True for zram/loop/ram devices, judged by device path or, without one, by the model."""
    device = (disk.get("deviceId") or "").strip()
    model = (disk.get("model") or "").strip()
    return bool(_PSEUDO_DISK.match(device) or (not device and _PSEUDO_DISK.match(model)))


def physical_disks(disks) -> list[dict]:
    """The real disks of one node's disk inventory (a dict with "physical"; anything else → [])."""
    if not isinstance(disks, dict):
        return []
    return [d for d in disks.get("physical") or [] if isinstance(d, dict) and not is_pseudo_disk(d)]


def distinct_volumes(volumes) -> list[dict]:
    """Volumes with each Linux device once (the first reported mount wins).

    Linux reports the device in volumeName (/dev/sda2, /dev/mapper/...); Windows reports a label
    there ("Windows", "data") and the drive letter, so Windows volumes stay one per letter."""
    seen, result = set(), []
    for vol in volumes or []:
        if not isinstance(vol, dict):
            continue
        name = vol.get("volumeName") or ""
        key = name if name.startswith("/dev/") else ("letter", vol.get("driveLetter"), name)
        if key in seen:
            continue
        seen.add(key)
        result.append(vol)
    return result


def health_state(status, is_virtual: bool) -> str:
    """healthy | warning | unhealthy | virtual | unknown for one disk."""
    s = (status or "").strip().lower()
    if s == "healthy":
        return "healthy"
    if s in ("warning", "degraded"):
        return "warning"
    if s in ("unhealthy", "failed"):
        return "unhealthy"
    return "virtual" if is_virtual else "unknown"


# WinRE updates (e.g. KB5034441) fail with 0x80070643 when the partition holding WinRE has less free
RECOVERY_MIN_FREE_MB = 250
# an EFI or System Reserved partition this full can fail firmware and boot manager updates
SYSTEM_PARTITION_FULL_PERCENT = 90
_PARTITION_NAMES = {"efi": "EFI system", "systemReserved": "System Reserved"}


def system_partition_issues(disks, bios=None) -> list[dict]:
    """Problems of one Windows node's system partitions and WinRE, as structured issues:
    kind efiMissing (a UEFI machine whose partition list has no EFI system partition: Windows boots
    from it, and boot manager, Secure Boot and firmware updates write to it), msrMissing / msrMultiple
    (the disk with the ESP has no or several Microsoft Reserved Partitions; only from agents whose list
    includes MSRs, systemPartitionsVersion >= 2), recoveryLow (the
    recovery partition WinRE is on - or any, when the agent could not tell where WinRE is - has less
    than RECOVERY_MIN_FREE_MB free), systemPartitionFull (EFI or System Reserved over
    SYSTEM_PARTITION_FULL_PERCENT used), winreDisabled."""
    if not isinstance(disks, dict):
        return []
    winre = disks.get("winre") if isinstance(disks.get("winre"), dict) else {}
    winre_known = winre.get("location") is not None
    issues = []
    parts = disks.get("systemPartitions")
    # Only when the agent sent a partition list (older agents send none) and the firmware is UEFI
    if isinstance(parts, list) and isinstance(bios, dict) and bios.get("isUefi") is True \
            and not any(isinstance(p, dict) and p.get("role") == "efi" for p in parts):
        issues.append({"kind": "efiMissing", "severity": "critical"})
    if isinstance(parts, list) and (disks.get("systemPartitionsVersion") or 1) >= 2:
        listed = [p for p in parts if isinstance(p, dict)]
        for disk in sorted({p.get("diskNumber") for p in listed if p.get("role") == "efi" and p.get("diskNumber") is not None}):
            msr = [p for p in listed if p.get("role") == "msr" and p.get("diskNumber") == disk]
            if not msr:
                issues.append({"kind": "msrMissing", "diskNumber": disk, "severity": "warning"})
            elif len(msr) > 1:
                issues.append({"kind": "msrMultiple", "diskNumber": disk, "count": len(msr), "severity": "info"})
    for part in disks.get("systemPartitions") or []:
        if not isinstance(part, dict):
            continue
        role, free, used = part.get("role"), part.get("freeMB"), part.get("usedPercent")
        if role == "recovery" and free is not None and free < RECOVERY_MIN_FREE_MB \
                and (part.get("holdsWinre") or (not winre_known and winre.get("enabled") is not False)):
            issues.append({"kind": "recoveryLow", "partition": role, "freeMB": round(free),
                           "severity": "warning"})
        elif role in ("efi", "systemReserved") and used is not None and used > SYSTEM_PARTITION_FULL_PERCENT:
            issues.append({"kind": "systemPartitionFull", "partition": role, "name": _PARTITION_NAMES[role], "usedPercent": round(used),
                           "freeMB": round(free) if free is not None else None, "severity": "warning"})
    if winre.get("enabled") is False:
        issues.append({"kind": "winreDisabled", "severity": "warning"})
    return issues
