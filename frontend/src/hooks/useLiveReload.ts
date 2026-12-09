"use client";

import { useEffect, useState } from "react";

/** Two reasons within this time (focus and visibilitychange fire together) count once */
const SAME_RELOAD_MS = 1000;

/**
 * A counter for data an open page keeps current: it grows when the window or tab regains focus and every
 * `intervalMs` while the page is visible - never while it is hidden (no requests from a background tab).
 * Use it as a dependency of the effect that loads the data.
 */
export function useLiveReload(intervalMs = 60_000): number {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let last = Date.now();
    const reload = () => {
      if (document.visibilityState !== "visible" || Date.now() - last < SAME_RELOAD_MS) return;
      last = Date.now();
      setVersion((v) => v + 1);
    };
    const tick = () => { if (Date.now() - last >= intervalMs - SAME_RELOAD_MS) reload(); };
    const timer = setInterval(tick, intervalMs);
    window.addEventListener("focus", reload);
    document.addEventListener("visibilitychange", reload);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", reload);
      document.removeEventListener("visibilitychange", reload);
    };
  }, [intervalMs]);
  return version;
}
