"""Aggregate event-study rows: mean, median, % positive, n and 95% bootstrap CIs
(2,000 resamples, fixed seed) for scalars and CAR curves (guideline 16).
Every statistic carries its n."""
from __future__ import annotations

import numpy as np
import pandas as pd

N_BOOT = 2000
SEED = 20240101
CHUNK = 100


def _boot_counts(n: int, rng: np.random.Generator, size: int) -> np.ndarray:
    """(size, n) resample multiplicities; rows sum to n."""
    idx = rng.integers(0, n, size=(size, n))
    flat = (idx + (np.arange(size)[:, None] * n)).ravel()
    return np.bincount(flat, minlength=size * n).reshape(size, n).astype(float)


def bootstrap_mean_ci(values: np.ndarray, n_boot: int = N_BOOT, seed: int = SEED) -> tuple[float, float]:
    v = values[np.isfinite(values)]
    n = v.size
    if n < 2:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    for i in range(0, n_boot, CHUNK):
        size = min(CHUNK, n_boot - i)
        means[i:i + size] = _boot_counts(n, rng, size) @ v / n
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def bootstrap_curve_ci(curves: np.ndarray, n_boot: int = N_BOOT, seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """curves: (n_events, n_days) with no NaN. Returns (lo, hi) per day."""
    n = curves.shape[0]
    if n < 2:
        nan = np.full(curves.shape[1], np.nan)
        return nan, nan
    rng = np.random.default_rng(seed)
    means = np.empty((n_boot, curves.shape[1]))
    for i in range(0, n_boot, CHUNK):
        size = min(CHUNK, n_boot - i)
        means[i:i + size] = _boot_counts(n, rng, size) @ curves / n
    return np.percentile(means, 2.5, axis=0), np.percentile(means, 97.5, axis=0)


def describe(values: pd.Series) -> dict[str, float]:
    v = values.to_numpy(dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return {"n": 0, "mean": np.nan, "median": np.nan, "pct_positive": np.nan, "ci_lo": np.nan, "ci_hi": np.nan}
    lo, hi = bootstrap_mean_ci(v)
    return {"n": int(v.size), "mean": float(v.mean()), "median": float(np.median(v)),
            "pct_positive": float((v > 0).mean()), "ci_lo": lo, "ci_hi": hi}


METRICS = ["car_0_1", "car_0_5", "car_0_20", "pre_drift", "ar0", "scar_0_1", "abn_volume", "abn_delivery"]


def aggregate(rows: pd.DataFrame, by: list[str], metrics: list[str] = METRICS) -> pd.DataFrame:
    """One output row per group x metric. Confounded pairs are excluded from the
    statistics; n_incl_confounded is reported next to n."""
    out = []
    for keys, grp in rows.groupby(by, dropna=False, sort=True):
        keys = keys if isinstance(keys, tuple) else (keys,)
        clean = grp[~grp["confounded"]]
        for metric in metrics:
            stats = describe(clean[metric])
            stats.update(dict(zip(by, keys, strict=True)))
            stats["metric"] = metric
            stats["n_incl_confounded"] = int(grp[metric].notna().sum())
            stats["n_confounded"] = int((grp["confounded"] & grp[metric].notna()).sum())
            out.append(stats)
    cols = by + ["metric", "n", "n_incl_confounded", "n_confounded", "mean", "median", "pct_positive", "ci_lo", "ci_hi"]
    return pd.DataFrame(out, columns=cols)


def car_curves(rows: pd.DataFrame, ar: np.ndarray, by: list[str], days: np.ndarray) -> pd.DataFrame:
    """Mean cumulative AR from day -5 (CAR[-5, t]) with 95% bootstrap bands.
    `ar` is aligned with `rows`. Only events with a complete window and no
    confounding enter a curve (each day's point uses the same events)."""
    out = []
    cum = np.cumsum(np.nan_to_num(ar, nan=0.0), axis=1)
    complete = np.isfinite(ar).sum(axis=1) >= ar.shape[1] - 2  # allow up to 2 no-trade days
    mask = complete & ~rows["confounded"].to_numpy()
    for keys, grp in rows[mask].groupby(by, dropna=False, sort=True):
        keys = keys if isinstance(keys, tuple) else (keys,)
        idx = rows.index.get_indexer(grp.index)
        curves = cum[idx]
        lo, hi = bootstrap_curve_ci(curves)
        mean = curves.mean(axis=0)
        for j, d in enumerate(days):
            rec = dict(zip(by, keys, strict=True))
            rec.update(day=int(d), n=len(idx), car=float(mean[j]), ci_lo=float(lo[j]), ci_hi=float(hi[j]))
            out.append(rec)
    return pd.DataFrame(out)
