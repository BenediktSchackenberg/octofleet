/** The server writes a run's job_logs lines in English (backend: main.py start/retry, routers/jobs.py result,
 *  cancel and late results, job_upkeep.py timeout). The job page shows the known ones in the user's language,
 *  with their numbers and states; any other line is shown as the server wrote it. */

type Translate = (key: string, params?: Record<string, string | number>) => string;

interface KnownMessage {
  pattern: RegExp;
  key: (m: RegExpMatchArray) => string;
  params?: (m: RegExpMatchArray, t: Translate) => Record<string, string | number>;
}

const JOB_STATES = ["pending", "queued", "running", "success", "failed", "cancelled"];

const KNOWN: KnownMessage[] = [
  { pattern: /^Job execution started$/, key: () => "started" },
  { pattern: /^Job manually retried$/, key: () => "retried" },
  // exit_code=None: a result without an exit code
  { pattern: /^Job completed: exit_code=(-?\d+|None)$/, key: (m) => (m[1] === "None" ? "completedNoCode" : "completed"),
    params: (m) => ({ code: m[1] }) },
  { pattern: /^Cancelled after the agent received it\. The server cannot stop the agent; if it still sends a result, that result replaces this state\.$/,
    // the same text the page shows as the run's note: one translation for both
    key: () => "jobDetail.cancelledAtAgentNote" },
  { pattern: /^No result within the timeout \(agent restarted or stopped\?\) - marked failed (\d+) s after the start$/,
    key: () => "timedOut", params: (m) => ({ seconds: m[1] }) },
  { pattern: /^Result arrived after the run was cancelled; it replaces the cancelled state$/, key: () => "lateAfterCancel" },
  { pattern: /^Result arrived after the run was failed for its timeout; it replaces that state$/, key: () => "lateAfterTimeout" },
  { pattern: /^The agent asked to start the run, which is already (\w+): current agents skip it; an older agent runs it, and its result replaces this state$/,
    key: () => "startSkipped",
    params: (m, t) => ({ status: JOB_STATES.includes(m[1]) ? t(`jobsPage.status.${m[1]}`) : m[1] }) },
];

/** The line in the user's language, or null for a message the page does not know (shown as sent) */
export function translateJobLogMessage(message: string, t: Translate): string | null {
  const text = message.trim();
  for (const known of KNOWN) {
    const m = text.match(known.pattern);
    if (!m) continue;
    const key = known.key(m);
    // a key with a dot is a full key (a text the page already has); the others live under history.message
    return t(key.includes(".") ? key : `jobDetail.history.message.${key}`, known.params ? known.params(m, t) : undefined);
  }
  return null;
}
