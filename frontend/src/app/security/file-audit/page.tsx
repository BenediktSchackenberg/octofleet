import { redirect } from "next/navigation";

/** File audit events are on the Events page now (source "File audit") */
export default function FileAuditPage() {
  redirect("/events?source=file");
}
