/**
 * One live connection (server-sent events) for all of this site's tabs in a browser, instead of one per tab.
 *
 * Why: over HTTP/1.1 a browser opens at most 6 connections to one host and port. Every open tab held its own live
 * stream for good, so with 6 tabs on the API all 6 were taken and every other request of every tab - a page's data,
 * a save - waited until a stream ended (pages stayed "Loading"). Now one visible tab leads: it holds the stream and
 * passes each message to the other tabs (BroadcastChannel). The lead is a lease in localStorage that the leader renews
 * (Web Locks would be simpler, but need a secure context - a default install is plain http on port 3000). A hidden
 * tab never holds a stream: it gives up the lead and another visible tab takes it over; with no tab visible, no
 * stream is open. After an error the leader retries after RETRY_MS. HTTP/2 behind a reverse proxy lifts the limit as
 * well (docs/configuration/reverse-proxy.md, Reverse Proxy); this keeps a plain install working.
 *
 * Messages stay in this browser (same origin); the lease holds a random tab id, nothing about the user. Where
 * localStorage cannot be used (blocked storage), each tab keeps its own stream as before.
 */

const LEASE_MS = 6_000;
const RENEW_MS = 2_000;
const RETRY_MS = 30_000;

type Lease = { id: string; until: number };

/**
 * Receive the messages of `url` (an EventSource URL) under `name`, shared with the other tabs that subscribe the
 * same name. Returns the unsubscribe function (closes the stream when this tab held it).
 */
export function subscribeSharedStream(name: string, url: string, onMessage: (data: string) => void): () => void {
  const key = `octofleet-stream:${name}`;
  const id = Math.random().toString(36).slice(2) + Date.now().toString(36);
  const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(key);
  let source: EventSource | null = null;
  let retry: ReturnType<typeof setTimeout> | null = null;
  let stopped = false;

  const read = (): Lease | null | undefined => {
    try {
      return JSON.parse(localStorage.getItem(key) ?? "null") as Lease | null;
    } catch {
      return undefined; // storage blocked: no sharing
    }
  };
  const write = (lease: Lease | null) => {
    try {
      if (lease) localStorage.setItem(key, JSON.stringify(lease));
      else localStorage.removeItem(key);
    } catch { /* storage blocked: this tab keeps its own stream */ }
  };

  const open = () => {
    if (source || retry || stopped) return;
    const stream = new EventSource(url);
    source = stream;
    stream.onmessage = (event) => {
      onMessage(event.data);
      channel?.postMessage(event.data);
    };
    stream.onerror = () => {
      stream.close();
      if (source !== stream) return;
      source = null;
      retry = setTimeout(() => { retry = null; decide(); }, RETRY_MS);
    };
  };
  const close = () => {
    source?.close();
    source = null;
    if (retry) clearTimeout(retry);
    retry = null;
  };
  const release = () => {
    if (read()?.id === id) write(null);
    close();
  };

  // runs every RENEW_MS, on visibility changes and when another tab gives up the lead
  const decide = () => {
    if (stopped) return;
    if (document.visibilityState !== "visible") return release();
    const lease = read();
    if (lease === undefined) return open();
    if (!lease || lease.until <= Date.now() || lease.id === id) write({ id, until: Date.now() + LEASE_MS });
    // two tabs that wrote at once: the last writer leads, the other closes at its next turn
    if (read()?.id === id) open();
    else close();
  };

  const onStorage = (event: StorageEvent) => {
    if (event.key === key && event.newValue === null) decide();
  };
  channel?.addEventListener("message", (event: MessageEvent<string>) => {
    if (!source) onMessage(event.data);
  });
  const timer = setInterval(decide, RENEW_MS);
  document.addEventListener("visibilitychange", decide);
  window.addEventListener("storage", onStorage);
  window.addEventListener("pagehide", release);
  decide();

  return () => {
    stopped = true;
    clearInterval(timer);
    document.removeEventListener("visibilitychange", decide);
    window.removeEventListener("storage", onStorage);
    window.removeEventListener("pagehide", release);
    release();
    channel?.close();
  };
}
