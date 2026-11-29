import { cn } from "@/lib/utils";

/** className for a lucide icon in running text (titles, hints, status pills): inline, text-sized,
 *  with a little space before the text. In a Button or Badge use the icon without it - they lay out
 *  icons themselves. */
export const INLINE_ICON = "mr-1.5 inline size-4 align-text-bottom";

/** A small coloured dot for a state (connected, link up, …) where an emoji circle was used */
export function ColorDot({ className }: { className?: string }) {
  return <span aria-hidden="true" className={cn("inline-block size-2 shrink-0 rounded-full align-middle", className)} />;
}
