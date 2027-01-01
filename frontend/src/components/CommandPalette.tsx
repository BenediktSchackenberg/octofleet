"use client";

import { useState, useEffect, useRef, useMemo } from "react";
import { Search, Monitor, Settings, Shield, Database, Plus, ArrowRight, Circle, Bug, Zap, Clock, Star } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { API_URL } from '@/lib/api-config';
import { useRouter } from "next/navigation";
import { getAuthHeader, useAuth } from "@/lib/auth-context";
import { useClusterSetting } from "@/lib/cluster-setting";
import { NAV_GROUPS, SETTINGS_GROUPS, canOpen, closestPage, findPage, visiblePages } from "@/lib/navigation";
import { useRecentlyOpened, RecentItem } from "@/hooks/useRecentlyOpened";
import { useFavorites } from "@/hooks/useFavorites";
import { useI18n } from "@/lib/i18n-context";
import { routeLabel, type Translate } from "@/lib/routes";

// Categories are ids (grouping); their shown names come from the locale files.
const CATEGORY_KEYS: Record<string, string> = {
  Navigation: "palette.categories.navigation",
  Actions: "palette.categories.actions",
  Pinned: "palette.categories.pinned",
  Favorites: "palette.categories.favorites",
  "Recently Opened": "dashboard.recentlyOpened",
  Nodes: "nav.nodes",
};

interface SearchResult {
  id: string;
  node_id: string;
  hostname: string;
  os_name: string;
  os_version: string;
  status: "online" | "away" | "offline";
  last_seen: string | null;
}

interface CommandItem {
  id: string;
  title: string;
  subtitle?: string;
  icon: React.ReactNode;
  action: () => void;
  category: string;
  shortcut?: string;
}

type PaletteMode = "jump" | "action" | "knowledge";

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [nodes, setResults] = useState<SearchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const router = useRouter();
  const debounceRef = useRef<NodeJS.Timeout | null>(null);
  const { recent } = useRecentlyOpened();
  const { favorites } = useFavorites();
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const { setting: clusterSetting } = useClusterSetting();

  // Determine mode from prefix
  const mode: PaletteMode = useMemo(() => {
    if (query.startsWith(">")) return "action";
    if (query.startsWith("?")) return "knowledge";
    return "jump";
  }, [query]);

  const effectiveQuery = useMemo(() => {
    if (mode === "action" || mode === "knowledge") return query.slice(1).trim();
    return query;
  }, [query, mode]);

  const access = useMemo(() => ({ hasPermission, clustersShown: !!clusterSetting?.shown }), [hasPermission, clusterSetting?.shown]);

  // Navigation (jump mode): every page of the menu and of Settings the user may read, with its place below the name, and the page of the bell
  const navigationCommands: CommandItem[] = useMemo(() => [...visiblePages(access), findPage("/notifications")!].map((page) => {
    const Icon = page.icon!;
    const group = NAV_GROUPS.find((g) => g.id === page.group) ?? SETTINGS_GROUPS.find((g) => g.id === page.settings);
    return {
      id: `nav-${page.path}`,
      title: t(page.labelKey),
      subtitle: page.settings ? `${t("nav.settings")} - ${t(group!.labelKey)}` : group ? t(group.labelKey) : page.textKey && t(page.textKey),
      icon: <Icon className="h-4 w-4" />,
      action: () => router.push(page.path),
      category: "Navigation",
    };
  }), [access, router, t]);

  // Actions (> prefix): only those whose page does what the entry says, for users with the permission to do it
  const actionCommands: CommandItem[] = useMemo(() => [
    { key: "actionAddNode", icon: Plus, href: "/settings?tab=onboarding", permission: "settings:write" },
    { key: "actionRunQuery", icon: Database, href: "/query", permission: "query:execute" },
    { key: "actionCreateBaseline", icon: Shield, href: "/compliance/baselines/new", permission: "settings:write" },
  ].filter((action) => hasPermission(action.permission)).map(({ key, icon: Icon, href }) => ({
    id: key,
    title: t(`palette.items.${key}.title`),
    subtitle: t(`palette.items.${key}.subtitle`),
    icon: <Icon className="h-4 w-4" />,
    action: () => router.push(href),
    category: "Actions",
  })), [hasPermission, router, t]);

  // Knowledge commands (? prefix) - pinned lists, favorites and recent pages, as far as the user may read them
  const knowledgeCommands: CommandItem[] = useMemo(() => {
    const items: CommandItem[] = [];
    const readable = (href: string) => {
      const page = closestPage(href.split("?")[0]);
      return !page || canOpen(page, access);
    };

    const pinnedItems = [
      { key: "pinnedFailedJobs", icon: Zap, href: "/jobs?status=failed" },
      { key: "pinnedUnpatched", icon: Bug, href: "/vulnerabilities?severity=critical" },
    ];
    pinnedItems.filter((p) => readable(p.href)).forEach(({ key, icon: Icon, href }) => {
      items.push({
        id: key,
        title: t(`palette.items.${key}.title`),
        subtitle: t(`palette.items.${key}.subtitle`),
        icon: <Icon className="h-4 w-4" />,
        action: () => router.push(href),
        category: "Pinned"
      });
    });

    // Favorites
    favorites.filter((fav) => readable(fav.href)).forEach((fav) => {
      items.push({
        id: `fav-${fav.type}-${fav.id}`,
        title: fav.label,
        subtitle: t("palette.favoriteOf", { type: fav.type }),
        icon: <Star className="h-4 w-4 fill-yellow-400 text-yellow-400" />,
        action: () => router.push(fav.href),
        category: "Favorites"
      });
    });

    // Recent pages
    recent.filter((item) => readable(item.href)).slice(0, 10).forEach((item, i) => {
      items.push({
        id: `recent-${i}`,
        title: routeLabel(item.href, t, item.name),
        subtitle: t("palette.visited", { time: formatRelativeTime(item.timestamp, t) }),
        icon: <Clock className="h-4 w-4" />,
        action: () => router.push(item.href),
        category: "Recently Opened"
      });
    });

    return items;
  }, [access, favorites, recent, router, t]);

  // Keyboard shortcut: Ctrl+K to toggle
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        setOpen(prev => !prev);
      }
    }
    function handleCustomOpen() {
      setOpen(prev => !prev);
    }
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("octofleet:command-palette", handleCustomOpen);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("octofleet:command-palette", handleCustomOpen);
    };
  }, []);

  // Search logic (only in jump mode)
  useEffect(() => {
    if (!open) {
      setQuery("");
      setResults([]);
      return;
    }

    if (debounceRef.current) clearTimeout(debounceRef.current);

    if (mode !== "jump" || effectiveQuery.length < 2) {
      setResults([]);
      return;
    }

    debounceRef.current = setTimeout(async () => {
      setLoading(true);
      try {
        const res = await fetch(
          `${API_URL}/api/v1/nodes/search?q=${encodeURIComponent(effectiveQuery)}`,
          { headers: getAuthHeader() }
        );
        if (res.ok) {
          const data = await res.json();
          setResults(data.nodes || []);
        }
      } catch (e) {
        console.error("Palette search failed:", e);
      } finally {
        setLoading(false);
      }
    }, 200);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [effectiveQuery, open, mode]);

  // Compute visible items based on mode
  const allItems = useMemo(() => {
    if (mode === "action") {
      if (!effectiveQuery) return actionCommands;
      return actionCommands.filter(item =>
        item.title.toLowerCase().includes(effectiveQuery.toLowerCase())
      );
    }

    if (mode === "knowledge") {
      if (!effectiveQuery) return knowledgeCommands;
      return knowledgeCommands.filter(item =>
        item.title.toLowerCase().includes(effectiveQuery.toLowerCase())
      );
    }

    // Jump mode
    const filteredNav = effectiveQuery
      ? navigationCommands.filter(item =>
          item.title.toLowerCase().includes(effectiveQuery.toLowerCase()) ||
          item.subtitle?.toLowerCase().includes(effectiveQuery.toLowerCase())
        )
      : navigationCommands;

    const nodeItems: CommandItem[] = nodes.map(node => ({
      id: `node-${node.node_id}`,
      title: node.hostname,
      subtitle: `${node.os_name} ${node.os_version}`,
      icon: (
        <div className="relative">
          <Monitor className="h-4 w-4" />
          <Circle 
            className={cn(
              "absolute -top-1 -right-1 h-2 w-2 fill-current",
              node.status === "online" ? "text-green-500" : 
              node.status === "away" ? "text-yellow-500" : "text-muted-foreground"
            )} 
          />
        </div>
      ),
      action: () => router.push(`/nodes/${node.id}`),
      category: "Nodes"
    }));

    return [...filteredNav, ...nodeItems];
  }, [mode, effectiveQuery, navigationCommands, actionCommands, knowledgeCommands, nodes, router]);

  // Get unique categories in order
  const categories = useMemo(() => {
    const seen = new Set<string>();
    const result: string[] = [];
    for (const item of allItems) {
      if (!seen.has(item.category)) {
        seen.add(item.category);
        result.push(item.category);
      }
    }
    return result;
  }, [allItems]);

  // Reset selection on query change
  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex(prev => Math.min(prev + 1, allItems.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex(prev => Math.max(prev - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const selected = allItems[selectedIndex];
      if (selected) {
        selected.action();
        setOpen(false);
      }
    }
  };

  const placeholder = mode === "action"
    ? t("palette.placeholders.action")
    : mode === "knowledge"
    ? t("palette.placeholders.knowledge")
    : t("palette.placeholders.jump");

  const modeHint = mode === "action"
    ? { label: t("palette.categories.actions"), color: "text-blue-400 border-blue-400/30 bg-blue-400/10" }
    : mode === "knowledge"
    ? { label: t("palette.modes.knowledge"), color: "text-purple-400 border-purple-400/30 bg-purple-400/10" }
    : null;

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="p-0 gap-0 sm:max-w-[600px] border-border bg-background overflow-hidden shadow-2xl">
        <DialogTitle className="sr-only">{t("palette.footer.brand")}</DialogTitle>
        <div className="flex items-center border-b border-border px-4 py-3 bg-card/50">
          <Search className="h-5 w-5 text-muted-foreground mr-3 shrink-0" />
          {modeHint && (
            <span className={cn("text-[10px] font-bold uppercase px-1.5 py-0.5 rounded border mr-2 shrink-0", modeHint.color)}>
              {modeHint.label}
            </span>
          )}
          <input
            autoFocus
            placeholder={placeholder}
            className="flex-1 bg-transparent border-none outline-none text-foreground placeholder:text-muted-foreground text-base"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <div className="flex items-center gap-1 shrink-0 ml-2">
            <kbd className="px-1.5 py-0.5 rounded border border-border bg-muted text-[10px] text-muted-foreground font-medium">ESC</kbd>{/* i18n-ignore */}
          </div>
        </div>

        <div className="max-h-[450px] overflow-y-auto p-2 scrollbar-thin scrollbar-thumb-zinc-800">
          {allItems.length === 0 && !loading && query && (
            <div className="py-12 text-center text-muted-foreground">
              {effectiveQuery ? t("palette.noResults", { query: effectiveQuery }) : t("palette.nothingHere")}
            </div>
          )}

          {allItems.length === 0 && !loading && !query && (
            <div className="py-8 text-center text-muted-foreground space-y-2">
              <p className="text-sm">{t("palette.prefixHint")}</p>
              <div className="flex justify-center gap-3 text-xs">
                <span className="px-2 py-1 rounded border border-border bg-muted"><kbd className="font-mono">&gt;</kbd> {t("palette.categories.actions")}</span>
                <span className="px-2 py-1 rounded border border-border bg-muted"><kbd className="font-mono">?</kbd> {t("palette.modes.knowledge")}</span>
              </div>
            </div>
          )}

          {loading && allItems.length === 0 && (
            <div className="p-4 space-y-3">
              {[1, 2, 3].map(i => (
                <div key={i} className="h-12 w-full bg-card/50 rounded-md animate-pulse" />
              ))}
            </div>
          )}

          {/* Grouped results */}
          {categories.map(category => {
            const categoryItems = allItems.filter(i => i.category === category);
            if (categoryItems.length === 0) return null;

            return (
              <div key={category} className="mb-2">
                <div className="px-3 py-2 text-[10px] font-bold text-muted-foreground uppercase tracking-wider">
                  {CATEGORY_KEYS[category] ? t(CATEGORY_KEYS[category]) : category}
                </div>
                {categoryItems.map((item) => {
                  const globalIndex = allItems.indexOf(item);
                  const isSelected = globalIndex === selectedIndex;

                  return (
                    <div
                      key={item.id}
                      className={cn(
                        "group flex items-center gap-3 px-3 py-2.5 rounded-md cursor-pointer transition-all",
                        isSelected ? "bg-muted text-foreground shadow-sm" : "text-muted-foreground hover:bg-card hover:text-foreground"
                      )}
                      onMouseEnter={() => setSelectedIndex(globalIndex)}
                      onClick={() => {
                        item.action();
                        setOpen(false);
                      }}
                    >
                      <div className={cn(
                        "flex h-8 w-8 items-center justify-center rounded border",
                        isSelected ? "border-border bg-muted" : "border-border bg-card group-hover:border-border"
                      )}>
                        {item.icon}
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-medium truncate">{item.title}</div>
                        {item.subtitle && (
                          <div className="text-xs text-muted-foreground truncate group-hover:text-muted-foreground">{item.subtitle}</div>
                        )}
                      </div>
                      {item.shortcut && !query && (
                        <div className="hidden sm:flex items-center gap-1 ml-auto">
                          {item.shortcut.split(" ").map(s => (
                            <kbd key={s} className="px-1.5 py-0.5 rounded border border-border bg-muted/50 text-[10px] text-muted-foreground font-medium">{s}</kbd>
                          ))}
                        </div>
                      )}
                      {isSelected && (
                        <ArrowRight className="h-4 w-4 ml-auto text-muted-foreground animate-in slide-in-from-left-1" />
                      )}
                    </div>
                  );
                })}
              </div>
            );
          })}
        </div>

        <div className="flex items-center justify-between border-t border-border px-4 py-2 bg-card/30 text-[10px] text-muted-foreground">
          <div className="flex gap-4">
            <span className="flex items-center gap-1">
              <kbd className="px-1 py-0.5 rounded bg-muted border border-border">↵</kbd> {t("palette.footer.select")}
            </span>
            <span className="flex items-center gap-1">
              <kbd className="px-1 py-0.5 rounded bg-muted border border-border">↑↓</kbd> {t("palette.footer.navigate")}
            </span>
            <span className="flex items-center gap-1">
              <kbd className="px-1 py-0.5 rounded bg-muted border border-border">&gt;</kbd> {t("palette.footer.actions")}
            </span>
            <span className="flex items-center gap-1">
              <kbd className="px-1 py-0.5 rounded bg-muted border border-border">?</kbd> {t("palette.footer.knowledge")}
            </span>
          </div>
          <div className="flex items-center gap-1 italic">
            {t("palette.footer.brand")}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function formatRelativeTime(timestamp: number, t: Translate): string {
  const diff = Date.now() - timestamp;
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return t("time.now");
  if (minutes < 60) return t("time.minutesAgo", { minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("time.hoursAgo", { hours });
  return t("time.daysAgo", { days: Math.floor(hours / 24) });
}
