"use client";

import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";

/** The button that opens a closed "Add ..." form (forms stay closed until it is clicked; Edit opens them too) */
export function AddButton({ label, onClick, testId }: { label: string; onClick: () => void; testId?: string }) {
  return (
    <Button variant="outline" size="sm" className="mt-4" onClick={onClick} data-testid={testId}>
      <Plus aria-hidden="true" />{label}</Button>
  );
}
