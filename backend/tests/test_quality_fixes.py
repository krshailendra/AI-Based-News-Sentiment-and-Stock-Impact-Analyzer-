"""Regressions for issues found while labelling the gold sets (2026-11-28)."""
from pipeline.alerts.engine import direction_call
from pipeline.ingest.bse_prices import parse_ohlc
from pipeline.ingest.securities import is_equity_isin
from pipeline.nlp.entities import EntityLinker
from pipeline.nlp.stories import is_media_noise


def _linker():
    aliases = [("PNB", "PNB", "symbol"), ("Punjab National Bank", "PNB", "official"),
               ("PNB Housing Finance Limited", "PNBHOUSING", "official"), ("PNBHOUSING", "PNBHOUSING", "symbol"),
               ("IGL", "IGL", "symbol"), ("Indraprastha Gas Limited", "IGL", "official")]
    names = {"PNB": "Punjab National Bank", "PNBHOUSING": "PNB Housing Finance Limited", "IGL": "Indraprastha Gas Limited"}
    return EntityLinker(aliases, names)


def test_ticker_that_starts_another_company_name_is_not_linked():
    lk = _linker()
    syms = lambda t: {m.symbol for m in lk.link(t).mentions if m.symbol}  # noqa: E731
    # real titles from the gold relevance set
    assert syms("PNB Housing Finance Limited has informed the Exchange regarding allotment of 50000 NCDs") == {"PNBHOUSING"}
    assert "IGL" not in syms("IGL Spirits Limited has informed the Exchange about Credit Rating")
    assert syms("PNB shares rise after Q2 results") == {"PNB"}
    assert syms("IGL hikes CNG prices in Delhi") == {"IGL"}


def test_direction_needs_a_decisive_model_or_clear_tone():
    assert direction_call(0.62, None) == ("up", "model")
    assert direction_call(0.40, 0.9) == ("down", "model")
    assert direction_call(0.55, -0.4) == ("down", "sentiment")   # model undecided, tone clear
    assert direction_call(0.55, 0.05) == (None, "unclear")         # 83% of 2025 cases sat here
    assert direction_call(None, None) == (None, "unclear")
    assert direction_call(0.55, 0.0, sue=-1.2) == ("down", "earnings_surprise")   # results: a miss
    assert direction_call(0.55, -0.4, sue=0.9) == ("up", "earnings_surprise")     # surprise outranks tone
    assert direction_call(0.62, 0.0, sue=-2.0) == ("up", "model")                 # a decisive model still wins


def test_price_commentary_is_not_a_story():
    assert is_media_noise("Bharti Airtel Share Price Highlights: Bharti Airtel Stock Price History")
    assert is_media_noise("Stocks to watch today: Infosys, TCS, Adani Ports")
    assert not is_media_noise("Tata Steel-Apollo deal tests power of minority investors")
    assert not is_media_noise("HDFC Bank Q2 results: profit rises 12%")


def test_only_company_equity_isins_enter_the_master():
    assert is_equity_isin("INE002A01018")          # Reliance
    assert not is_equity_isin("INE020B08DK9")      # REC bond
    assert not is_equity_isin("INF204KB10R1")      # mutual fund unit


def test_bse_bhavcopy_ohlc_parse(phase0):
    df = parse_ohlc(phase0 / "bse_bhavcopy_20261126.csv")
    assert {"isin", "date", "open", "high", "low", "close", "volume"} <= set(df.columns)
    row = df[df["bse_code"] == "500325"].iloc[0]       # Reliance on BSE, 2026-11-26
    assert row["low"] <= row["close"] <= row["high"]
