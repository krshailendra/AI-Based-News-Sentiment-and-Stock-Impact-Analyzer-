"""SUE (vs company's own trend), spec 6.5. EPS series are SYNTHETIC, chosen so
the expected value and the standard deviation can be checked by hand."""
import datetime as dt

import numpy as np
import pytest

from pipeline.nlp.sue import compute_sue, quarter_ordinal

QEND = [(3, 31), (6, 30), (9, 30), (12, 31)]


def quarters(start_year: int, n: int) -> list[dt.date]:
    out, y, i = [], start_year, 0
    while len(out) < n:
        m, d = QEND[i]
        out.append(dt.date(y, m, d))
        i += 1
        if i == 4:
            i, y = 0, y + 1
    return out


def series(eps: list[float], basis: str = "consolidated", start: int = 2021, pat: list[float] | None = None):
    qs = quarters(start, len(eps))
    return [{"period_end": q, "basis": basis, "eps": e, "pat": (pat[i] if pat else None)}
            for i, (q, e) in enumerate(zip(qs, eps, strict=True))], qs


def test_quarter_ordinal_is_consecutive():
    qs = quarters(2023, 6)
    assert [quarter_ordinal(q) - quarter_ordinal(qs[0]) for q in qs] == [0, 1, 2, 3, 4, 5]


def test_hand_computed_sue():
    # 13 quarters: EPS grows by 1 each year in every quarter (d(t) = 1) except two noisy diffs.
    eps = [10, 11, 12, 13,   11, 12, 13, 14,   12.5, 13, 13.5, 15,   16]
    rows, qs = series(eps)
    res = compute_sue(rows, qs[-1])
    d = np.array([eps[t] - eps[t - 4] for t in range(11, 3, -1)])   # the 8 prior YoY differences
    expected = eps[8] + d.mean()
    assert res.reason is None and res.metric == "eps" and res.basis == "consolidated"
    assert res.n_diffs == 8
    assert res.expected == pytest.approx(expected)
    assert res.sue == pytest.approx((16 - expected) / d.std(ddof=1))


def test_insufficient_history():
    rows, qs = series([10, 11, 12, 13, 11, 12, 13, 14, 12])        # only 4 prior differences
    res = compute_sue(rows, qs[-1])
    assert res.sue is None and res.reason == "insufficient_history"


def test_six_diffs_is_enough():
    rows, qs = series([10, 11, 12, 13, 11, 12, 13.5, 14, 12, 13.2, 14])   # q has 6 prior diffs
    res = compute_sue(rows, qs[-1])
    assert res.reason is None and res.n_diffs == 6


def test_bases_are_never_mixed():
    cons, qs = series([10, 11, 12, 13, 11, 12, 13, 14, 12.5, 13, 13.5, 15, 16])
    # standalone exists for one quarter where consolidated is missing -> consolidated is not complete
    cons = [r for r in cons if r["period_end"] != qs[5]]
    stand, _ = series([5, 5.5, 6, 6.5, 5.5, 6, 6.6, 7, 6.2, 6.5, 6.8, 7.5, 8], basis="standalone")
    res = compute_sue(cons + stand, qs[-1])
    assert res.basis == "standalone" and res.reason is None


def test_pat_fallback_only_when_eps_missing():
    eps = [None] * 13
    pat = [100, 110, 120, 130, 110, 120, 130, 140, 125, 130, 135, 150, 160]
    rows, qs = series(eps, pat=pat)
    res = compute_sue(rows, qs[-1])
    assert res.metric == "pat" and res.reason is None
    rows[-1]["eps"] = 16.0
    assert compute_sue(rows, qs[-1]).metric == "eps"        # EPS present -> EPS used (and fails on history)


def test_no_results_for_quarter():
    rows, qs = series([10, 11, 12])
    assert compute_sue(rows, dt.date(2030, 3, 31)).reason == "no_results_for_quarter"


def test_eps_restated_for_bonus_so_share_count_change_is_not_a_miss():
    import datetime as dt

    from pipeline.earnings import eps_on_basis_of
    from pipeline.nlp.sue import compute_sue

    bonus = [(dt.date(2024, 9, 1), 2.0)]          # 1:1 bonus, ex-date 1 Sep 2024
    quarters, eps = [], 10.0
    start = dt.date(2021, 3, 31)
    for i in range(16):
        y, m = start.year + (start.month - 1 + 3 * i) // 12, (start.month - 1 + 3 * i) % 12 + 1
        pe = dt.date(y, m, 30 if m in (6, 9) else 31)
        eps *= 1.02
        reported = eps / 2 if pe > dt.date(2024, 9, 1) else eps     # post-bonus EPS halves on 2x shares
        quarters.append((pe, pe + dt.timedelta(days=40), reported, eps))
    target_pe, target_filed, _, _ = quarters[-1]
    raw = [{"period_end": pe, "basis": "standalone", "pat": None, "eps": e} for pe, _, e, _ in quarters]
    adj = [{"period_end": pe, "basis": "standalone", "pat": None,
            "eps": eps_on_basis_of(e, filed, target_filed, bonus)} for pe, filed, e, _ in quarters]
    # the same company had it never issued the bonus, on the post-bonus share count
    no_bonus = [{"period_end": pe, "basis": "standalone", "pat": None, "eps": e / 2} for pe, _, _, e in quarters]
    assert compute_sue(raw, target_pe).sue < -2           # unadjusted: the bonus looks like a big miss
    assert abs(compute_sue(adj, target_pe).sue - compute_sue(no_bonus, target_pe).sue) < 1e-9
    assert eps_on_basis_of(10.0, dt.date(2024, 8, 1), dt.date(2024, 8, 30), bonus) == 10.0   # no lookahead
