import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";

/** Filters live in the URL query string so views are shareable (guideline 10). */
export function useUrlState<K extends string>(keys: readonly K[]) {
  const [sp, setSp] = useSearchParams();
  const values = Object.fromEntries(keys.map((k) => [k, sp.get(k) ?? ""])) as Record<K, string>;
  const set = useCallback(
    (patch: Partial<Record<K, string | number | null | undefined>>) => {
      setSp(
        (prev) => {
          const next = new URLSearchParams(prev);
          for (const [k, v] of Object.entries(patch)) {
            if (v === null || v === undefined || v === "") next.delete(k);
            else next.set(k, String(v));
          }
          return next;
        },
        { replace: true },
      );
    },
    [setSp],
  );
  return [values, set] as const;
}

export function num(v: string, fallback: number): number {
  const n = Number(v);
  return v !== "" && Number.isFinite(n) ? n : fallback;
}
