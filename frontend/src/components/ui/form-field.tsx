import * as React from "react";
import { cn } from "@/lib/utils";

/** A native <select> drawn like the shared inputs (the Jobs page's filters use the same look) */
export const SELECT_FIELD = "h-9 rounded-md border border-input bg-background px-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

/**
 * A form field: the label above the control, an optional help line below it in muted text.
 * `required` adds a muted asterisk to the label. The width is the caller's (className), so a field is as
 * wide as what it holds - a port is short, a URL long.
 */
export function FormField({ label, htmlFor, help, required, className, children }: {
  label: string;
  htmlFor?: string;
  help?: React.ReactNode;
  required?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <label htmlFor={htmlFor} className="block text-sm font-medium">
        {label}{required && <span className="text-muted-foreground"> *</span>}
      </label>
      {children}
      {help && <p className="text-xs text-muted-foreground">{help}</p>}
    </div>
  );
}
