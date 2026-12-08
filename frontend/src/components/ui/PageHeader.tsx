import type { LucideIcon } from "lucide-react";

interface PageHeaderProps {
  title: string;
  description?: string;
  /** a lucide icon before the title, in the muted text colour */
  icon?: LucideIcon;
  actions?: React.ReactNode;
  filters?: React.ReactNode;
}
export function PageHeader({ title, description, icon: Icon, actions, filters }: PageHeaderProps) {
  return (
    <div className="space-y-4 mb-6">
      <div className="flex items-center justify-between">
        <div>
          {Icon ? (
            <h1 className="flex items-center gap-2 text-2xl font-semibold text-foreground">
              <Icon className="size-6 shrink-0 text-muted-foreground" aria-hidden="true" />{title}
            </h1>
          ) : (
            <h1 className="text-2xl font-semibold text-foreground">{title}</h1>
          )}
          {description && <p className="text-sm text-muted-foreground mt-1">{description}</p>}
        </div>
        {actions && <div className="flex items-center gap-2">{actions}</div>}
      </div>
      {filters && <div className="flex items-center gap-2 flex-wrap">{filters}</div>}
    </div>
  );
}
