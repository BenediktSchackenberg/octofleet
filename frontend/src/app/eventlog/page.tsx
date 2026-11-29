import { redirect } from "next/navigation";

/** The Windows event log is on the Events page now (source "Windows event log") */
export default function EventlogPage() {
  redirect("/events?source=eventlog");
}
