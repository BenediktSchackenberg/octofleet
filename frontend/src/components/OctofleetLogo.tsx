"use client";

import Image from "next/image";

/** The same mascot used by the web lockup and Windows application icons. */
export function OctofleetLogo({ size = 32, className = "" }: { size?: number; className?: string }) {
  return <Image src="/octofleet-mascot.svg" alt="Octofleet" width={size} height={size} unoptimized className={className} />; // i18n-ignore: product name
}
