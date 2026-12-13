"use client";

import { motion } from "framer-motion";
import { usePathname } from "next/navigation";

/**
 * A new page fades in, keyed by path. No exit animation on purpose: the App Router hands the new page to every
 * rendered copy of `children`, so an exiting container (AnimatePresence mode="wait") rendered the new page once in
 * the old page's container and mounted it again 0.2 s later in its own - effects and dialogs ran twice (the
 * maintenance window form opened, closed and opened again).
 */
export function PageTransition({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <motion.div
      key={pathname}
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2, ease: "easeOut" }}
    >
      {children}
    </motion.div>
  );
}
