"""Earnings history + SUE for the Nifty 500 (spec 6.5).

Per company, one basis for the whole window (consolidated if it was filed for
every quarter in range, else standalone), so a series never mixes bases.
Quarters from SINCE onward give SUE from 2022 (12 quarters of history needed).
"""
from __future__ import annotations

import datetime as dt
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import select

from app.config import PROCESSED_DIR
from app.db import insert_ignore, session_scope
from app.models import Earnings, Security
from pipeline.ingest.http import PoliteClient, RequestFailedError
from pipeline.ingest.results import fetch_xbrl, list_filings
from pipeline.nlp.sue import compute_sue

log = logging.getLogger("earnings")
SINCE = dt.date(2018, 10, 1)


@dataclass
class EarningsCounts:
    companies: int = 0
    xbrl_fetched: int = 0
    quarters: int = 0
    not_quarterly: int = 0
    unit_mismatch: int = 0
    failed: int = 0
    sue: Counter = field(default_factory=Counter)


def backfill_earnings(symbols: list[str] | None = None, limit: int | None = None) -> EarningsCounts:
    ec = EarningsCounts()
    with session_scope() as s:
        if symbols is None:
            symbols = list(s.scalars(select(Security.symbol).where(Security.in_nifty500.is_(True))
                                     .order_by(Security.symbol)))
        done = {sym for (sym,) in s.execute(select(Earnings.symbol).distinct())}
    todo = [x for x in symbols if x not in done][:limit]
    with PoliteClient(warm_nse=True) as client:
        for sym in todo:
            try:
                filings = list_filings(client, sym, SINCE)
            except RequestFailedError as exc:
                log.warning("results list %s: %s", sym, exc)
                ec.failed += 1
                continue
            by_basis = defaultdict(dict)
            for f in filings:
                by_basis[f.basis][f.period_end] = f
            periods = set(by_basis["consolidated"]) | set(by_basis["standalone"])
            basis = "consolidated" if periods and set(by_basis["consolidated"]) >= periods else "standalone"
            rows = []
            for period, f in sorted(by_basis[basis].items()):
                parsed, _path = fetch_xbrl(client, f)
                ec.xbrl_fetched += 1
                if parsed is None:
                    continue
                if not parsed.is_quarter:
                    ec.not_quarterly += 1
                    continue
                if parsed.unit_check_ok is False:
                    ec.unit_mismatch += 1
                    log.info("EPS x shares != PAT for %s %s (kept; flagged in the log)", sym, period)
                rows.append({"symbol": sym, "period_end": parsed.period_end or period, "basis": basis,
                             "filed_at": f.filed_at, "eps": parsed.eps, "pat": parsed.pat, "revenue": parsed.revenue,
                             "source": "xbrl", "source_url": f.xbrl_url})
            with session_scope() as s:
                insert_ignore(s, Earnings, rows, conflict_cols=["symbol", "period_end", "basis"])
            ec.companies += 1
            ec.quarters += len(rows)
            if ec.companies % 25 == 0:
                log.info("earnings progress companies=%d quarters=%d", ec.companies, ec.quarters)
    return ec


SHARE_ACTIONS = ("bonus", "split")


def share_count_events() -> dict[str, list[tuple[dt.date, float]]]:
    """symbol -> [(ex_date, share multiplier)] for bonuses and splits (e.g. 1:1 bonus -> 2.0)."""
    path = PROCESSED_DIR / "corp_action_factors.parquet"
    if not path.exists():
        return {}
    f = pd.read_parquet(path)
    f = f[f["kind"].isin(SHARE_ACTIONS)]
    out: dict[str, list[tuple[dt.date, float]]] = defaultdict(list)
    for r in f.itertuples():
        mult = r.factor if pd.notna(r.factor) else r.text_factor
        if pd.notna(mult) and mult > 0 and pd.notna(r.ex_date):
            out[r.symbol].append((pd.Timestamp(r.ex_date).date(), float(mult)))
    return out


def eps_on_basis_of(eps: float | None, reported: dt.date, as_of: dt.date,
                    events: list[tuple[dt.date, float]]) -> float | None:
    """EPS restated to the share count in force at `as_of`: divided by every bonus/split multiplier
    with an ex-date after the figure was reported and up to `as_of` (Ind AS 33 style restatement,
    using only actions known by `as_of`, so no lookahead)."""
    if eps is None:
        return None
    m = 1.0
    for ex, mult in events:
        if reported < ex <= as_of:
            m *= mult
    return eps / m


def compute_all_sue() -> Counter:
    """SUE for every stored quarter, from first-reported figures only. EPS of earlier quarters is
    restated for bonuses and splits so a share-count change is not read as an earnings miss."""
    out: Counter = Counter()
    actions = share_count_events()
    with session_scope() as s:
        rows = s.scalars(select(Earnings)).all()
        by_sym = defaultdict(list)
        for r in rows:
            by_sym[r.symbol].append(r)
        for sym, recs in by_sym.items():
            ev = actions.get(sym, [])
            for r in recs:
                as_of = (r.filed_at.date() if r.filed_at else r.period_end)
                data = [{"period_end": x.period_end, "basis": x.basis, "pat": x.pat,
                         "eps": eps_on_basis_of(x.eps, x.filed_at.date() if x.filed_at else x.period_end, as_of, ev)}
                        for x in recs if x.period_end <= r.period_end]
                res = compute_sue(data, r.period_end)
                r.sue, r.sue_metric, r.sue_reason = res.sue, res.metric if res.sue is not None else None, res.reason
                out[res.reason or "ok"] += 1
    return out
