/**
 * What Windows' error codes mean, from the server's table (GET /reference/error-codes): symbol and a
 * one-line English meaning per HRESULT, and for the frequent ones what to do (translated). Loaded once
 * per page session and shared; every place that shows a code explains it with `explainCode`. A code the
 * table does not have is looked up on the server (GET /reference/error-codes/lookup) and added to it.
 */

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";

export interface CodeInfo { symbol: string; meaning: string }
export interface ErrorCodeTable { codes: Record<string, CodeInfo>; exitCodes: Record<string, CodeInfo> }

let table: ErrorCodeTable | null = null;
let loading: Promise<ErrorCodeTable | null> | null = null;

// Codes that are not in the table: collected while a page renders, asked for in one request, each only once
const asked = new Set<string>();
let wanted: string[] = [];
const listeners = new Set<(value: ErrorCodeTable) => void>();

function lookUpLater(code: string) {
  if (!table || asked.has(code)) return;
  asked.add(code);
  if (wanted.push(code) === 1) setTimeout(() => { void lookUpWanted(); }, 50);
}

async function lookUpWanted() {
  const codes = wanted;
  wanted = [];
  for (let i = 0; i < codes.length; i += 100) {
    const res = await apiClient.get<{ codes: Record<string, CodeInfo> }>(
      `/reference/error-codes/lookup?codes=${codes.slice(i, i + 100).join(",")}`, { showErrorToast: false }).catch(() => null);
    if (!table || !res?.codes || Object.keys(res.codes).length === 0) continue;
    const next = { ...table, codes: { ...table.codes, ...res.codes } };
    table = next;
    listeners.forEach((listener) => listener(next));
  }
}

/** The table, loaded once; null while it cannot be loaded (codes then show without a meaning) */
export function loadErrorCodes(): Promise<ErrorCodeTable | null> {
  if (table) return Promise.resolve(table);
  loading ??= apiClient.get<ErrorCodeTable>("/reference/error-codes", { showErrorToast: false })
    .then((res) => {
      table = res && typeof res === "object" && res.codes ? res : null;
      if (!table) loading = null;
      return table;
    })
    .catch(() => { loading = null; return null; });
  return loading;
}

/** The table if it is loaded already (for text built later, e.g. a toast at the end of a job) */
export function cachedErrorCodes(): ErrorCodeTable | null {
  return table;
}

/** The table for a component; null until loaded */
export function useErrorCodes(): ErrorCodeTable | null {
  const [value, setValue] = useState<ErrorCodeTable | null>(table);
  useEffect(() => {
    listeners.add(setValue);
    return () => { listeners.delete(setValue); };
  }, []);
  useEffect(() => {
    if (value) return;
    let active = true;
    loadErrorCodes().then((loaded) => { if (active && loaded) setValue(loaded); });
    return () => { active = false; };
  }, [value]);
  return value;
}

/** "0x8024000B" from what agents send ("0x8024000b", "8024000B", the signed -2145124341); null for none or 0 */
export function normalizeCode(value: string | number | null | undefined): string | null {
  if (value === null || value === undefined || value === "") return null;
  let n: number;
  if (typeof value === "number") n = value;
  else {
    const text = value.trim();
    if (/^0x[0-9a-f]{1,8}$/i.test(text)) n = parseInt(text.slice(2), 16);
    else if (/^-?\d+$/.test(text)) n = parseInt(text, 10);
    else if (/^[0-9a-f]{8}$/i.test(text)) n = parseInt(text, 16);
    else return null;
  }
  if (!Number.isInteger(n) || n < -0x80000000 || n > 0xffffffff) return null;
  if (n < 0) n += 0x100000000;
  return n === 0 ? null : "0x" + n.toString(16).toUpperCase().padStart(8, "0");
}

/** What to do, for the frequent codes (i18n keys); the meaning alone for the rest */
const ADVICE: Record<string, string> = {
  WU_E_CALL_CANCELLED: "nodes.updates.result.code.cancelled",
  WU_E_UH_OPERATIONCANCELLED: "nodes.updates.result.code.cancelledBefore",
  CBS_E_NEW_SERVICING_STACK_REQUIRED: "nodes.updates.result.code.servicingStack",
  WU_E_UH_NEW_SERVICING_STACK_REQUIRED: "nodes.updates.result.code.servicingStack",
  WU_E_INSTALL_NOT_ALLOWED: "errorCodes.advice.restartFirst",
  CBS_E_PENDING: "errorCodes.advice.restartFirst",
  ERROR_FAIL_REBOOT_REQUIRED: "errorCodes.advice.restartFirst",
  WU_E_OPERATIONINPROGRESS: "errorCodes.advice.busy",
  ERROR_INSTALL_ALREADY_RUNNING: "errorCodes.advice.busy",
  WU_E_SELFUPDATE_IN_PROGRESS: "errorCodes.advice.busy",
  WU_E_NO_CONNECTION: "errorCodes.advice.network",
  WU_E_DM_NONETWORK: "errorCodes.advice.network",
  WU_E_PT_SOAPCLIENT_CONNECT: "errorCodes.advice.network",
  WU_E_PT_WINHTTP_NAME_NOT_RESOLVED: "errorCodes.advice.network",
  ERROR_INTERNET_CANNOT_CONNECT: "errorCodes.advice.network",
  ERROR_INTERNET_NAME_NOT_RESOLVED: "errorCodes.advice.network",
  ERROR_INTERNET_TIMEOUT: "errorCodes.advice.network",
  ERROR_INTERNET_CONNECTION_ABORTED: "errorCodes.advice.network",
  WU_E_PT_HTTP_STATUS_FORBIDDEN: "errorCodes.advice.proxy",
  WU_E_PT_HTTP_STATUS_PROXY_AUTH_REQ: "errorCodes.advice.proxy",
  ERROR_WINHTTP_SECURE_FAILURE: "errorCodes.advice.tls",
  WU_E_CALL_CANCELLED_BY_POLICY: "errorCodes.advice.policy",
  WU_E_USER_ACCESS_DISABLED: "errorCodes.advice.policy",
  WU_E_DOWNLOAD_FAILED: "errorCodes.advice.download",
  WU_E_DM_INCORRECTFILEHASH: "errorCodes.advice.download",
  WU_E_UH_NEEDANOTHERDOWNLOAD: "errorCodes.advice.download",
  WU_E_DM_BITSTRANSFERERROR: "errorCodes.advice.download",
  ERROR_DISK_FULL: "errorCodes.advice.diskFull",
  CBS_E_STORE_CORRUPTION: "errorCodes.advice.repair",
  CBS_E_SOURCE_MISSING: "errorCodes.advice.sourceMissing",
  ERROR_SXS_COMPONENT_STORE_CORRUPT: "errorCodes.advice.repair",
  ERROR_SXS_TRANSACTION_CLOSURE_INCOMPLETE: "errorCodes.advice.repair",
  ERROR_FILE_CORRUPT: "errorCodes.advice.repair",
  PSFX_E_INVALID_DELTA_COMBINATION: "errorCodes.advice.repair",
  CBS_E_INSTALLERS_FAILED: "errorCodes.advice.installersFailed",
  ERROR_SERVICE_DISABLED: "errorCodes.advice.serviceDisabled",
  WU_E_UH_INSTALLERHUNG: "errorCodes.advice.timeout",
  WU_E_TIME_OUT: "errorCodes.advice.timeout",
  ERROR_TIMEOUT: "errorCodes.advice.timeout",
  E_ACCESSDENIED: "errorCodes.advice.accessDenied",
  WU_E_NOT_APPLICABLE: "errorCodes.advice.notApplicable",
  CBS_E_NOT_APPLICABLE: "errorCodes.advice.notApplicable",
  ERROR_INSTALL_FAILURE: "errorCodes.advice.msiLog",
};

type T = (key: string, params?: Record<string, string | number>) => string;

export interface CodeExplanation {
  /** "0x8024000B" */
  code: string;
  symbol: string | null;
  /** Octofleet's table: the English meaning */
  meaning: string | null;
  /** What to do (translated) for the frequent codes, else the meaning, else Windows' own text marked as such */
  text: string | null;
}

/**
 * A code with what it means: the table's symbol and meaning, what to do for the frequent codes, and
 * Windows' own message (`windowsText`, in the node's language) for codes the table does not know.
 * null for no code or 0.
 */
export function explainCode(codes: ErrorCodeTable | null, value: string | number | null | undefined, t: T,
  windowsText?: string | null): CodeExplanation | null {
  const code = normalizeCode(value);
  if (!code) return null;
  const info = codes?.codes[code];
  if (codes && !info) lookUpLater(code);
  const advice = info ? ADVICE[info.symbol] : undefined;
  const meaning = info ? info.meaning.replace(/\.$/, "") || null : null;
  const text = advice ? t(advice) : meaning ?? (windowsText?.trim() ? t("errorCodes.windowsSays", { text: windowsText.trim() }) : null);
  return { code, symbol: info?.symbol ?? null, meaning, text };
}

/** An installer exit code (1603, 3010, ...) with its meaning; null for unknown ones */
export function explainExitCode(codes: ErrorCodeTable | null, value: number | string | null | undefined): CodeInfo | null {
  if (value === null || value === undefined || value === "") return null;
  return codes?.exitCodes[String(value).trim()] ?? null;
}
