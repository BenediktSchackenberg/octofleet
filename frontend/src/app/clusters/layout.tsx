import { ClustersGate } from "@/components/clusters-gate";

/** Fleet -> Clusters and every cluster's page: hidden when Settings -> Failover clusters is Off */
export default function ClustersLayout({ children }: { children: React.ReactNode }) {
  return <ClustersGate>{children}</ClustersGate>;
}
