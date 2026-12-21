"use client";

import Link from "next/link";
import { useI18n } from "@/lib/i18n-context";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SUBHEADING } from "./accounts-block";

/** The anchor of the decision table on the Client push page */
export const INSTALL_WAYS_ID = "discovery-install-ways";

const LINK = "text-primary underline-offset-2 hover:underline";
/** The table's cells wrap (table cells do not by default): two columns of sentences, never clipped */
const CELL = "whitespace-normal align-top";

/**
 * Settings -> Discovery -> Client push starts with this: which way to install agents. Client push pays off only
 * where an account already exists on the targets - preparing hosts one by one for it is more work than the
 * one-liner.
 */
export function InstallWays({ bare = false }: { bare?: boolean }) {
  const { t } = useI18n();
  const w = (key: string) => t(`discovery.installWays.${key}`);
  return (
    // bare: inside a card that carries the title and the anchor
    <div id={bare ? undefined : INSTALL_WAYS_ID} className="scroll-mt-20 space-y-2" data-testid={bare ? undefined : INSTALL_WAYS_ID}>
      {!bare && <h3 className={SUBHEADING}>{w("title")}</h3>}
      <Table className="max-w-5xl">
        <TableHeader><TableRow><TableHead className="w-2/5 whitespace-normal">{w("have")}</TableHead><TableHead className="whitespace-normal">{w("use")}</TableHead></TableRow></TableHeader>
        <TableBody>
          <TableRow data-testid={`${INSTALL_WAYS_ID}-few`}>
            <TableCell className={CELL}>{w("fewHave")}</TableCell>
            <TableCell className={CELL}>{w("fewUse")} <Link href="/nodes" className={LINK}>{w("fewLink")}</Link></TableCell>
          </TableRow>
          <TableRow data-testid={`${INSTALL_WAYS_ID}-tool`}>
            <TableCell className={CELL}>{w("toolHave")}</TableCell>
            <TableCell className={CELL}>{w("toolUse")} <Link href="/settings/enrollment" className={LINK}>{w("toolLink")}</Link></TableCell>
          </TableRow>
          <TableRow data-testid={`${INSTALL_WAYS_ID}-push`}>
            <TableCell className={CELL}>{w("pushHave")}</TableCell>
            <TableCell className={CELL}>{w("pushUse")}</TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
  );
}

/** One line above the installation account form: the same advice, with a link to the table */
export function InstallWaysHint() {
  const { t } = useI18n();
  return (
    <p className="max-w-4xl text-sm" data-testid={`${INSTALL_WAYS_ID}-hint`}>
      {t("discovery.installWays.hint")}{" "}
      <a href={`#${INSTALL_WAYS_ID}`} className={LINK}>{t("discovery.installWays.title")}</a>
    </p>
  );
}
