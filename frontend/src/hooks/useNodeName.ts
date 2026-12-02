"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";

/** The hostname of a node given by UUID, agent ID or hostname (what the URL holds) - for page
 * titles and breadcrumbs, which should name the node, not show its ID. Falls back to the reference
 * until the node is loaded or when it cannot be. */
export function useNodeName(nodeRef: string): string {
  const [name, setName] = useState<{ ref: string; hostname: string } | null>(null);
  useEffect(() => {
    let active = true;
    apiClient.get<{ hostname?: string }>(`/nodes/${encodeURIComponent(nodeRef)}`, { showErrorToast: false })
      .then((d) => { if (active && d?.hostname) setName({ ref: nodeRef, hostname: d.hostname }); })
      .catch(() => {});
    return () => { active = false; };
  }, [nodeRef]);
  return name?.ref === nodeRef ? name.hostname : nodeRef;
}
