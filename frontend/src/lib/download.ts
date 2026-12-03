/**
 * Files made in the browser: a CSV of rows the page already has, saved without a round trip to the
 * server. Endpoint data is untrusted, so cells are quoted and a cell that a spreadsheet would run as a
 * formula (=, +, -, @, tab, CR) gets a leading apostrophe (CSV injection).
 */
export function csvCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  let s = typeof value === "string" ? value : String(value);
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return /[",\r\n;]/.test(s) || s !== s.trim() ? `"${s.replace(/"/g, '""')}"` : s;
}

/** Rows to CSV text: a header row, CRLF line ends and a BOM, so Excel reads UTF-8 (umlauts) right. */
export function toCsv(header: string[], rows: unknown[][]): string {
  return "\uFEFF" + [header, ...rows].map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

/** Rows as tab-separated text for the clipboard (a ticket, a spreadsheet): a header line, one line
 *  per row. Tabs and line breaks inside a cell become spaces; a cell a spreadsheet would run as a
 *  formula gets a leading apostrophe, as in csvCell. */
export function toTsv(header: string[], rows: unknown[][]): string {
  const cell = (value: unknown) => {
    if (value === null || value === undefined) return "";
    const s = (typeof value === "string" ? value : String(value)).replace(/[\t\r\n]+/g, " ").trim();
    return /^[=+\-@]/.test(s) ? `'${s}` : s;
  };
  return [header, ...rows].map((row) => row.map(cell).join("\t")).join("\n") + "\n";
}

/** A file name part from free text (a node name): letters, digits, dot, dash and underscore only. */
export function fileNamePart(text: string): string {
  return text.replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 80) || "export";
}

/** yyyymmdd-hhmm in local time, for file names */
export function fileStamp(now = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`;
}

/** Saves text as a file. Returns false when the browser refused (never throws). */
export function saveText(name: string, text: string, type = "text/csv;charset=utf-8"): boolean {
  try {
    const url = URL.createObjectURL(new Blob([text], { type }));
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
    return true;
  } catch {
    return false;
  }
}
