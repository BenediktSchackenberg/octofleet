/** The alert events the Alerts page and the notification bell name. The label is alertsPage.events.<value> */
export const ALERT_EVENTS = [
  'node_offline',
  'node_online',
  'job_failed',
  'job_success',
  'disk_warning',
  'vulnerability_critical',
  'vulnerability_kev',
  'vulnerability_scan_failed',
  'vulnerability_feed_stale',
  'vulnerability_coverage_drop',
  'vulnerability_unknown_program',
  'remediation_fix_source_behind',
  'cluster_run_stopped',
  'cluster_run_finished',
  'cluster_run_waiting_for_confirmation',
  'discovery_certificate_expiring',
  'discovery_method_failing',
  'discovery_new_device',
  'client_push_host_key_waiting',
  'client_push_host_key_expired',
  'agent_lost',
];

/** The event's name in the user's language; an event this UI does not know yet as plain words, never as its raw key */
export const alertEventName = (t: (key: string) => string, type: string): string =>
  ALERT_EVENTS.includes(type) ? t(`alertsPage.events.${type}`) : type.replaceAll("_", " ");
