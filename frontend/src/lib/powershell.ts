/**
 * PowerShell's -EncodedCommand, made readable: the script is Base64 of UTF-16LE text (no encryption),
 * so job command lines and process command lines can be shown decoded. Decoding only - nothing is run.
 * Never throws: null when there is no encoded command or it is not valid text.
 */

// Base64 of at most ~150,000 script characters; longer values are not decoded in the browser
const MAX_ENCODED = 400_000;

/** The command line's tokens: split at white space, a double-quoted part is one token (quotes removed) */
export function commandTokens(commandLine: string): string[] {
  const tokens: string[] = [];
  const re = /"([^"]*)"|(\S+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(commandLine)) !== null) tokens.push(m[1] ?? m[2]);
  return tokens;
}

/** -EncodedCommand and what PowerShell accepts for it: -e, -ec, and every prefix from -en (not -ex:
 *  that is -ExecutionPolicy). "/" works as well as "-". */
export function isEncodedCommandSwitch(token: string): boolean {
  if (!/^[-/]/.test(token)) return false;
  const name = token.slice(1).toLowerCase();
  return name === "e" || name === "ec" || (name.length >= 2 && name.startsWith("en") && "encodedcommand".startsWith(name));
}

function isPowerShell(token: string): boolean {
  const file = token.split(/[\\/]/).pop()?.toLowerCase() ?? "";
  return file === "powershell" || file === "powershell.exe" || file === "pwsh" || file === "pwsh.exe";
}

/** Base64 of UTF-16LE -> text; null when it is not that or does not look like a script */
export function decodeUtf16Base64(value: string): string | null {
  try {
    const b64 = value.trim();
    if (b64.length === 0 || b64.length > MAX_ENCODED || b64.length % 4 !== 0 || !/^[A-Za-z0-9+/]+={0,2}$/.test(b64)) return null;
    const binary = atob(b64);
    if (binary.length % 2 !== 0) return null;
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    const text = new TextDecoder("utf-16le", { fatal: true }).decode(bytes).replace(/^\uFEFF/, "");
    if (!text.trim()) return null;
    // a script is text: allow tab, line ends; more than a few other control characters = not a script
    const control = (text.match(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g) ?? []).length;
    if (control > Math.max(2, text.length / 100)) return null;
    // PowerShell code is mostly printable ASCII; plain ASCII bytes read as UTF-16LE give CJK characters
    const ascii = (text.match(/[\t\r\n\u0020-\u007E]/g) ?? []).length;
    return ascii * 2 >= text.length ? text : null;
  } catch {
    return null;
  }
}

/**
 * The Base64 value of a PowerShell command with -EncodedCommand, not decoded: a cheap check whether to
 * offer decoding. Takes a command line, a job's command array (["powershell.exe", "-NoProfile",
 * "-EncodedCommand", "..."]) or a job's command data ({ command: [...] } / { command: "..." }); null when
 * there is none or the value cannot be Base64.
 */
export function findEncodedCommand(command: unknown): string | null {
  try {
    let tokens: string[];
    if (Array.isArray(command)) {
      tokens = command.filter((x): x is string => typeof x === "string").flatMap((x) => (/\s/.test(x.trim()) ? commandTokens(x) : [x]));
    } else if (typeof command === "string") {
      tokens = commandTokens(command);
    } else if (command && typeof command === "object" && "command" in command) {
      return findEncodedCommand((command as { command: unknown }).command);
    } else {
      return null;
    }
    const shell = tokens.findIndex(isPowerShell);
    if (shell < 0) return null;
    for (let i = shell + 1; i < tokens.length - 1; i++) {
      if (!isEncodedCommandSwitch(tokens[i])) continue;
      const value = tokens[i + 1].trim();
      return value.length > 0 && value.length <= MAX_ENCODED && value.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(value)
        ? value : null;
    }
    return null;
  } catch {
    return null;
  }
}

/** The decoded script of a PowerShell command with -EncodedCommand; null when there is none or it is not
 *  script text */
export function encodedPowerShell(command: unknown): string | null {
  const value = findEncodedCommand(command);
  return value ? decodeUtf16Base64(value) : null;
}
