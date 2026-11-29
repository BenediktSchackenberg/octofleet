/** One volume row of the node page's Hardware section. */
export interface VolumeRow {
  /** Windows: the drive with its label ("C: (Windows)"); Linux: the mount point ("/", "/boot") */
  label: string;
  usedPercent: number | null;
  freeGB: number | null;
  sizeGB: number | null;
  /** shown after the numbers: Linux the file system and device ("ext4 · /dev/sda2"), Windows the file system ("NTFS") */
  detail: string | null;
  /** Linux: further mount points of the same file system (btrfs subvolumes), "/home", "/var/log", ... */
  alsoMounted: string[];
}

/* eslint-disable @typescript-eslint/no-explicit-any -- the agents' volume JSON, read field by field */
/**
 * The volumes to show. Windows keeps "drive (label)". Linux labels a row with its mount point only: the
 * device (often a long LVM path) would not fit the label column and read as "/ (/dev/...)". Mount points
 * of one file system - btrfs subvolumes, the same device with the same size - are one row, labelled with
 * the shortest mount point; the others are listed after it.
 */
export function volumeRows(volumes: any[] | undefined, linux: boolean): VolumeRow[] {
  const sized = (volumes ?? []).filter((v) => v?.sizeGB > 0);
  if (!linux) {
    return sized.map((v) => ({
      label: `${v.driveLetter ?? ""}${v.volumeName ? ` (${v.volumeName})` : ""}`,
      usedPercent: v.usedPercent ?? null, freeGB: v.freeGB ?? null, sizeGB: v.sizeGB ?? null,
      detail: v.fileSystem || null, alsoMounted: [],
    }));
  }
  const byFs = new Map<string, any[]>();
  for (const v of sized) {
    const key = v.volumeName ? `${v.volumeName}|${v.sizeGB}` : `mount:${v.driveLetter}`;
    byFs.set(key, [...(byFs.get(key) ?? []), v]);
  }
  return [...byFs.values()].map((group) => {
    const mounts = group.map((v) => String(v.driveLetter ?? "")).sort((a, b) => a.length - b.length || a.localeCompare(b));
    const first = group.find((v) => String(v.driveLetter ?? "") === mounts[0]) ?? group[0];
    return {
      label: mounts[0],
      usedPercent: first.usedPercent ?? null, freeGB: first.freeGB ?? null, sizeGB: first.sizeGB ?? null,
      detail: [first.fileSystem, first.volumeName].filter(Boolean).join(" · ") || null,
      alsoMounted: mounts.slice(1),
    };
  });
}

/** The server's thresholds (backend/disk_inventory.py): WinRE updates need this much free space on the
 *  partition WinRE is on; an EFI or System Reserved partition over this use can fail firmware and boot
 *  manager updates. */
export const RECOVERY_MIN_FREE_MB = 250;
export const SYSTEM_PARTITION_FULL_PERCENT = 90;

/** A Windows partition without a drive letter: EFI, Microsoft Reserved (MSR), System Reserved or recovery
 *  (sizes in MB; an MSR has no file system, so no free space). */
export interface SystemPartitionRow {
  role: "efi" | "msr" | "systemReserved" | "recovery";
  diskNumber: number | null;
  sizeMB: number;
  freeMB: number | null;
  usedPercent: number | null;
  fileSystem: string | null;
  holdsWinre: boolean;
  /** recoveryLow: the WinRE partition has too little free space; full: EFI/System Reserved nearly full;
   *  msrMultiple: one of several MSRs on its disk */
  warning: "recoveryLow" | "full" | "msrMultiple" | null;
}

export interface WinreState {
  enabled: boolean | null;
  location: string | null;
  diskNumber: number | null;
  partitionNumber: number | null;
}

export function winreState(disks: any): WinreState | null {
  const w = disks?.winre;
  if (!w || typeof w !== "object") return null;
  return { enabled: typeof w.enabled === "boolean" ? w.enabled : null, location: w.location ?? null,
    diskNumber: w.diskNumber ?? null, partitionNumber: w.partitionNumber ?? null };
}

/** The system partitions with the same warnings the fleet Hardware page lists. */
export function systemPartitionRows(disks: any): SystemPartitionRow[] {
  const winre = winreState(disks);
  const winreKnown = winre?.location != null;
  const parts = ((disks?.systemPartitions ?? []) as any[]).filter((p) => p && ["efi", "msr", "systemReserved", "recovery"].includes(p.role));
  const msrOnDisk = (disk: unknown) => parts.filter((q) => q.role === "msr" && q.diskNumber === disk).length;
  return parts.map((p) => {
      const free: number | null = p.freeMB ?? null;
      const used: number | null = p.usedPercent ?? null;
      const recoveryLow = p.role === "recovery" && free != null && free < RECOVERY_MIN_FREE_MB
        && (p.holdsWinre || (!winreKnown && winre?.enabled !== false));
      const full = (p.role === "efi" || p.role === "systemReserved") && used != null && used > SYSTEM_PARTITION_FULL_PERCENT;
      const msrMultiple = p.role === "msr" && msrOnDisk(p.diskNumber) > 1
        && parts.find((q) => q.role === "msr" && q.diskNumber === p.diskNumber) === p;   // the note once, on the first
      return { role: p.role, diskNumber: p.diskNumber ?? null, sizeMB: p.sizeMB ?? 0, freeMB: free, usedPercent: used,
        fileSystem: p.fileSystem ?? null, holdsWinre: !!p.holdsWinre,
        warning: recoveryLow ? "recoveryLow" : full ? "full" : msrMultiple ? "msrMultiple" : null };
    });
}

/** Partitions a UEFI machine should have but does not (only from agents that list MSRs: version 2):
 *  the same rules as the fleet Hardware page (backend/disk_inventory.py). */
export function systemPartitionNotes(disks: any, bios: any): { kind: "efiMissing" | "msrMissing"; diskNumber?: number }[] {
  const parts = disks?.systemPartitions;
  if (!Array.isArray(parts) || bios?.isUefi !== true) return [];
  const notes: { kind: "efiMissing" | "msrMissing"; diskNumber?: number }[] = [];
  const efiDisks = Array.from(new Set(parts.filter((p: any) => p?.role === "efi").map((p: any) => p.diskNumber)));
  if (efiDisks.length === 0) notes.push({ kind: "efiMissing" });
  if ((disks?.systemPartitionsVersion ?? 1) >= 2)
    for (const disk of efiDisks)
      if (!parts.some((p: any) => p?.role === "msr" && p.diskNumber === disk)) notes.push({ kind: "msrMissing", diskNumber: disk as number });
  return notes;
}

/** The warning text of a partition row */
export function partitionWarningKey(warning: SystemPartitionRow["warning"]): string | null {
  return warning === "recoveryLow" ? "nodeDetail.partition.recoveryLow" : warning === "full" ? "nodeDetail.partition.full"
    : warning === "msrMultiple" ? "nodeDetail.partition.msrMultiple" : null;
}
