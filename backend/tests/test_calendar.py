import datetime as dt

import pytest

from pipeline.prices.calendar import TradingCalendar, load_non_trading, save_non_trading

D = dt.date
# Week with a Wednesday holiday and a Saturday special session (SYNTHETIC dates).
DAYS = [D(2025, 1, 27), D(2025, 1, 28), D(2025, 1, 30), D(2025, 1, 31), D(2025, 2, 1), D(2025, 2, 3)]


@pytest.fixture
def cal() -> TradingCalendar:
    return TradingCalendar(DAYS)


def test_membership(cal):
    assert cal.is_trading_day(D(2025, 1, 28))
    assert not cal.is_trading_day(D(2025, 1, 29))   # holiday: no bhavcopy
    assert cal.is_trading_day(D(2025, 2, 1))        # Saturday session: has a bhavcopy


def test_next_and_previous(cal):
    assert cal.next_trading_day(D(2025, 1, 28)) == D(2025, 1, 30)   # skips holiday
    assert cal.next_trading_day(D(2025, 1, 29)) == D(2025, 1, 30)
    assert cal.next_trading_day(D(2025, 2, 1)) == D(2025, 2, 3)
    assert cal.previous_trading_day(D(2025, 1, 30)) == D(2025, 1, 28)
    assert cal.next_trading_day(D(2025, 2, 3)) is None


def test_on_or_after(cal):
    assert cal.on_or_after(D(2025, 1, 29)) == D(2025, 1, 30)
    assert cal.on_or_after(D(2025, 1, 30)) == D(2025, 1, 30)


def test_offsets_count_sessions(cal):
    assert cal.offset(D(2025, 1, 28), 1) == D(2025, 1, 30)
    assert cal.offset(D(2025, 1, 31), -2) == D(2025, 1, 28)
    assert cal.offset(D(2025, 1, 27), -1) is None
    with pytest.raises(KeyError):
        cal.offset(D(2025, 1, 29), 1)                # non-trading anchor


def test_between_and_index(cal):
    assert cal.between(D(2025, 1, 28), D(2025, 1, 31)) == [D(2025, 1, 28), D(2025, 1, 30), D(2025, 1, 31)]
    assert cal.index(D(2025, 1, 30)) == 2


def test_parquet_round_trip(tmp_path, cal):
    path = tmp_path / "cal.parquet"
    cal.to_parquet(path)
    assert TradingCalendar.from_parquet(path).days == DAYS


def test_non_trading_registry_round_trip(tmp_path):
    path = tmp_path / "nt.json"
    assert load_non_trading(path) == set()
    save_non_trading({D(2025, 1, 29)}, path)
    assert load_non_trading(path) == {D(2025, 1, 29)}
