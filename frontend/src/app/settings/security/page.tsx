"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { ArrowLeft } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";

interface PasswordPolicy {
  min_length: number;
  require_uppercase: boolean;
  require_lowercase: boolean;
  require_digit: boolean;
  require_symbol: boolean;
  max_age_days: number | null;
  history_count: number;
}

const initial: PasswordPolicy = {
  min_length: 12, require_uppercase: false, require_lowercase: false,
  require_digit: false, require_symbol: false, max_age_days: null, history_count: 0,
};

export default function SecuritySettingsPage() {
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const p = (key: string) => t(`securitySettings.${key}`);
  const [policy, setPolicy] = useState<PasswordPolicy>(initial);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const allowed = hasPermission("settings:write");

  useEffect(() => {
    if (!allowed) { setLoading(false); return; }
    apiClient.get<PasswordPolicy>("/security/password-policy", { showErrorToast: false })
      .then(data => { if (data) setPolicy(data); else toast.error(p("loadError")); })
      .finally(() => setLoading(false));
  }, [allowed]);

  async function save() {
    setSaving(true);
    try {
      const result = await apiClient.put<PasswordPolicy>("/security/password-policy", policy, { showErrorToast: false });
      if (result) { setPolicy(result); toast.success(p("saved")); }
      else toast.error(p("saveError"));
    } finally { setSaving(false); }
  }

  if (!allowed) return <p className="p-6 text-sm text-muted-foreground">{p("noPermission")}</p>;
  return (
    <div className="p-6 space-y-8">
      <div className="space-y-2">
        <Link href="/settings" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("settingsPage.title")}</Link>
        <PageHeader title={p("title")} description={p("description")} />
      </div>
      {loading ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p> : <Section title={p("policyTitle")}><div className="max-w-xl space-y-5">
        <label className="block space-y-1 text-sm">{p("minLength")}
          <Input type="number" min={12} max={72} value={policy.min_length}
            onChange={e => setPolicy({ ...policy, min_length: Number(e.target.value) })} />
        </label>
        {([
          "require_uppercase", "require_lowercase", "require_digit", "require_symbol",
        ] as const).map((key) => <label key={key} className="flex items-center gap-3 text-sm">
          <Checkbox checked={policy[key]} onCheckedChange={checked => setPolicy({ ...policy, [key]: checked === true })} /> {p(key)}
        </label>)}
        <label className="block space-y-1 text-sm">{p("maxAge")}
          <Input type="number" min={1} max={3650} value={policy.max_age_days ?? ""}
            onChange={e => setPolicy({ ...policy, max_age_days: e.target.value ? Number(e.target.value) : null })} />
        </label>
        <label className="block space-y-1 text-sm">{p("history")}
          <Input type="number" min={0} max={10} value={policy.history_count}
            onChange={e => setPolicy({ ...policy, history_count: Number(e.target.value) })} />
        </label>
        <Button onClick={save} disabled={saving || policy.min_length < 12 || policy.min_length > 72 || policy.history_count < 0 || policy.history_count > 10}>{p("save")}</Button>
      </div></Section>}
    </div>
  );
}
