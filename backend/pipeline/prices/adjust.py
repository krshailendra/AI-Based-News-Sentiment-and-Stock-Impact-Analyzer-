"""Split/bonus back-adjustment of prices (spec 6.8, guideline 16).

Factors come from the corporate-action text ("Face Value Split ... From Rs 10/-
To Rs 2/-" -> 5; "Bonus a:b" -> (a+b)/b). A factor is applied only after the
price data confirms it: the observed jump close[t-1] / open[t] at the ex-date
must match the text factor. NSE's bhavcopy `prev_close` is NOT exchange-adjusted
on ex-dates (verified on VGL, 2026-11-27), so the jump is measured directly.
If the listed ex-date shows no matching jump, the +-5 sessions around it are
searched; if nothing matches, the action is logged and not applied, so a wrong
date never creates an artificial price cliff.

Rights issues are adjusted with the theoretical ex-rights price (TERP) when the
ratio, premium and face value are known and the rights are in the money:
factor = P_cum / TERP, TERP = (b*P_cum + a*(FV + premium)) / (a + b) for a new
shares per b held. Otherwise, and for demergers (no reliable factor), nothing is
adjusted and the action is flagged so the event study marks the window confounded.
Dividends are not adjusted (short windows; disclosed in LIMITATIONS.md).

Prices before the effective date are divided by the cumulative factor; volume
and delivery quantity are multiplied by it; delivery % is unchanged.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

log = logging.getLogger("prices.adjust")

_SPLIT = re.compile(r"split|sub-?division", re.I)
_FV = re.compile(r"from\s+r[se]\.?\s*([\d.]+)\s*/?-?.*?\bto\s+r[se]\.?\s*([\d.]+)", re.I)
_BONUS = re.compile(r"\bbonus\b\D*?(\d+)\s*:\s*(\d+)", re.I)
_NOT_EQUITY_BONUS = re.compile(r"ncrps|preference|debenture|ncd|warrant", re.I)
_RIGHTS = re.compile(r"\brights?\b", re.I)
_RIGHTS_TERMS = re.compile(r"\brights?\b\D*?(\d+)\s*:\s*(\d+).*?premium\s+r[se]\.?\s*([\d.]+)", re.I)
_DEMERGER = re.compile(r"demerger|de-merger|spin.?off", re.I)
RIGHTS_FACTOR_RANGE = (1.0005, 3.0)

# Max |log(observed jump) - log(text factor)| to accept a match. Capped at half
# the factor's own log size so a small bonus (e.g. 1.1) is not matched by an
# ordinary daily move.
MAX_LOG_TOLERANCE = 0.20  # allows a ~20% circuit-limit move on the ex-date
SHIFT_SEARCH_SESSIONS = 5
REVIEW_RETURN = 0.35     # post-adjustment |daily return| flagged for review

STATUS_APPLIED = "applied"
STATUS_SHIFTED = "applied_shifted"
STATUS_NO_JUMP = "no_jump_found"           # logged, not applied
STATUS_UNPARSED = "unparsed"               # split/bonus text without a ratio
STATUS_CONFOUNDED = "flag_confounded"      # demerger, or rights without a reliable factor
STATUS_RIGHTS = "applied_rights_terp"
STATUS_BEFORE = "before_data"              # no pre-ex-date prices to adjust
STATUS_AFTER = "after_data"
STATUS_NO_PRICES = "no_prices"


@dataclass(frozen=True)
class ParsedAction:
    kind: str                 # split | bonus | rights | demerger | other
    text_factor: float | None


def parse_action(subject: str) -> ParsedAction:
    """Classify a corporate-action subject and parse its price factor (>1 means
    pre-ex-date prices must be divided by it)."""
    s = subject or ""
    if _SPLIT.search(s):
        m = _FV.search(s)
        if m:
            old, new = float(m.group(1)), float(m.group(2))
            if old > 0 and new > 0 and old != new:
                return ParsedAction("split", old / new)
        return ParsedAction("split", None)
    if re.search(r"\bbonus\b", s, re.I):
        if _NOT_EQUITY_BONUS.search(s):
            return ParsedAction("other", None)
        m = _BONUS.search(s)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > 0 and b > 0:
                return ParsedAction("bonus", (a + b) / b)
        return ParsedAction("bonus", None)
    if _RIGHTS.search(s):
        return ParsedAction("rights", None)
    if _DEMERGER.search(s):
        return ParsedAction("demerger", None)
    return ParsedAction("other", None)


def rights_terms(subject: str) -> tuple[int, int, float] | None:
    """'Rights 3:10 @ Premium Rs 50/-' -> (3, 10, 50.0): a new shares per b held."""
    m = _RIGHTS_TERMS.search(subject or "")
    if not m:
        return None
    a, b, premium = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return (a, b, premium) if a > 0 and b > 0 else None


def rights_factor(cum_price: float, a: int, b: int, subscription: float) -> float:
    """cum-rights price / theoretical ex-rights price (TERP)."""
    terp = (b * cum_price + a * subscription) / (a + b)
    return cum_price / terp


def _parse_face_value(value: object) -> float | None:
    try:
        fv = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return fv if fv > 0 else None


def _tolerance(factor: float) -> float:
    return min(MAX_LOG_TOLERANCE, 0.5 * abs(math.log(factor)))


def _symbol_frames(prices: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Per-symbol frames with the observed overnight jump close[t-1] / open[t]."""
    frames: dict[str, pd.DataFrame] = {}
    for sym, g in prices.sort_values(["symbol", "date"]).groupby("symbol", sort=False):
        g = g[["date", "open", "close"]].reset_index(drop=True)
        g["jump"] = g["close"].shift(1) / g["open"].where(g["open"] > 0)
        frames[sym] = g
    return frames


def _match_session(g: pd.DataFrame, ex_date, factor: float) -> tuple[object, float | None, str]:
    """Find the session where the text factor shows up in prices.
    Returns (effective_date, observed_jump, status)."""
    idx = int(g["date"].searchsorted(ex_date))
    if idx >= len(g):
        return None, None, STATUS_AFTER
    if idx == 0:
        return None, None, STATUS_BEFORE
    tol = _tolerance(factor)
    lo, hi = max(1, idx - SHIFT_SEARCH_SESSIONS), min(len(g), idx + SHIFT_SEARCH_SESSIONS + 1)
    window = g.iloc[lo:hi].dropna(subset=["jump"])
    window = window[window["jump"] > 0]
    if window.empty:
        return None, None, STATUS_NO_JUMP
    err = (np.log(window["jump"]) - math.log(factor)).abs()
    # prefer the listed session if it matches; else the closest match in the window
    if idx in window.index and err.loc[idx] <= tol:
        return g.at[idx, "date"], float(g.at[idx, "jump"]), STATUS_APPLIED
    best = err.idxmin()
    if err.loc[best] <= tol:
        return g.at[best, "date"], float(g.at[best, "jump"]), STATUS_SHIFTED
    listed = g.at[idx, "jump"]
    return None, (None if pd.isna(listed) else float(listed)), STATUS_NO_JUMP


def _rights_record(g: pd.DataFrame, row) -> dict:
    """TERP factor for a rights issue, when ratio, premium and face value are all
    known and the rights are in the money; otherwise flag the window confounded."""
    idx = int(g["date"].searchsorted(row.ex_date))
    if idx >= len(g):
        return {"status": STATUS_AFTER}
    if idx == 0:
        return {"status": STATUS_BEFORE}
    eff = g.at[idx, "date"]
    terms = rights_terms(row.subject)
    fv = _parse_face_value(getattr(row, "face_value", None))
    cum = g.at[idx - 1, "close"]
    if terms is None or fv is None or pd.isna(cum):
        return {"status": STATUS_CONFOUNDED, "effective_date": eff}
    a, b, premium = terms
    factor = rights_factor(float(cum), a, b, fv + premium)
    if not RIGHTS_FACTOR_RANGE[0] <= factor <= RIGHTS_FACTOR_RANGE[1]:
        # out of the money or implausible: nothing mechanical to remove
        return {"status": STATUS_CONFOUNDED, "effective_date": eff}
    jump = g.at[idx, "jump"]
    return {"status": STATUS_RIGHTS, "effective_date": eff, "factor": factor,
            "text_factor": factor, "observed_jump": None if pd.isna(jump) else float(jump)}


def build_factors(corp_actions: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """One row per split/bonus/rights/demerger action with its status and, when
    verified, the factor to apply."""
    frames = _symbol_frames(prices)
    out: list[dict] = []
    corp_actions = corp_actions.drop_duplicates(subset=["symbol", "ex_date", "subject"])
    # A split and a bonus on the same ex-date compound (e.g. BAJFINANCE 2025-06-16:
    # bonus 4:1 x split 2->1 = 10): match the price jump against their product.
    combined: dict[tuple, float] = {}
    for row in corp_actions.itertuples(index=False):
        p = parse_action(row.subject)
        if p.kind in ("split", "bonus") and p.text_factor is not None and row.ex_date is not None:
            key = (row.symbol, row.ex_date)
            combined[key] = combined.get(key, 1.0) * p.text_factor
    for row in corp_actions.itertuples(index=False):
        parsed = parse_action(row.subject)
        if parsed.kind == "other" or row.ex_date is None:
            continue
        rec = {"symbol": row.symbol, "ex_date": row.ex_date, "effective_date": None,
               "kind": parsed.kind, "subject": row.subject, "text_factor": parsed.text_factor,
               "observed_jump": None, "factor": None, "status": None}
        g = frames.get(row.symbol)
        if g is None:
            rec["status"] = STATUS_NO_PRICES
        elif parsed.kind == "rights":
            rec.update(_rights_record(g, row))
        elif parsed.kind == "demerger":
            rec["status"] = STATUS_CONFOUNDED
            rec["effective_date"] = g["date"].iloc[min(int(g["date"].searchsorted(row.ex_date)), len(g) - 1)]
        elif parsed.text_factor is None:
            rec["status"] = STATUS_UNPARSED
        else:
            joint = combined.get((row.symbol, row.ex_date), parsed.text_factor)
            eff, jump, status = _match_session(g, row.ex_date, joint)
            rec.update(effective_date=eff, observed_jump=jump, status=status)
            if status in (STATUS_APPLIED, STATUS_SHIFTED):
                rec["factor"] = parsed.text_factor   # same-day factors multiply in apply_adjustment
        out.append(rec)

    cols = ["symbol", "ex_date", "effective_date", "kind", "subject", "text_factor",
            "observed_jump", "factor", "status"]
    df = pd.DataFrame(out, columns=cols)
    if not df.empty:
        df = df.drop_duplicates(subset=["symbol", "ex_date", "kind", "text_factor"])
    return df.reset_index(drop=True)


def apply_adjustment(prices: pd.DataFrame, factors: pd.DataFrame) -> pd.DataFrame:
    """Back-adjust OHLC/prev_close by the cumulative factor of all later
    effective dates; scale volume and deliv_qty inversely. Adds `adj_factor`."""
    df = prices.sort_values(["symbol", "date"]).reset_index(drop=True)
    usable = factors.dropna(subset=["factor", "effective_date"]) if not factors.empty else factors
    if usable.empty:
        df["adj_factor"] = 1.0
        return df

    ev = (usable.groupby(["symbol", "effective_date"], as_index=False)["factor"].prod()
          .rename(columns={"effective_date": "date", "factor": "ev_factor"}))
    df = df.merge(ev, on=["symbol", "date"], how="left")
    df["ev_factor"] = df["ev_factor"].fillna(1.0)

    # divisor(row i) = product of ev_factor over the symbol's rows strictly after i
    logf = pd.Series(np.log(df["ev_factor"].to_numpy()), index=df.index)
    rev_cum = logf.groupby(df["symbol"]).transform(lambda x: x[::-1].cumsum()[::-1])
    after = rev_cum.groupby(df["symbol"]).shift(-1).fillna(0.0)
    df["adj_factor"] = np.exp(after.to_numpy())

    # prev_close on the effective date is the raw pre-split close: divide it by
    # that day's own factor as well, so prev_close stays in adjusted units.
    prev_divisor = df["adj_factor"] * df["ev_factor"]
    df = df.drop(columns=["ev_factor"])
    for col in ("open", "high", "low", "close"):
        df[col] = df[col] / df["adj_factor"]
    df["prev_close"] = df["prev_close"] / prev_divisor
    for col in ("volume", "deliv_qty"):
        if col in df.columns:
            df[col] = (df[col].astype("Float64") * df["adj_factor"]).round().astype("Int64")
    return df


def review_large_moves(adjusted: pd.DataFrame, threshold: float = REVIEW_RETURN) -> pd.DataFrame:
    """Days with |close-to-close return| above threshold after adjustment.
    Many are real events; some are missed adjustments (guideline 16)."""
    df = adjusted.sort_values(["symbol", "date"])
    ret = df.groupby("symbol")["close"].pct_change()
    mask = ret.abs() > threshold
    flagged = df.loc[mask, ["symbol", "date", "close"]].copy()
    flagged["return"] = ret[mask]
    return flagged.reset_index(drop=True)
