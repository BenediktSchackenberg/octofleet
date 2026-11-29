import { redirect } from "next/navigation";
import { legacySecurityEventsUrl } from "@/lib/event-search";

/**
 * Security events are on the Events page now, together with the Windows event log and file audit.
 * Old links and bookmarks land there with the same filter (?tab=logon -> type logon, ?tab=file ->
 * file audit); a search or node filter in the old link is kept.
 */
export default async function SecurityEventsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) || "";
  const target = new URL(legacySecurityEventsUrl(one(params.tab) || null), "http://x");
  if (one(params.q)) target.searchParams.set("q", one(params.q));
  if (one(params.node)) target.searchParams.set("node", one(params.node));
  redirect(target.pathname + target.search);
}
