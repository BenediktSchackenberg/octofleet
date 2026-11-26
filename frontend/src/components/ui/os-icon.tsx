import { Monitor } from "lucide-react";
import { cn } from "@/lib/utils";

export type OsFamily = "windows" | "linux" | "other";

/** The OS family from an OS name ("Microsoft Windows Server 2025", "Ubuntu 24.04 LTS") or a fleet
 *  tree family ("Windows", "Linux") */
export function osFamily(name: string | null | undefined): OsFamily {
  const n = (name || "").toLowerCase();
  if (n.includes("windows")) return "windows";
  if (["linux", "ubuntu", "debian", "fedora", "centos", "rocky", "alma", "rhel", "red hat", "suse", "arch", "cachyos"]
    .some((d) => n.includes(d))) return "linux";
  return "other";
}

/** A small OS mark next to the OS or node name: the four Windows panes in the text colour (white in
 *  the dark theme, like Windows shows it), the penguin for Linux (an emoji, kept on purpose), a monitor
 *  for anything else. Decorative - the name is next to it. */
export function OsIcon({ os, className }: { os: string | null | undefined; className?: string }) {
  const family = osFamily(os);
  const cls = cn("inline-block size-4 shrink-0", className);
  if (family === "windows") {
    return (
      <svg viewBox="0 0 16 16" className={cls} aria-hidden="true" data-os="windows">
        <path fill="currentColor" d="M0 0h7.5v7.5H0zM8.5 0H16v7.5H8.5zM0 8.5h7.5V16H0zM8.5 8.5H16V16H8.5z" />
      </svg>
    );
  }
  if (family === "linux") {
    return <span className={cn(cls, "text-center leading-none")} aria-hidden="true" data-os="linux">🐧</span>; // i18n-ignore
  }
  return <Monitor className={cls} aria-hidden="true" data-os="other" />;
}
