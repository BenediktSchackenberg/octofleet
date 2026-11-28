/** One network adapter as the node page's Network tab shows it. */
export interface AdapterRow {
  name: string;
  status: string | null;
  connected: boolean;
  mac: string | null;
  speedMbps: number | null;
  mtu: number | null;
  ips: string[];
  gateways: string[];
  dns: string[];
  /** null when the agent does not report it (Linux) */
  dhcp: boolean | null;
}

/* eslint-disable @typescript-eslint/no-explicit-any -- agent JSON in two formats, read field by field */
type Nics = { adapters?: any[]; configurations?: Record<string, any> };

/**
 * The adapters for the Network tab: the hardware section's NICs (Windows: adapters plus their IP
 * configuration by device id) when there are any, otherwise the network section's adapters
 * (NetworkCollector format - the server turns the Linux agent's interfaces into the same format).
 */
export function adapterRows(nics: Nics | undefined, networkAdapters: any[] | undefined): AdapterRow[] {
  if ((nics?.adapters?.length ?? 0) > 0) {
    return nics!.adapters!.map((nic) => {
      const config = nics!.configurations?.[nic.deviceId] || {};
      return {
        name: nic.name ?? "",
        status: nic.connectionStatus ?? null,
        connected: nic.connectionStatus === "Connected",
        mac: nic.macAddress ?? null,
        speedMbps: nic.speedMbps ?? null,
        mtu: null,
        ips: config.ipAddresses ?? [],
        gateways: config.gateways ?? [],
        dns: config.dnsServers ?? [],
        dhcp: typeof config.dhcpEnabled === "boolean" ? config.dhcpEnabled : null,
      };
    });
  }
  return (networkAdapters ?? []).map((a) => ({
    name: a.name ?? "",
    status: a.status ?? null,
    connected: a.status === "Up",
    mac: a.macAddress ?? null,
    speedMbps: a.speedMbps ?? null,
    mtu: a.mtu ?? null,
    ips: [
      ...(a.ipv4Addresses ?? []).map((ip: any) => (ip.prefixLength != null ? `${ip.address}/${ip.prefixLength}` : ip.address)),
      ...(a.ipv6Addresses ?? []),
    ],
    gateways: a.gateways ?? [],
    dns: a.dnsServers ?? [],
    dhcp: typeof a.dhcpEnabled === "boolean" ? a.dhcpEnabled : null,
  }));
}
