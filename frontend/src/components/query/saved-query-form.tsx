"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { BusyButton } from "@/components/ui/busy-button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n-context";
import type { SavedFields, SavedQuery } from "@/lib/query-api";

/** Name, description, category, tags and who sees it: for a new saved query and to edit one */
export function SavedQueryForm({ saved, onSave, onCancel }: {
  saved?: SavedQuery;
  onSave: (fields: Omit<SavedFields, "query_dsl">) => Promise<unknown>;
  onCancel: () => void;
}) {
  const { t } = useI18n();
  const id = useId();
  const [name, setName] = useState(saved?.name ?? "");
  const [description, setDescription] = useState(saved?.description ?? "");
  const [category, setCategory] = useState(saved?.category ?? "");
  const [tags, setTags] = useState(saved?.tags.join(", ") ?? "");
  const [isPublic, setPublic] = useState(saved?.is_public ?? false);
  const fixed = saved ? !saved.can_share : false;
  return (
    <div className="max-w-xl space-y-4" data-testid="saved-query-form">
      <FormField label={t("queryPage.queryName")} htmlFor={`${id}-name`} required>
        <Input id={`${id}-name`} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </FormField>
      <FormField label={t("queryPage.descriptionField")} htmlFor={`${id}-description`}>
        <Input id={`${id}-description`} value={description} onChange={(e) => setDescription(e.target.value)} />
      </FormField>
      <div className="grid gap-4 sm:grid-cols-2">
        <FormField label={t("queryPage.category")} htmlFor={`${id}-category`}>
          <Input id={`${id}-category`} value={category} onChange={(e) => setCategory(e.target.value)} />
        </FormField>
        <FormField label={t("queryPage.tags")} htmlFor={`${id}-tags`}>
          <Input id={`${id}-tags`} value={tags} onChange={(e) => setTags(e.target.value)} />
        </FormField>
      </div>
      <div>
        <label className="flex items-center gap-2 text-sm font-medium">
          <input type="checkbox" checked={isPublic} disabled={fixed} onChange={(e) => setPublic(e.target.checked)} />{t("queryPage.public")}
        </label>
        <p className="mt-1 text-xs text-muted-foreground">{fixed ? t("queryPage.publicFixed") : t("queryPage.publicHelp")}</p>
      </div>
      <div className="flex gap-2">
        <BusyButton disabled={!name.trim()} onAction={() => onSave({
          name: name.trim(), description: description.trim(), category: category.trim(),
          tags: tags.split(",").map((tag) => tag.trim()).filter(Boolean), is_public: isPublic,
        })}>{t("common.save")}</BusyButton>
        <Button variant="outline" onClick={onCancel}>{t("common.cancel")}</Button>
      </div>
    </div>
  );
}
