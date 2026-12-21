"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";

const EVERY_MS = 30_000;

/**
 * Whether the Discovered list changed since it was loaded (an agent registered, a node was deleted, a new device):
 * a cheap fingerprint (GET /discovered/version) every 30 s while the page is visible and when the window gets the
 * focus - not the whole list. Coming back to the window with a change reloads at once; otherwise the page says
 * "The list changed" with Refresh. `loaded()` takes the current fingerprint as the base after a reload.
 */
export function useListVersion(reload: () => Promise<void>) {
  const base = useRef<string | null>(null);
  const [changed, setChanged] = useState(false);
  const current = async () => (await apiClient.richGet<{ version: string }>("/discovered/version", { showErrorToast: false })).data?.version ?? null;
  const loaded = useCallback(async () => {
    base.current = await current();
    setChanged(false);
  }, []);
  useEffect(() => {
    const check = async (focus: boolean) => {
      if (document.visibilityState !== "visible" || base.current === null) return;
      const now = await current();
      if (now === null || now === base.current) return;
      if (focus) await reload();
      else setChanged(true);
    };
    const timer = window.setInterval(() => void check(false), EVERY_MS);
    const onFocus = () => void check(true);
    window.addEventListener("focus", onFocus);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", onFocus); };
  }, [reload]);
  return { changed, loaded };
}
