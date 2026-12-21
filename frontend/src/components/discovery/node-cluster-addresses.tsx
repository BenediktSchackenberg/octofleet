"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";

type Address = { ip: string; id: string; name: string | null };

/**
 * A node header line: the failover cluster addresses this node holds now (it reports them as its own, as the node
 * with the cluster IP resource does) - "Also holds cluster address 10.0.0.25 (CLU-01)", the cluster name linked to
 * its Discovered row by UUID. Nothing without discovery:read or without such an address.
 */
export function NodeClusterAddresses({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const allowed = hasPermission("discovery:read");
  const [addresses, setAddresses] = useState<Address[]>([]);
  useEffect(() => {
    if (!allowed) return;
    let live = true;
    apiClient.get<{ addresses: Address[] }>(`/discovered/cluster-addresses?node=${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((data) => { if (live) setAddresses(data?.addresses ?? []); });
    return () => { live = false; };
  }, [allowed, nodeId]);
  if (addresses.length === 0) return null;
  return (
    <div className="text-sm text-muted-foreground" data-testid="node-cluster-addresses">
      {t("nodeDetail.clusterAddresses")}{" "}
      {addresses.map((address, index) => (
        <span key={`${address.id}-${address.ip}`}>{index > 0 && ", "}{address.ip} (
          <Link className="underline hover:text-foreground" href={`/discovered?row=${encodeURIComponent(address.id)}`}>
            {address.name ?? address.id}</Link>)</span>
      ))}
    </div>
  );
}
