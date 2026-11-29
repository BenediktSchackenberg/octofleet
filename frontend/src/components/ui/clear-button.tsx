import { X } from "lucide-react";

/** The x inside a text field that empties it; the field needs `relative` on its wrapper and room on the right (pr-10). */
export function ClearButton({ label, testId, onClick, size = "h-4 w-4", offset = "right-2" }:
  { label: string; testId: string; onClick: () => void; size?: string; offset?: string }) {
  return (
    <button type="button" onClick={onClick} aria-label={label} title={label} data-testid={testId}
      className={`absolute ${offset} top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground`}>
      <X className={size} aria-hidden="true" />
    </button>
  );
}
