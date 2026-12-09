import { Code, Cog, FileText, Film, Globe, Lock, MessageSquare, Package, Wrench, type LucideIcon } from "lucide-react";

/** The lucide icon of a package category (they were emojis); unknown categories get the package icon */
const ICONS: Record<string, LucideIcon> = {
  browser: Globe,
  runtime: Cog,
  utility: Wrench,
  security: Lock,
  office: FileText,
  communication: MessageSquare,
  development: Code,
  media: Film,
};

export function categoryIcon(category: string | null | undefined): LucideIcon {
  return (category && ICONS[category.toLowerCase()]) || Package;
}

export function PackageCategoryIcon({ category, className = "size-4" }: { category: string | null | undefined; className?: string }) {
  const Icon = categoryIcon(category);
  return <Icon className={`${className} shrink-0 text-muted-foreground`} aria-hidden="true" />;
}
