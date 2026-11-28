"""Standardised unexpected earnings, "SUE (vs company's own trend)" (spec 6.5).

Seasonal random walk with drift on quarterly EPS:
  d(t)       = EPS(t) - EPS(t-4)
  expected_q = EPS(q-4) + mean(d(t), t = q-1 .. q-8)
  SUE_q      = (EPS(q) - expected_q) / std(d(t), t = q-1 .. q-8)
At least 6 of the 8 prior differences are required, else SUE is null with
reason `insufficient_history`. One basis per series (consolidated if available
for every quarter used, else standalone); never mixed. PAT replaces EPS only
when EPS is missing, and the metric used is recorded. This is surprise vs the
company's own history, not vs analyst consensus.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np

MIN_DIFFS = 6
LOOKBACK = 8


def quarter_ordinal(period_end: dt.date) -> int:
    return period_end.year * 4 + (period_end.month - 1) // 3


@dataclass(frozen=True)
class SueResult:
    sue: float | None
    metric: str | None      # eps | pat
    basis: str | None       # consolidated | standalone
    reason: str | None      # None when computed
    expected: float | None = None
    n_diffs: int = 0


def _sue_from(values: dict[int, float], q: int) -> tuple[float | None, float | None, int, str | None]:
    if q not in values or (q - 4) not in values:
        return None, None, 0, "missing_current_or_year_ago"
    diffs = [values[t] - values[t - 4] for t in range(q - 1, q - LOOKBACK - 1, -1)
             if t in values and (t - 4) in values]
    if len(diffs) < MIN_DIFFS:
        return None, None, len(diffs), "insufficient_history"
    d = np.asarray(diffs, dtype=float)
    sd = float(d.std(ddof=1))
    expected = values[q - 4] + float(d.mean())
    if sd <= 0:
        return None, expected, len(diffs), "zero_variance"
    return (values[q] - expected) / sd, expected, len(diffs), None


def _has(r: dict, key: str) -> bool:
    v = r.get(key)
    return v is not None and bool(np.isfinite(v))


def compute_sue(rows: list[dict], period_end: dt.date) -> SueResult:
    """rows: [{period_end, basis, eps, pat}] for one company, as first reported
    (later restatements are not used: no lookahead). Returns SUE for `period_end`."""
    q = quarter_ordinal(period_end)
    window = {q, q - 4} | {t for k in range(1, LOOKBACK + 1) for t in (q - k, q - k - 4)}
    by_basis: dict[str, dict[int, dict]] = {"consolidated": {}, "standalone": {}}
    for r in rows:
        if r["basis"] in by_basis:
            by_basis[r["basis"]][quarter_ordinal(r["period_end"])] = r
    cons, stand = by_basis["consolidated"], by_basis["standalone"]
    quarters_with_data = {t for t in window if t in cons or t in stand}

    if q in cons and quarters_with_data <= set(cons):
        basis, series = "consolidated", cons          # consolidated for every quarter used
    elif q in stand:
        basis, series = "standalone", stand
    elif q in cons:
        basis, series = "consolidated", cons
    else:
        return SueResult(None, None, None, "no_results_for_quarter")

    metric = "eps" if _has(series[q], "eps") else ("pat" if _has(series[q], "pat") else None)
    if metric is None:
        return SueResult(None, None, basis, "no_eps_or_pat")
    values = {t: float(r[metric]) for t, r in series.items() if t in window and _has(r, metric)}
    sue, expected, n, reason = _sue_from(values, q)
    return SueResult(sue, metric, basis, reason, expected, n)
