"use client";

import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { BreadcrumbTrail } from "@/components/Breadcrumb";
import { ChangePasswordDialog } from "./ChangePasswordDialog";
import { ThemeToggle } from "./ThemeToggle";
import { ExportDropdown } from "./ExportButtons";
import { LanguageSelector } from "./LanguageSelector";
import { NotificationCenter } from "./NotificationCenter";
import { Search, LogOut, User, Menu } from "lucide-react";

export function GlobalBar({ onHamburgerClick }: { onHamburgerClick?: () => void }) {
  const { user, logout } = useAuth();
  const { t } = useI18n();

  return (
    <header className="bg-sidebar border-b border-border h-10 flex items-center px-3 gap-2 shrink-0 z-50">
      {/* Mobile hamburger */}
      <button
        onClick={onHamburgerClick}
        className="md:hidden p-1 text-muted-foreground hover:text-foreground transition-colors"
      >
        <Menu className="h-5 w-5" />
      </button>

      {/* Breadcrumbs */}
      <div className="flex-1 min-w-0 overflow-hidden">
        <BreadcrumbTrail />
      </div>

      {/* Right side actions */}
      <button
        onClick={() => window.dispatchEvent(new CustomEvent("octofleet:command-palette"))}
        className="hidden lg:flex items-center gap-2 px-2 py-1 rounded-md bg-muted/50 border border-border/50 text-muted-foreground hover:text-foreground hover:border-border transition-all text-xs group"
      >
        <Search className="h-3.5 w-3.5 group-hover:scale-110 transition-transform" />
        <span>{t("common.search")}</span>
        <kbd className="ml-1 px-1.5 py-0.5 rounded bg-card border border-border text-[10px] font-sans opacity-70">
          Ctrl K{/* i18n-ignore */}
        </kbd>
      </button>
      <NotificationCenter />
      <ExportDropdown />
      <ThemeToggle />
      <LanguageSelector />

      {user && (
        <div className="flex items-center gap-1">
          <span className="text-xs text-foreground hidden md:inline">
            <User className="h-3.5 w-3.5 inline mr-1" />
            {user.username}
          </span>
          {user.username !== "system" && <ChangePasswordDialog />}
          <button
            onClick={logout}
            className="p-1.5 text-muted-foreground hover:text-foreground transition-colors"
            title={t("nav.logout")}
          >
            <LogOut className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </header>
  );
}
