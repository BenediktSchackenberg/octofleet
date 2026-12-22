/** The alert events the Alerts page and the notification bell name. The label is alertsPage.events.<value> */
export const EVENT_TYPES = [
  { value: 'node_offline', icon: '🔴' },
  { value: 'node_online', icon: '🟢' },
  { value: 'job_failed', icon: '❌' },
  { value: 'job_success', icon: '✅' },
  { value: 'disk_warning', icon: '💾' },
  { value: 'vulnerability_critical', icon: '🛡️' },
  { value: 'vulnerability_kev', icon: '🔥' },
  { value: 'vulnerability_scan_failed', icon: '⚠️' },
  { value: 'vulnerability_feed_stale', icon: '⏳' },
  { value: 'vulnerability_coverage_drop', icon: '📉' },
  { value: 'vulnerability_unknown_program', icon: '❓' },
  { value: 'remediation_fix_source_behind', icon: '⏸️' },
  { value: 'cluster_run_stopped', icon: '🛑' },
  { value: 'cluster_run_finished', icon: '🏁' },
  { value: 'cluster_run_waiting_for_confirmation', icon: '✋' },
  { value: 'discovery_certificate_expiring', icon: '🔐' },
  { value: 'discovery_method_failing', icon: '📡' },
  { value: 'discovery_new_device', icon: '🆕' },
  { value: 'client_push_host_key_waiting', icon: '🔑' },
  { value: 'client_push_host_key_expired', icon: '⌛' },
  { value: 'agent_lost', icon: '🛰️' },
];

/** The event's name in the user's language; an event this UI does not know yet as plain words, never as its raw key */
export const alertEventName = (t: (key: string) => string, type: string): string =>
  EVENT_TYPES.some((e) => e.value === type) ? t(`alertsPage.events.${type}`) : type.replaceAll("_", " ");
