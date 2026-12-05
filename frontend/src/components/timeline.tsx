'use client';

import { Badge } from "@/components/ui/badge";
import { Camera, FileText, Minus, Plus, RefreshCw } from "lucide-react";
import { formatDate, formatDateTime as formatDateTimeIntl } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

type Translate = (key: string, params?: Record<string, string | number>) => string;

interface InventoryChange {
  id: number;
  category: string;
  changeType: string;
  fieldName: string | null;
  oldValue: string | null;
  newValue: string | null;
  detectedAt: string;
}

interface TimelineProps {
  changes: InventoryChange[];
}

function getChangeIcon(changeType: string) {
  switch (changeType) {
    case 'added':
      return <Plus className="size-2.5" aria-hidden="true" />;
    case 'removed':
      return <Minus className="size-2.5" aria-hidden="true" />;
    case 'changed':
      return <RefreshCw className="size-2.5" aria-hidden="true" />;
    case 'snapshot':
      return <Camera className="size-2.5" aria-hidden="true" />;
    default:
      return <FileText className="size-2.5" aria-hidden="true" />;
  }
}

function getChangeBadgeVariant(changeType: string): "default" | "secondary" | "destructive" | "outline" {
  switch (changeType) {
    case 'added':
      return 'default';
    case 'removed':
      return 'destructive';
    case 'changed':
    case 'snapshot':
      return 'secondary';
    default:
      return 'outline';
  }
}

const CHANGE_TYPES = ['added', 'removed', 'changed', 'snapshot'];

function getChangeLabel(changeType: string, t: Translate): string {
  return CHANGE_TYPES.includes(changeType) ? t(`timeline.changeTypes.${changeType}`) : changeType;
}

function getCategoryColor(category: string): string {
  const colors: Record<string, string> = {
    'hardware': 'bg-blue-500/20 text-blue-400 dark:bg-blue-900 dark:text-blue-200',
    'full': 'bg-blue-500/20 text-blue-400 dark:bg-blue-900 dark:text-blue-200',
    'software': 'bg-purple-500/20 text-purple-400 dark:bg-purple-900 dark:text-purple-200',
    'security': 'bg-red-500/20 text-red-400 dark:bg-red-900 dark:text-red-200',
    'network': 'bg-green-500/20 text-green-400 dark:bg-green-900 dark:text-green-200',
    'system': 'bg-orange-500/20 text-orange-400 dark:bg-orange-900 dark:text-orange-200',
    'browser': 'bg-yellow-500/20 text-yellow-400 dark:bg-yellow-900 dark:text-yellow-200',
    'hotfix': 'bg-cyan-100 text-cyan-800 dark:bg-cyan-900 dark:text-cyan-200',
  };
  return colors[category.toLowerCase()] || 'bg-muted text-foreground dark:bg-zinc-800 dark:text-zinc-200';
}

const CATEGORY_KEYS: Record<string, string> = {
  full: 'hardware',
  hardware: 'hardware',
  software: 'software',
  security: 'security',
  network: 'network',
  system: 'system',
  browser: 'browser',
  hotfix: 'updates',
};

function getCategoryLabel(category: string, t: Translate): string {
  const key = CATEGORY_KEYS[category.toLowerCase()];
  return key ? t(`timeline.categories.${key}`) : category;
}

function formatRelativeTime(dateStr: string, t: Translate): string {
  const date = new Date(dateStr);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 1000 / 60);
  const diffHours = Math.floor(diffMins / 60);
  const diffDays = Math.floor(diffHours / 24);

  if (diffMins < 1) return t('time.now');
  if (diffMins === 1) return t('time.oneMinuteAgo');
  if (diffMins < 60) return t('time.minutesAgo', { minutes: diffMins });
  if (diffHours === 1) return t('time.oneHourAgo');
  if (diffHours < 24) return t('time.hoursAgo', { hours: diffHours });
  if (diffDays === 1) return t('time.yesterday');
  if (diffDays < 7) return t('time.daysAgo', { days: diffDays });

  return formatDate(date, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric'
  });
}

function formatDateTime(dateStr: string): string {
  const date = new Date(dateStr);
  return formatDateTimeIntl(date, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit'
  });
}

function truncateValue(value: string | null, maxLength: number = 80): string {
  if (!value) return '-';
  // Remove JSON escape sequences for display
  const cleaned = value.replace(/\\"/g, '"').replace(/^"|"$/g, '');
  if (cleaned.length <= maxLength) return cleaned;
  return cleaned.substring(0, maxLength) + '...';
}

function groupChangesByDate(changes: InventoryChange[]): Map<string, InventoryChange[]> {
  const grouped = new Map<string, InventoryChange[]>();
  
  for (const change of changes) {
    const date = formatDate(change.detectedAt, {
      weekday: 'long',
      day: '2-digit',
      month: 'long',
      year: 'numeric'
    });
    
    if (!grouped.has(date)) {
      grouped.set(date, []);
    }
    grouped.get(date)!.push(change);
  }
  
  return grouped;
}

export function Timeline({ changes }: TimelineProps) {
  const { t } = useI18n();
  const groupedChanges = groupChangesByDate(changes);
  
  return (
    <div className="space-y-8">
      {Array.from(groupedChanges.entries()).map(([date, dateChanges]) => (
        <div key={date}>
          {/* Date Header */}
          <div className="sticky top-0 bg-background/95 backdrop-blur py-2 mb-4 z-10">
            <h3 className="text-sm font-semibold text-muted-foreground">
              {date}
            </h3>
          </div>
          
          {/* Changes for this date */}
          <div className="space-y-4">
            {dateChanges.map((change, index) => (
              <div 
                key={change.id || index}
                className="relative pl-6 pb-4 border-l-2 border-border last:border-l-transparent"
              >
                {/* Timeline dot */}
                <div className="absolute -left-[9px] top-1 w-4 h-4 rounded-full bg-background border-2 border-primary flex items-center justify-center text-xs">
                  {getChangeIcon(change.changeType)}
                </div>
                
                {/* Change content */}
                <div className="bg-card border rounded-lg p-4 hover:shadow-md transition-shadow">
                  {/* Header */}
                  <div className="flex items-start justify-between gap-4 mb-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Badge className={getCategoryColor(change.category)}>
                        {getCategoryLabel(change.category, t)}
                      </Badge>
                      <Badge variant={getChangeBadgeVariant(change.changeType)}>
                        {getChangeLabel(change.changeType, t)}
                      </Badge>
                    </div>
                    <span 
                      className="text-xs text-muted-foreground whitespace-nowrap"
                      title={formatDateTime(change.detectedAt)}
                    >
                      {formatRelativeTime(change.detectedAt, t)}
                    </span>
                  </div>
                  
                  {/* Field name if present */}
                  {change.fieldName && (
                    <p className="font-medium mb-2">{change.fieldName}</p>
                  )}
                  
                  {/* Value changes */}
                  <div className="text-sm space-y-1">
                    {change.changeType === 'changed' && (
                      <>
                        {change.oldValue && (
                          <div className="flex items-start gap-2">
                            <span className="text-muted-foreground min-w-[40px]">{t("timeline.old")}</span>
                            <code className="bg-red-50 dark:bg-red-950 text-red-700 dark:text-red-300 px-2 py-0.5 rounded text-xs break-all">
                              {truncateValue(change.oldValue)}
                            </code>
                          </div>
                        )}
                        {change.newValue && (
                          <div className="flex items-start gap-2">
                            <span className="text-muted-foreground min-w-[40px]">{t("timeline.new")}</span>
                            <code className="bg-green-50 dark:bg-green-950 text-green-700 dark:text-green-300 px-2 py-0.5 rounded text-xs break-all">
                              {truncateValue(change.newValue)}
                            </code>
                          </div>
                        )}
                      </>
                    )}
                    {change.changeType === 'added' && change.newValue && (
                      <div className="flex items-start gap-2">
                        <span className="text-muted-foreground min-w-[40px]">{t("timeline.value")}</span>
                        <code className="bg-green-50 dark:bg-green-950 text-green-700 dark:text-green-300 px-2 py-0.5 rounded text-xs break-all">
                          {truncateValue(change.newValue)}
                        </code>
                      </div>
                    )}
                    {change.changeType === 'removed' && change.oldValue && (
                      <div className="flex items-start gap-2">
                        <span className="text-muted-foreground min-w-[40px]">{t("timeline.was")}</span>
                        <code className="bg-red-50 dark:bg-red-950 text-red-700 dark:text-red-300 px-2 py-0.5 rounded text-xs break-all">
                          {truncateValue(change.oldValue)}
                        </code>
                      </div>
                    )}
                    {change.changeType === 'snapshot' && change.newValue && (
                      <div className="text-muted-foreground text-xs">
                        {t("timeline.snapshotRecorded")}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
