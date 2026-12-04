export function PageSkeleton({ title }: { title?: string }) {
  return (
    <div className="p-6 space-y-6 animate-pulse">
      {title && <div className="h-8 w-48 bg-muted rounded" />}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        {[...Array(4)].map((_, i) => <div key={i} className="h-24 bg-muted/50 rounded-lg" />)}
      </div>
      <div className="h-96 bg-muted/30 rounded-lg" />
    </div>
  );
}

export function TableSkeleton({ rows = 8 }: { rows?: number }) {
  return (
    <div className="p-6 space-y-4 animate-pulse">
      <div className="h-8 w-48 bg-muted rounded" />
      <div className="h-10 bg-muted/30 rounded" />
      {[...Array(rows)].map((_, i) => <div key={i} className="h-12 bg-muted/20 rounded" />)}
    </div>
  );
}
