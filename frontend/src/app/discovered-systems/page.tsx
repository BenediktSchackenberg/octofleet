import { redirect } from "next/navigation";

/**
 * The PXE registry (Discovered systems) is part of Fleet -> Discovered now: its rows are the source "PXE", with their
 * provisioning state. Old links and bookmarks land on that filter.
 */
export default function DiscoveredSystemsPage() {
  redirect("/discovered?source=pxe");
}
