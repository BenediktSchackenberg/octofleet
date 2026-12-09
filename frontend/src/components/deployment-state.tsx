/** A deployment's or a node's deployment state as coloured text (docs/UI-STYLE.md: colour carries state):
 *  running blue, held or skipped amber, done green, failed red, the rest quiet */
export const DEPLOYMENT_STATE_TEXT: Record<string, string> = {
  pending: "text-muted-foreground",
  active: "text-blue-600 dark:text-blue-400",
  downloading: "text-blue-600 dark:text-blue-400",
  installing: "text-blue-600 dark:text-blue-400",
  paused: "text-amber-600 dark:text-amber-500",
  skipped: "text-amber-600 dark:text-amber-500",
  completed: "text-green-600 dark:text-green-500",
  success: "text-green-600 dark:text-green-500",
  failed: "text-red-600 dark:text-red-500",
  cancelled: "text-muted-foreground",
};
