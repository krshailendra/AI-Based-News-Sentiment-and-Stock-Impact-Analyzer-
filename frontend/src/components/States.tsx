import type { ReactNode } from "react";
import { ApiError } from "../api/client";

export function Skeleton({ rows = 6, height = 32 }: { rows?: number; height?: number }) {
  return (
    <div aria-busy="true" aria-label="Loading" className="space-y-1">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="animate-pulse rounded bg-wash" style={{ height }} />
      ))}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="panel px-6 py-10 text-center">
      <p className="font-medium">{title}</p>
      {children && <div className="mx-auto mt-2 max-w-md text-sm text-muted">{children}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const msg =
    error instanceof ApiError ? error.message : error instanceof Error ? error.message : "Something went wrong.";
  return (
    <div role="alert" className="panel border-down/40 bg-down-soft px-5 py-4">
      <p className="font-medium text-down">Could not load this view</p>
      <p className="mt-1 text-sm">{msg}</p>
      {onRetry && (
        <button type="button" className="btn mt-3" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

/** Loading / error / content in one place. */
export function QueryView<T>({
  q,
  skeleton,
  children,
}: {
  q: { isPending: boolean; isError: boolean; error: unknown; data: T | undefined; refetch: () => unknown };
  skeleton?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  if (q.isPending) return <>{skeleton ?? <Skeleton />}</>;
  if (q.isError && q.error instanceof ApiError && q.error.status === 404) {
    return (
      <EmptyState title="Not found">
        {q.error.message ? `${q.error.message.charAt(0).toUpperCase()}${q.error.message.slice(1)}. ` : ""}
        It may have been merged into another story or removed by a data correction. Use search or the News Pulse to find it.
      </EmptyState>
    );
  }
  if (q.isError || q.data === undefined) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  return <>{children(q.data)}</>;
}
