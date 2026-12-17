"use client";

import { Fragment, useState } from "react";
import { useI18n } from "@/lib/i18n-context";

/** aabbccddeeff -> aa:bb:cc:dd:ee:ff (both tables' notations end up the same) */
export const formatMac = (mac: string) => mac.match(/.{2}/g)?.join(":") ?? mac;

/**
 * An address that may break only after a ":" group: a full IPv6 address (up to 39 characters) is two lines of at
 * most 20 in the bounded column, never cut off. Without a ":" (IPv4) it stays on one line.
 */
export function Address({ value }: { value: string }) {
  const parts = value.split(":");
  return <span className="font-mono" data-testid="discovered-address">
    {parts.map((part, index) => <Fragment key={index}>{part}{index < parts.length - 1 && <>:<wbr /></>}</Fragment>)}</span>;
}

/**
 * The IP / MAC column of Fleet -> Discovered, bounded in width: the first IPv4 and the first IPv6 address of the row,
 * "+N more" for the others (all of them in the tooltip and, expanded, in the cell), then the MAC and its vendor.
 * The API lists every address of the row (its own first, compressed, each once).
 */
export function AddressCell({ addresses, mac, vendor }: { addresses: string[]; mac: string | null;
  vendor: { vendor?: string; local?: boolean } | null }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const v4 = addresses.filter((a) => !a.includes(":"));
  const v6 = addresses.filter((a) => a.includes(":"));
  const first = [v4[0], v6[0]].filter(Boolean) as string[];
  const shown = open ? addresses : first;
  const more = addresses.length - first.length;
  return (
    <div className="text-xs">
      {addresses.length === 0 && !mac && <span className="text-muted-foreground">-</span>}
      {shown.map((a) => <div key={a}><Address value={a} /></div>)}
      {more > 0 && <button type="button" className="text-muted-foreground underline hover:text-foreground" aria-expanded={open}
        title={addresses.join("\n")} data-testid="discovered-address-more" onClick={() => setOpen(!open)}>
        {open ? t("discovered.addressesFewer") : t("discovered.addressesMore", { n: more })}</button>}
      {mac && <div className="font-mono" data-testid="discovered-mac">{formatMac(mac)}</div>}
      {vendor && <div className="text-muted-foreground" data-testid="discovered-vendor">
        {vendor.local ? t("discovered.localMac") : vendor.vendor}</div>}
    </div>
  );
}
