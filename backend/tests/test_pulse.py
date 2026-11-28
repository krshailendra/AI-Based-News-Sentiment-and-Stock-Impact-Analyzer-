"""News pulse endpoints (home feed + overview) and the venue-ticker entity rule."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import session_scope
from app.main import create_app
from app.models import (
    Document,
    ImpactPrediction,
    Security,
    Story,
    StoryAffected,
    StoryDocument,
    StorySentiment,
)
from app.services import pulse
from pipeline.nlp.entities import EntityLinker

NOW = dt.datetime.now(dt.UTC)


@pytest.fixture
def client(monkeypatch):
    snap = {"as_of": dt.date(2026, 11, 27), "indices": {"Nifty 50": (24000.0, -0.01, [24200.0, 24000.0])},
            "stocks": {"TCS": (4000.0, 0.02, [3920.0, 4000.0]), "INFY": (1500.0, -0.03, [1546.0, 1500.0])}}
    monkeypatch.setattr(pulse, "price_snapshot", lambda: snap)
    pulse._ov_cache.clear()
    c = TestClient(create_app())
    c.headers.update({"X-API-Key": get_settings().api_key})
    return c


@pytest.fixture
def stories():
    with session_scope() as s:
        s.add_all([Security(symbol="TCS", name="Tata Consultancy Services Limited", industry="Information Technology",
                            in_nifty500=True, exchanges="NSE,BSE"),
                   Security(symbol="INFY", name="Infosys Limited", industry="Information Technology",
                            in_nifty500=True, exchanges="NSE,BSE")])
        ids = []
        for i, (sym, et, label, score, p) in enumerate([("TCS", "order_win", "positive", 0.7, 0.4),
                                                         ("INFY", "litigation", "negative", -0.6, 0.2)]):
            t = NOW - dt.timedelta(hours=2 + i)
            st = Story(first_seen_at=t, first_source="filing", time_precision="exact", primary_event_type=et,
                       coverage="filing_only", coverage_final=False)
            s.add(st)
            s.flush()
            d = Document(source="nse_announcement", source_group="filing", source_id=f"p{i}",
                         title=f"{sym} {et.replace('_', ' ')} disclosure", published_at=t, fetched_at=t, status="new",
                         filer_symbol=sym)
            s.add(d)
            s.flush()
            s.add_all([StoryDocument(story_id=st.id, document_id=d.id),
                       StoryAffected(story_id=st.id, symbol=sym, link_kind="direct", relevance=0.9),
                       StorySentiment(story_id=st.id, symbol=sym, latest_label=label, latest_score=score,
                                      day0_label=label, day0_score=score, day0_n_docs=1),
                       ImpactPrediction(story_id=st.id, symbol=sym, p_large=p, p_up=0.6, model_version="t",
                                        predicted_at=t)])
            ids.append(st.id)
        return ids


def test_feed_returns_story_cards_with_chips(client, stories):
    r = client.get("/api/pulse/feed")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    first = body["items"][0]
    assert first["story_id"] == stories[0]                       # newest first
    chip = first["chips"][0]
    assert chip["symbol"] == "TCS" and chip["p_large"] == 0.4 and chip["change_1d"] == 0.02
    assert first["sentiment"] == "positive" and first["sentiment_n"] == 1
    assert first["n_filings"] == 1 and first["impact"] == 0.4


def test_feed_filters_and_impact_sort(client, stories):
    assert client.get("/api/pulse/feed", params={"sentiment": "negative"}).json()["total"] == 1
    assert client.get("/api/pulse/feed", params={"event_type": "order_win"}).json()["total"] == 1
    assert client.get("/api/pulse/feed", params={"q": "litigation"}).json()["items"][0]["chips"][0]["symbol"] == "INFY"
    assert client.get("/api/pulse/feed", params={"symbol": "tcs"}).json()["total"] == 1
    assert client.get("/api/pulse/feed", params={"source": "media"}).json()["total"] == 0
    top = client.get("/api/pulse/feed", params={"sort": "impact"}).json()["items"]
    assert [i["impact"] for i in top] == [0.4, 0.2]


def test_overview_aggregates(client, stories):
    r = client.get("/api/pulse/overview", params={"days": 7})
    assert r.status_code == 200
    ov = r.json()
    assert ov["as_of"] == "2026-11-27"
    assert ov["stories"] == 2
    assert ov["breadth"] == {"advancing": 1, "declining": 1, "unchanged": 0, "universe": 2}
    assert ov["sentiment"]["positive"] == 1 and ov["sentiment"]["negative"] == 1 and ov["sentiment"]["n"] == 2
    assert ov["gainers"][0]["symbol"] == "TCS" and ov["losers"][0]["symbol"] == "INFY"
    assert ov["high_impact"][0]["symbol"] == "TCS"
    assert ov["sector_heat"][0]["sector"] == "Information Technology" and ov["sector_heat"][0]["stories"] == 2
    assert ov["indices"][0]["name"] == "Nifty 50"


def test_exchange_named_as_venue_is_not_linked_to_the_listed_exchange():
    linker = EntityLinker([("BSE Limited", "BSE", "official"), ("bse", "BSE", "normalised"), ("MCX", "MCX", "symbol")],
                          {"BSE": "BSE Limited", "MCX": "Multi Commodity Exchange of India Limited"})

    def syms(t):
        return {m.symbol for m in linker.link(t).mentions if m.symbol}

    assert syms("Ircon fined by NSE and BSE for board composition") == set()
    assert syms("Sensex and BSE midcap index fall") == set()
    assert syms("MCX gold prices fall") == set()
    assert syms("BSE shares jump 5% after record volumes") == {"BSE"}
    assert syms("MCX's Q3 revenue up 20%") == {"MCX"}
