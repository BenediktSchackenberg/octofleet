"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tag, Plus, X, Check } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { TagColorPicker } from "@/components/tag-color-picker";



/** The server's limit (MAX_TAGS_PER_NODE in backend/routers/groups.py). */
export const MAX_TAGS_PER_NODE = 10;

interface TagInfo {
  id: string;
  name: string;
  color: string | null;
}

interface Props {
  nodeId: string;
  nodeTags: TagInfo[];
  onTagsChanged: () => void;
  /** opened from elsewhere (a menu): pass open/onOpenChange, and trigger={false} for no button */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  trigger?: boolean;
}

export function ManageTagsDialog({ nodeId, nodeTags, onTagsChanged, open: openProp, onOpenChange, trigger = true }: Props) {
  const { t } = useI18n();
  const [ownOpen, setOwnOpen] = useState(false);
  const open = openProp ?? ownOpen;
  const setOpen = onOpenChange ?? setOwnOpen;
  const [allTags, setAllTags] = useState<TagInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [newTagName, setNewTagName] = useState("");
  const [newTagColor, setNewTagColor] = useState("#3b82f6");
  const [creating, setCreating] = useState(false);

  const [error, setError] = useState<string | null>(null);

  const currentTagIds = new Set(nodeTags.map((t) => t.id));
  const atLimit = nodeTags.length >= MAX_TAGS_PER_NODE;

  useEffect(() => {
    if (open) {
      fetchAllTags();
    }
  }, [open]);

  async function fetchAllTags() {
    try {
      const data = await apiClient.get<{ tags: any[] }>(`/tags`, { showErrorToast: false });
      if (data) {
        setAllTags(data.tags || []);
      }
    } catch (e) {
      console.error("Failed to fetch tags:", e);
    }
  }

  async function handleAddTag(tagId: string) {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.request(`/devices/${nodeId}/tags`, {
        method: "POST", showErrorToast: false, body: JSON.stringify({ tagIds: [tagId] }), headers: { "Content-Type": "application/json" },
      });
      if (res.ok) onTagsChanged();
      else setError(res.status === 409 ? t("tags.limitReached", { limit: MAX_TAGS_PER_NODE }) : res.error);
    } catch (e) {
      console.error("Failed to add tag:", e);
    } finally {
      setLoading(false);
    }
  }

  async function handleRemoveTag(tagId: string) {
    setLoading(true);
    setError(null);
    try {
      // the route needs the tag ids in the body: without them it answered 422 and the tag stayed
      const res = await apiClient.delete(`/devices/${nodeId}/tags`, {
        showErrorToast: false, body: JSON.stringify({ tagIds: [tagId] }), headers: { "Content-Type": "application/json" },
      });
      if (res) {
        onTagsChanged();
      }
    } catch (e) {
      console.error("Failed to remove tag:", e);
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateTag() {
    if (!newTagName.trim()) return;
    setCreating(true);
    try {
      const data = await apiClient.post<{ tag: { id: string } }>(`/tags`, {
          name: newTagName.trim(),
          color: newTagColor,
        }, { showErrorToast: false });
      if (data) {
        // Add the new tag to the node immediately
        await handleAddTag(data.tag.id);
        setNewTagName("");
        await fetchAllTags();
      }
    } catch (e) {
      console.error("Failed to create tag:", e);
    } finally {
      setCreating(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      {trigger && (
        <DialogTrigger asChild>
          <Button variant="outline" size="sm" className="gap-1">
            <Tag className="h-4 w-4" /> {t("tags.manage")}
          </Button>
        </DialogTrigger>
      )}
      {/* many tags (thousands are allowed): the dialog stays within the window and the list of available tags
          scrolls - taller than the window, its top (the current tags) and bottom were out of reach */}
      <DialogContent className="sm:max-w-[450px] max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Tag className="h-5 w-5" />
            {t("tags.manage")}
          </DialogTitle>
          <DialogDescription>
            {t("tags.description")}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {/* Current tags */}
          <div>
            <h4 className="text-sm font-medium mb-2">{t("tags.currentCount", { count: nodeTags.length, limit: MAX_TAGS_PER_NODE })}</h4>
            {nodeTags.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {nodeTags.map((tag) => (
                  <Badge
                    key={tag.id}
                    variant="secondary"
                    className="gap-1 pr-1"
                    style={tag.color ? { backgroundColor: `${tag.color}20`, borderColor: tag.color, color: tag.color } : {}}
                  >
                    {tag.name}
                    <button
                      type="button"
                      onClick={() => handleRemoveTag(tag.id)}
                      disabled={loading}
                      aria-label={t("tags.remove", { name: tag.name })}
                      title={t("tags.remove", { name: tag.name })}
                      className="ml-1 hover:bg-destructive/20 rounded p-0.5"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">{t("tags.noneAssigned")}</p>
            )}
          </div>

          {/* Available tags */}
          <div>
            <h4 className="text-sm font-medium mb-2">{t("tags.available")}</h4>
            {atLimit && (
              <p className="text-sm text-muted-foreground mb-2">{t("tags.limitReached", { limit: MAX_TAGS_PER_NODE })}</p>
            )}
            {allTags.filter((t) => !currentTagIds.has(t.id)).length > 0 ? (
              <div className="flex flex-wrap gap-2 max-h-60 overflow-y-auto p-0.5">
                {allTags
                  .filter((t) => !currentTagIds.has(t.id))
                  .map((tag) => (
                    <button
                      key={tag.id}
                      type="button"
                      onClick={() => handleAddTag(tag.id)}
                      disabled={loading || atLimit}
                      className="rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                    >
                      <Badge
                        variant="outline"
                        className="gap-1 cursor-pointer hover:bg-accent"
                        style={tag.color ? { borderColor: tag.color, color: tag.color } : {}}
                      >
                        <Plus className="h-3 w-3" aria-hidden="true" />
                        {tag.name}
                      </Badge>
                    </button>
                  ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                {allTags.length === 0 ? t("tags.noneCreated") : t("tags.allAssigned")}
              </p>
            )}
          </div>

          {/* Create new tag */}
          <div className="border-t pt-4">
            <h4 className="text-sm font-medium mb-2">{t("tags.create")}</h4>
            <div className="mb-2"><TagColorPicker value={newTagColor} onChange={setNewTagColor} /></div>
            <div className="flex gap-2">
              <Input
                value={newTagName}
                onChange={(e) => setNewTagName(e.target.value)}
                placeholder={t("tags.namePlaceholder")}
                className="flex-1"
                onKeyDown={(e) => e.key === "Enter" && handleCreateTag()}
              />
              <Button
                onClick={handleCreateTag}
                disabled={creating || atLimit || !newTagName.trim()}
                size="icon"
              >
                {creating ? "..." : <Check className="h-4 w-4" />}
              </Button>
            </div>
          </div>
        </div>

        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}

        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            {t("tags.done")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
