/**
 * Label for a code the server sends (status, severity, reboot policy): translated from
 * `<group>.<code>` in the locale files; a code without a key is shown as sent.
 */
export function codeLabel(t: (key: string) => string, group: string, code: string | null | undefined): string {
  if (!code) return "";
  const key = `${group}.${code.toLowerCase()}`;
  const text = t(key);
  return text === key ? code : text;
}
